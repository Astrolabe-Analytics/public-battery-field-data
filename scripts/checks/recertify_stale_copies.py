"""Recertify four stale processed releases and rebuild only their data cards.

Reads released files through the existing loaders and reads their processed copies.
Writes per-unit checkpoints and a short report under reports/checks, processed manifests
and copies on the data disk, and the selected generated data-card outputs.
Run under the shared raw-read lease: python scripts\\checks\\recertify_stale_copies.py
"""
from __future__ import annotations

from contextlib import redirect_stdout
from datetime import datetime
import csv
import hashlib
import json
from pathlib import Path
import shutil
import sys
import threading
import time

import pandas as pd
import pandas.testing as pdt

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fielddata
from fielddata import processed
from scripts.checks import parquet_five_releases as runner
from scripts.facts import data_cards

RELEASES = ["m5bat-pbacid", "zhou2026", "beijing_ev", "fei_bus"]
STAMP = "2026-12-05"
CSV_PATH = ROOT / "reports" / "checks" / f"recertification_{STAMP}.csv"
REPORT_PATH = ROOT / "reports" / "checks" / f"recertification_{STAMP}.md"
FIELDS = ["stage", "package", "unit", "status", "rows", "seconds",
          "loader_sha256", "copy_fingerprint", "detail"]


