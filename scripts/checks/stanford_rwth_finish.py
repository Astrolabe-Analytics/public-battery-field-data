"""Prove every RWTH Home copy, then finish Stanford EV1 within a 6 GiB guard.

Reads released files only through loaders and processed source verification.
Writes incremental records and verified copies to the configured data disk.
Run under battery-field-analysis scripts/raw_read_lock.py --change run (it changes copies).
"""
from __future__ import annotations

import argparse
from collections import Counter
import io
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import fielddata
from fielddata import processed
from scripts.checks.parquet_five_releases import peak_gib, save


def run_root():
    path = processed.cache_root() / "_five_release_run" / "stanford_rwth_finish"
    path.mkdir(parents=True, exist_ok=True)
    return path


def provenance_reason(manifest, package):
    """Require recorded producer identity and an unchanged loader/mapping history."""
    old = manifest["code_version"]
    revision = old.get("revision")
    if not revision:
        return "No recorded producing revision"
    loader = Path(fielddata._loader(package).__file__).relative_to(ROOT)
    paths = [str(loader), "fielddata\\_standard.py", "fielddata\\counting.py",
             "fielddata\\registry.py", "fielddata\\__init__.py", "fielddata\\config.py"]
    paths.extend(str(path.relative_to(ROOT)) for path in
                 (ROOT / "fielddata" / "loaders").glob("_*.py"))
    history = subprocess.run(["git", "log", "--format=%H", f"{revision}..HEAD", "--", *paths],
                             cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    if history:
        return "Loader or shared standardizing code changed since recorded revision"
    if old.get("loader_sha256") != processed.loader_hash(package):
        return "No matching recorded loader fingerprint"
    if not manifest.get("verified") or not manifest.get("column_stats"):
        return "No recorded full-stat certification"
    return ""


def worker(package, unit, *, force_conversion=False):
    start = time.perf_counter()
    record = {"package": package, "unit": unit, "status": "error", "error": ""}
    guard_gib = 6.0

    def guard():
        peak = peak_gib()
        if peak >= guard_gib:
            raise MemoryError(f"Conversion exceeded the {guard_gib:g} GiB peak-memory guard ({peak:.3f} GiB)")

    try:
        sources = json.loads((run_root() / f"{package}-sources.json").read_text(encoding="utf-8"))
        version = processed.producing_version(package)
        engine = "arrow" if package == "rwth-home" else "pandas"
        try:
            old = processed._read_manifest(package, unit)
        except processed.StaleProcessed as error:
            record["provenance_rejected"] = str(error)
            old = None
        if old is not None:
            record["provenance_rejected"] = provenance_reason(old, package)
        if old is not None and not record["provenance_rejected"] and not force_conversion:
            manifest = processed.validate(package, unit, sources=sources, version=version)
            manifest.update(sources=sources, code_version=version,
                            verification_basis="verified by provenance")
            record["status"] = "verified by provenance"
        else:
            try:
                if force_conversion:
                    raise processed.StaleProcessed("Explicit bounded session-slice conversion requested")
                manifest = processed.certify_existing(package, unit, sources=sources, version=version,
                                                       memory_guard=guard, engine=engine)
            except processed.StaleProcessed as error:
                record["copy_failed"] = str(error)
                writer = processed._Writer(package, unit, sources, version)
                for frame in processed.raw_frames(package, unit, engine=engine):
                    writer.append(frame)
                    guard()
                processed._assert_unchanged(package, sources)
                manifest = writer.finish(memory_guard=guard)
                record["status"] = "reconverted" if old is not None else "converted"
            else:
                record["status"] = "full check"
        guard()
        manifest.update(peak_memory_gib=peak_gib(), verification_seconds=time.perf_counter() - start)
        save(processed.unit_directory(package, unit) / "manifest.json", manifest)
        processed.ready_manifest(package, unit)
        record["rows"] = manifest["rows"]
    except Exception as error:
        record.update(status="error", error=f"{type(error).__name__}: {error}")
        print(record["error"], file=sys.stderr, flush=True)
    finally:
        record.update(seconds=time.perf_counter() - start, peak_memory_gib=peak_gib())
        save(run_root() / f"{package}-{unit}.json", record)
    return int(record["status"] == "error")


def final_validation():
    started = time.perf_counter()
    stats = processed.ColumnStats()
    for frame in processed.raw_frames("rwth-home", "07"):
        stats.add(frame)
    manifest = processed.ready_manifest("rwth-home", "07")
    differences = {column: {"native": stats.columns.get(column),
                            "copy": manifest["column_stats"].get(column)}
                   for column in stats.columns.keys() | manifest["column_stats"].keys()
                   if stats.columns.get(column) != manifest["column_stats"].get(column)}
    proof = {"rows": stats.rows, "copy_rows": manifest["rows"], "differences": differences,
             "seconds": time.perf_counter() - started}
    save(run_root() / "rwth-home-07-native-check.json", proof)
    if stats.rows != manifest["rows"] or differences:
        raise processed.StaleProcessed(f"RWTH Home 07 differs from the default raw loader: {differences}")
    print("RWTH Home 07: every column statistic matches the default pandas raw loader", flush=True)
    code = worker("stanford_ev", "EV1", force_conversion=True)
    summary = json.loads((run_root() / "summary.json").read_text(encoding="utf-8"))
    record = json.loads((run_root() / "stanford_ev-EV1.json").read_text(encoding="utf-8"))
    summary["initial_stanford_check"] = next(r for r in summary["units"] if r["package"] == "stanford_ev")
    summary["units"] = [r for r in summary["units"] if r["package"] != "stanford_ev"] + [record]
    summary["final_validation_seconds"] = time.perf_counter() - started
    summary["status"] = "failed" if code else "verified"
    save(run_root() / "summary.json", summary)
    print(f"Stanford EV1: {record['status']}, {record['seconds'] / 60:.2f} min, "
          f"peak {record['peak_memory_gib']:.3f} GiB", flush=True)
    return code


def run():
    started = time.perf_counter()
    if (run_root() / "summary.json").exists():
        save(run_root() / "earlier-summary.json",
             json.loads((run_root() / "summary.json").read_text(encoding="utf-8")))
    summary = {"units": [], "source_seconds": {}, "status": "running"}
    failures = 0
    for package in ("rwth-home", "stanford_ev"):
        units = list(fielddata.standard_systems(package).unit.astype(str))
        expected = [f"{number:02d}" for number in range(1, 22)] if package == "rwth-home" else ["EV1"]
        if sorted(units) != expected:
            raise ValueError(f"{package}: expected all units {expected}, found {units}")
        print(f"{package}: hashing every raw source", flush=True)
        source_start = time.perf_counter()
        sources = processed.verify_sources(package)
        save(run_root() / f"{package}-sources.json", sources)
        summary["source_seconds"][package] = time.perf_counter() - source_start
        for index, unit in enumerate(expected, 1):
            path = run_root() / f"{package}-{unit}.json"
            if path.exists():
                record = json.loads(path.read_text(encoding="utf-8"))
                if record["status"] != "error":
                    try:
                        processed.ready_manifest(package, unit)
                    except processed.StaleProcessed:
                        pass
                    else:
                        if package != "stanford_ev" or record["status"] == "reconverted":
                            summary["units"].append(record)
                            continue
            with (run_root() / f"{package}-{unit}.log").open("w", encoding="utf-8") as log:
                command = [sys.executable, str(Path(__file__).resolve()), "--worker", package, unit]
                if package == "stanford_ev":
                    command.append("--force-conversion")
                result = subprocess.run(command, cwd=ROOT,
                                        stdout=log, stderr=subprocess.STDOUT)
            record = json.loads(path.read_text(encoding="utf-8"))
            summary["units"].append(record)
            print(f"{package}: done {index} of {len(expected)} units, {unit}: {record['status']}, "
                  f"{record['seconds'] / 60:.2f} min, peak {record['peak_memory_gib']:.3f} GiB"
                  + (f", {record['error']}" if result.returncode else ""), flush=True)
            summary["seconds"] = time.perf_counter() - started
            save(run_root() / "summary.json", summary)
            if result.returncode:
                failures += 1
                if package == "stanford_ev" or failures >= 2:
                    summary["status"] = "failed"
                    save(run_root() / "summary.json", summary)
                    return 1
    summary.update(status="failed" if failures else "verified", seconds=time.perf_counter() - started)
    save(run_root() / "summary.json", summary)
    return int(bool(failures))


def report():
    import pandas as pd
    from scripts.facts.data_cards import CACHE

    summary = json.loads((run_root() / "summary.json").read_text(encoding="utf-8"))
    if summary["status"] != "verified":
        raise ValueError("The full run is not verified")
    cards = pd.read_csv(ROOT / "data" / "data_cards.csv", dtype=str, keep_default_na=False)
    cache = pd.read_csv(CACHE, dtype=str, keep_default_na=False).drop_duplicates(
        ["package", "sub_release", "unit"], keep="last")
    for package in ("rwth-home", "stanford_ev"):
        expected = [f"{number:02d}" for number in range(1, 22)] if package == "rwth-home" else ["EV1"]
        manifests = [processed.ready_manifest(package, unit) for unit in expected]
        measured = cache[cache.package.eq(package) & cache.unit.isin(expected)]
        if (set(measured.unit) != set(expected) or not measured.status.eq("measured").all()
                or not measured.reader.eq("verified Parquet").all()):
            raise ValueError(f"{package}: card cache is not measured entirely from verified copies")
        card = cards[cards.package.eq(package)]
        if (len(card) != 1 or int(card.iloc[0].units_measured) != len(expected)
                or int(card.iloc[0].units_in_loader) != len(expected)):
            raise ValueError(f"{package}: incomplete card coverage")
        records = [row for row in summary["units"] if row["package"] == package]
        print(f"{package}: copies and cards {len(expected)}/{len(expected)}, "
              f"rows {sum(m['rows'] for m in manifests)}, "
              f"bytes {sum(p['bytes'] for m in manifests for p in m['parts'])}")
        routes = Counter(row["status"] for row in records)
        print(f"  routes {dict(routes)}, worker minutes {sum(r['seconds'] for r in records) / 60:.2f}, "
              f"peak {max(r['peak_memory_gib'] for r in records):.3f} GiB")
    for relative in ("data/data_cards.csv", "fielddata/package_facts.csv"):
        baseline = subprocess.run(["git", "show", f"HEAD:{relative}"], cwd=ROOT, check=True,
                                  capture_output=True, text=True, encoding="utf-8").stdout
        old = pd.read_csv(io.StringIO(baseline), dtype=str, keep_default_na=False)
        new = pd.read_csv(ROOT / relative, dtype=str, keep_default_na=False)
        mask_old = ~old.package.isin(("rwth-home", "stanford_ev"))
        mask_new = ~new.package.isin(("rwth-home", "stanford_ev"))
        pd.testing.assert_frame_equal(old[mask_old].reset_index(drop=True),
                                      new[mask_new].reset_index(drop=True))
        print(f"{relative}: {int(mask_old.sum())} unselected rows unchanged")
    print(f"Initial run wall minutes {summary['seconds'] / 60:.2f}, "
          f"final validation minutes {summary.get('final_validation_seconds', 0) / 60:.2f}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker", nargs=2, metavar=("PACKAGE", "UNIT"))
    parser.add_argument("--force-conversion", action="store_true")
    parser.add_argument("--final-validation", action="store_true",
                        help="Check reconverted RWTH 07 with pandas and explicitly convert Stanford EV1")
    parser.add_argument("--report", action="store_true", help="Check full card coverage and unselected outputs")
    args = parser.parse_args()
    if args.report:
        report()
    else:
        raise SystemExit(worker(*args.worker, force_conversion=args.force_conversion) if args.worker else
                         final_validation() if args.final_validation else run())