def quarantine_lfp01():
    """Stage verified referenced files, then quarantine the interleaved folder in one rename."""
    package, unit = "zhou2026", "LFP01"
    generation = "cd4befd46e8a4b4faf576829755808bb"
    directory = processed.unit_directory(package, unit)
    destination = processed.data_root() / "_to_delete" / f"recert_{STAMP}" / directory.name
    manifest = processed._read_manifest(package, unit)
    references = {part["file"] for part in manifest["parts"]}
    orphans = [path for path in directory.glob(f"month=*/part-{generation}-*.parquet")]
    if not orphans:
        if not destination.is_dir():
            raise ValueError("Expected orphan generation is absent and no quarantine exists")
        return
    if destination.exists():
        raise FileExistsError(f"Quarantine already exists: {destination}")
    if any(path.relative_to(directory).as_posix() in references for path in orphans):
        raise ValueError("The requested orphan generation is referenced by the manifest")
    staged = directory.with_name(directory.name + "-recert-staging")
    if staged.exists():
        raise FileExistsError(f"Inspect existing staging folder before resuming: {staged}")
    staged.mkdir()
    for part in manifest["parts"]:
        relative = Path(part["file"])
        source, target = directory / relative, staged / relative
        if not source.resolve().is_relative_to(directory.resolve()):
            raise ValueError("Unsafe referenced part path")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if target.stat().st_size != part["bytes"] or processed._hashes(target)["sha256"] != part["sha256"]:
            raise ValueError(f"Staged part integrity failed: {relative}")
    shutil.copy2(directory / "manifest.json", staged / "manifest.json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    directory.rename(destination)
    try:
        staged.rename(directory)
    except OSError:
        destination.rename(directory)
        raise
    stats = processed.ColumnStats()
    for frame in processed.iter_load(package, unit, manifest=manifest):
        stats.add(frame)
    if stats.rows != manifest["rows"] or stats.columns != manifest["column_stats"]:
        raise ValueError("Preserved referenced copy does not match its saved statistics")
    logical = sum(path.stat().st_size for path in destination.glob(f"month=*/part-{generation}-*.parquet"))
    allocated = sum(((path.stat().st_size + 524_287) // 524_288) * 524_288
                    for path in destination.glob(f"month=*/part-{generation}-*.parquet"))
    detail = {"orphans": len(orphans), "logical_bytes": logical,
              "allocated_bytes_estimate_512KiB_clusters": allocated,
              "referenced_parts_preserved": len(manifest["parts"]),
              "referenced_stats_match": True, "quarantine_folder": directory.name}
    append_record({"stage": "quarantine", "package": package, "unit": unit, "status": "preserved",
                   "rows": stats.rows, "detail": json.dumps(detail)})
    print(json.dumps(detail), flush=True)


def diagnose_lfp01():
    package, unit = "zhou2026", "LFP01"
    manifest = processed._read_manifest(package, unit)
    try:
        runner.compare_existing(package, unit, manifest)
    except runner.CopyMismatch as error:
        append_record({"stage": "difference", "package": package, "unit": unit, "status": "different",
                       "detail": str(error)})
        print(str(error), flush=True)
    else:
        append_record({"stage": "difference", "package": package, "unit": unit, "status": "equal",
                       "rows": manifest["rows"]})
        print("LFP01 matches in source order", flush=True)


def quarantine_sort_cache():
    source = processed.data_root() / "_cache" / "recert_lfp01"
    if not source.exists():
        return
    destination = processed.data_root() / "_to_delete" / f"recert_{STAMP}" / "sort_cache_lfp01"
    if destination.exists():
        raise FileExistsError(f"Sort cache quarantine already exists: {destination}")
    files = [path for path in source.rglob("*") if path.is_file()]
    size = sum(path.stat().st_size for path in files)
    destination.parent.mkdir(parents=True, exist_ok=True)
    source.rename(destination)
    append_record({"stage": "sort_cache", "package": "zhou2026", "unit": "LFP01",
                   "status": "quarantined", "detail": json.dumps({"files": len(files), "bytes": size})})
    if REPORT_PATH.exists():
        text = REPORT_PATH.read_text(encoding="utf-8").rstrip()
        REPORT_PATH.write_text(
            f"{text}\n\nThe disk-backed sort cache ({len(files)} files, {size} bytes) "
            "was quarantined as one folder under the configured data root's "
            f"`_to_delete/recert_{STAMP}/sort_cache_lfp01`. Nothing in it was deleted.\n",
            encoding="utf-8", newline="\n")
    print(f"Sort cache quarantined as one folder: {len(files)} files, {size} bytes", flush=True)


class Progress:
    def __init__(self):
        self.console = sys.stdout
        self.message = "Starting recertification"
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)

    def _heartbeat(self):
        while not self.stop.wait(900):
            self.write(f"{self.message}; still running")

    def write(self, message):
        print(f"{datetime.now():%H:%M}: {message}", file=self.console, flush=True)

    def update(self, message, *, emit=False):
        self.message = message
        if emit:
            self.write(message)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.stop.set()
        self.thread.join()


def append_record(row):
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    exists = CSV_PATH.exists()
    with CSV_PATH.open("a", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator="\n")
        if not exists:
            writer.writeheader()
        writer.writerow({field: row.get(field, "") for field in FIELDS})


def previous_preflight(package, unit, loader_hash, fingerprint):
    if not CSV_PATH.exists():
        return None
    with CSV_PATH.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != FIELDS:
            raise ValueError(f"Unexpected checkpoint columns in {CSV_PATH.name}")
        for row in reader:
            if (row["stage"], row["package"], row["unit"], row["status"],
                    row["loader_sha256"], row["copy_fingerprint"]) == (
                    "preflight", package, unit, "equal", loader_hash, fingerprint):
                return int(row["rows"])
    return None


def copy_fingerprint(manifest):
    payload = {
        "package": manifest["package"],
        "unit": manifest["unit"],
        "parts": [{key: part[key] for key in ("file", "bytes", "rows", "sha256")}
                  for part in manifest["parts"]],
        "sources": [{key: source[key] for key in ("file", "bytes", "sha256")}
                    for source in manifest["sources"]],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def inventory():
    result = {}
    for package in RELEASES:
        table = fielddata.standard_systems(package)
        if table.empty or not table.standard_status.eq("supported").all():
            raise ValueError(f"{package}: the complete supported-unit inventory is unavailable")
        units = table.unit.astype(str).tolist()
        if len(set(units)) != len(units):
            raise ValueError(f"{package}: duplicate unit identifiers")
        result[package] = units
    return result


def preflight(inventories, state, progress):
    sources_by_package, old_manifests = {}, {}
    for number, (package, units) in enumerate(inventories.items(), 1):
        progress.update(f"Preflight {number} of {len(inventories)}: checking {package} sources")
        sources = processed.verify_sources(package)
        sources_by_package[package] = sources
        manifests = {unit: processed._read_manifest(package, unit) for unit in units}
        old_manifests.update({(package, unit): manifest for unit, manifest in manifests.items()})
        eligible = [(sum(part["bytes"] for part in manifest["parts"]), unit)
                    for unit, manifest in manifests.items()
                    if manifest.get("verified") is True and manifest.get("clean") is False
                    and manifest.get("parts")]
        if not eligible:
            raise ValueError(f"{package}: no verified raw copy is available for the preflight")
        _, unit = min(eligible)
        manifest = manifests[unit]
        processed.validate(package, unit, sources=sources, version=manifest["code_version"])
        fingerprint = copy_fingerprint(manifest)
        loader_hash = processed.loader_hash(package)
        rows = previous_preflight(package, unit, loader_hash, fingerprint)
        if rows is None:
            start = time.perf_counter()
            progress.update(f"Preflight {number} of {len(inventories)}: comparing {package} {unit}")

            def guard():
                if runner.peak_gib() >= 3.0:
                    raise MemoryError("Exact preflight exceeded the 3 GiB peak-memory guard")

            try:
                rows, _ = runner.compare_existing(package, unit, manifest, memory_guard=guard)
                processed._assert_unchanged(package, sources)
            except (OSError, ValueError, MemoryError) as error:
                state[package]["preflight"] = f"failed for {unit}: {error}"
                append_record({"stage": "preflight", "package": package, "unit": unit,
                               "status": "failed", "seconds": round(time.perf_counter() - start, 3),
                               "loader_sha256": loader_hash, "copy_fingerprint": fingerprint,
                               "detail": str(error)})
                raise
            append_record({"stage": "preflight", "package": package, "unit": unit,
                           "status": "equal", "rows": rows,
                           "seconds": round(time.perf_counter() - start, 3),
                           "loader_sha256": loader_hash, "copy_fingerprint": fingerprint})
        state[package]["preflight"] = f"{unit}, {rows} rows equal"
        progress.update(f"Preflight {number} of {len(inventories)}: {package} {unit} matched "
                        f"on {rows} raw rows", emit=True)
    return sources_by_package, old_manifests


def verified_units(inventories, state, sources):
    remaining = []
    for package, units in inventories.items():
        state[package]["verified"] = 0
        version = processed.producing_version(package)
        for unit in units:
            try:
                manifest = processed.ready_manifest(package, unit)
                if manifest.get("verification_basis") != runner.EXACT_BASIS:
                    raise processed.StaleProcessed("exact verification is missing")
                processed.validate(package, unit, sources=sources[package], version=version)
            except (processed.StaleProcessed, OSError, ValueError, KeyError) as error:
                remaining.append(f"{package} {unit}: {error}")
            else:
                state[package]["verified"] += 1
    return remaining


def rebuild_cards(inventories):
    before_cache = pd.read_csv(data_cards.CACHE, dtype=str, keep_default_na=False)
    before_cards = pd.read_csv(data_cards.CARDS, dtype=str, keep_default_na=False)
    before_facts = pd.read_csv(data_cards.FACTS, dtype=str, keep_default_na=False)
    data_cards.main(["--remeasure", "--verified-only", *inventories])
    cache = pd.read_csv(data_cards.CACHE, dtype=str, keep_default_na=False)
    cards = pd.read_csv(data_cards.CARDS, dtype=str, keep_default_na=False)
    facts = pd.read_csv(data_cards.FACTS, dtype=str, keep_default_na=False)
    for before, after in ((before_cache, cache), (before_cards, cards), (before_facts, facts)):
        left = before.loc[~before.package.isin(inventories)].reset_index(drop=True)
        right = after.loc[~after.package.isin(inventories)].reset_index(drop=True)
        pdt.assert_frame_equal(left, right, check_dtype=False)
    coverage = {}
    for package, units in inventories.items():
        selected = cache[cache.package.eq(package)]
        if selected.status.eq("error").any():
            raise ValueError(f"{package}: the card cache contains measurement errors")
        measured = selected[selected.status.eq("measured") & selected.reader.eq("verified Parquet")]
        counts = measured.unit.value_counts()
        if set(counts.index) != set(units) or not counts.eq(1).all():
            raise ValueError(f"{package}: verified-copy card coverage is incomplete or duplicated")
        card_rows = cards[cards.package.eq(package)]
        card_count = pd.to_numeric(card_rows.units_measured, errors="raise").sum()
        if card_rows.empty or card_count != len(units):
            raise ValueError(f"{package}: generated card coverage does not match the unit inventory")
        coverage[package] = f"{len(units)} / {len(units)}"
        append_record({"stage": "card", "package": package, "status": "measured",
                       "detail": f"{len(units)} of {len(units)} units from verified copies"})
    return coverage


def write_report(status, state, error="", remaining=()):
    lines = [
        "# Stale processed-copy recertification",
        "",
        f"Run date: {STAMP}. Status: {status}.",
        "Basis: raw released values after standard conversion, without cleaning.",
        "Run: `python scripts\\checks\\recertify_stale_copies.py` under the shared raw-read lease.",
        "",
        "Every verified unit was compared value by value with its existing copy.",
        "Legacy Zhou parts are also checked in the former converter's stable timestamp order within each source partition.",
        "Each release had one complete-unit equality gate before the serial unit run.",
        "The CSV records the first differing field and row range for rebuilt units.",
        "",
        "| Release | Preflight | Exact verified / total | Card coverage | Rebuilt units |",
        "|---|---|---:|---:|---|",
    ]
    for package, item in state.items():
        lines.append(f"| {package} | {item['preflight']} | {item['verified']} / {item['total']} | "
                     f"{item['coverage']} | {', '.join(item['rebuilt']) or 'none'} |")
    if remaining:
        lines.extend(["", "## Units not verified", ""])
        lines.extend(f"- {reason}" for reason in remaining)
    if error:
        lines.extend(["", f"Stopped: {error}."])
    lines.extend([
        "",
        "The failed writer opened a fresh Parquet file for each consecutive month run, "
        "without buffering across appends. Shuffled LFP01 months therefore produced one-row parts.",
        "The fixed writer appends 100,000-row groups to generation-scoped files, targeting "
        "500,000 to 1,000,000 rows per part and a 256 MiB uncompressed-size target. "
        "It rejects more than 2,000 parts or an average below 100,000 rows, except for a single "
        "part holding a complete small unit. It retains old and incomplete generations.",
        "",
        "The first LFP01 source-order difference was row 0, column `time`: "
        "`2019-10-22 14:12:08` from raw versus `2019-05-05 12:12:11` in the old copy. "
        "The old converter used stable timestamp order within each released partition, "
        "whereas the new raw iterator preserves released order. The legacy comparison restores "
        "only that ordering, including stable duplicate-time ties, and compares every value exactly. "
        "The standard view, cleaning rules, source values and loader fingerprint are unchanged.",
    ])
    lines.extend(["", f"Incremental checkpoint and difference details: `{CSV_PATH.name}`.", ""])
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main():
    state = {package: {"preflight": "not completed", "verified": "not checked", "total": "unknown",
                       "coverage": "not rebuilt", "rebuilt": []} for package in RELEASES}
    remaining = []
    inventories = {}
    with Progress() as progress:
        try:
            if CSV_PATH.exists():
                with CSV_PATH.open(encoding="utf-8", newline="") as stream:
                    reader = csv.DictReader(stream)
                    if reader.fieldnames != FIELDS:
                        raise ValueError(f"Unexpected checkpoint columns in {CSV_PATH.name}")
                    for row in reader:
                        if (row["stage"] == "verification" and row["status"] == "built"
                                and row["package"] in state
                                and row["unit"] not in state[row["package"]]["rebuilt"]):
                            state[row["package"]]["rebuilt"].append(row["unit"])
            inventories = inventory()
            for package, units in inventories.items():
                state[package]["total"] = len(units)
            sources, old_manifests = preflight(inventories, state, progress)
            callback_errors, completed = [], 0
            started = time.perf_counter()
            total = sum(len(units) for units in inventories.values())

            def record_unit(record):
                nonlocal completed
                completed += 1
                package, unit = record["package"], record["unit"]
                detail = record.get("exact_difference", record.get("error", ""))
                if record.get("comparison_order"):
                    detail += f"; equal in {record['comparison_order']}"
                if "parts_after" in record:
                    detail += f"; parts before={record.get('parts_before', record['parts_after'])}, after={record['parts_after']}"
                try:
                    if record["status"] == "built":
                        old = old_manifests[(package, unit)].get("column_stats", {})
                        new = processed._read_manifest(package, unit).get("column_stats", {})
                        changed = sorted(name for name in set(old) | set(new) if old.get(name) != new.get(name))
                        detail += f"; changed column-stat fields: {', '.join(changed) or 'none'}"
                        if unit not in state[package]["rebuilt"]:
                            state[package]["rebuilt"].append(unit)
                    append_record({"stage": "verification", "package": package, "unit": unit,
                                   "status": record["status"], "rows": record["rows"],
                                   "seconds": round(record["seconds"], 3), "detail": detail})
                except (OSError, ValueError, KeyError) as error:
                    callback_errors.append(f"{package} {unit}: {type(error).__name__}: {error}")
                    print(callback_errors[-1], file=sys.stderr, flush=True)
                elapsed = time.perf_counter() - started
                remaining = elapsed * max(total - completed, 0) / completed / 3600
                progress.update(f"Recertification: done {completed} of {total} units in this run, "
                                f"est. {remaining:.2f} hours left; {package} {unit}: "
                                f"{record['status']}", emit=True)

            progress.update(f"Recertification: done 0 of {total} units in this run")
            log_path = runner.run_root() / f"recertification_{STAMP}.log"
            with log_path.open("a", encoding="utf-8") as log, redirect_stdout(log):
                code = runner.run(RELEASES, workers=1, hours=6.0, exact=True,
                                  on_unit=record_unit, sources_by_package=sources)
            remaining = verified_units(inventories, state, sources)
            if callback_errors:
                raise RuntimeError("; ".join(callback_errors))
            summary = json.loads((runner.run_root() / "summary.json").read_text(encoding="utf-8"))
            if code:
                failures = [f"{row['package']} {row['unit']}: {row['error']}"
                            for row in summary["units"] if row["status"] == "error"]
                raise RuntimeError("; ".join(failures) or "The parallel recertification failed")
            if summary["stopped"]:
                write_report("partial", state, summary["reason"], remaining)
                progress.update("Recertification stopped at its time limit", emit=True)
                return 2
            if remaining:
                raise ValueError(f"{len(remaining)} units lack current exact verification")
            progress.update("Rebuilding the four cards from verified copies")
            with log_path.open("a", encoding="utf-8") as log, redirect_stdout(log):
                coverage = rebuild_cards(inventories)
            for package in RELEASES:
                state[package]["coverage"] = coverage[package]
            write_report("complete", state)
            progress.update("Recertification and all four card checks completed", emit=True)
            return 0
        except (OSError, ValueError, RuntimeError, AssertionError, MemoryError, KeyError) as error:
            message = f"{type(error).__name__}: {error}"
            eligible = {package: units for package, units in inventories.items()
                        if package in {"beijing_ev", "fei_bus"}
                        and state[package]["verified"] == len(units)}
            if eligible:
                try:
                    log_path = runner.run_root() / f"recertification_{STAMP}.log"
                    with log_path.open("a", encoding="utf-8") as log, redirect_stdout(log):
                        coverage = rebuild_cards(eligible)
                    for package, count in coverage.items():
                        state[package]["coverage"] = count
                except (OSError, ValueError, AssertionError, KeyError) as card_error:
                    message += f"; partial card rebuild failed: {type(card_error).__name__}: {card_error}"
            write_report("failed", state, message, remaining)
            print(message, file=sys.stderr, flush=True)
            return 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--repair-orphans"]:
        quarantine_lfp01()
    elif sys.argv[1:] == ["--diagnose-lfp01"]:
        diagnose_lfp01()
    elif sys.argv[1:]:
        raise ValueError("Use --repair-orphans, --diagnose-lfp01, or no arguments")
    else:
        code = main()
        quarantine_sort_cache()
        sys.exit(code)
