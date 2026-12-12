"""Row 38: re-check every copy the release-branch moves affect, and repack EVBattery and Zhang to one file per unit.

Reads released files through the loaders and the verified Parquet copies and changes copies, so it runs under the
exclusive change lock (--change) and the long-step supervisor:

    python ..\\battery-field-analysis\\scripts\\run_long.py --step "row 38 re-check" -- ^
        python ..\\battery-field-analysis\\scripts\\raw_read_lock.py --change run <task> -- ^
        python scripts/checks/row38_recheck.py

Per unit, in 4 worker processes:
  repack   EVBattery and Zhang only: the unit's parts, in order, into one Parquet file in a new generation folder next
           to the current parts. Rows and per-column statistics must equal the verified copy exactly. The result is
           staged in manifest.row38.json; manifest.json is not touched.
  re-check every standardized value from the current loader (the moved code) is compared exactly with the copy (the
           repacked file for EVBattery and Zhang). A difference fails the unit; nothing is rebuilt.
           Passing non-repacked copies get their manifest stamped with the current code; repacked ones stay staged.
  --switch only when every unit passed: each repacked unit's old parts and old manifest move to _to_delete and the
           staged manifest becomes manifest.json.

Results go to reports/checks/row38_recheck.csv (one row per unit); --resume skips units already passed with the same
loader and copy fingerprint.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import time
import uuid
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fielddata import processed  # noqa: E402
from scripts.checks import parquet_five_releases as runner  # noqa: E402

BASELINE = ROOT / "reports" / "checks" / "row38_baseline.json"
CSV_PATH = ROOT / "reports" / "checks" / "row38_recheck.csv"
REPACK = ("evbattery", "zhang2023")
STAGED = "manifest.row38.json"
FIELDS = ["package", "unit", "status", "rows", "parts_before", "parts_after", "seconds", "peak_gib",
          "loader_sha256", "copy_fingerprint", "detail"]
GUARD_GIB = 3.0


def affected() -> list[tuple[str, str]]:
    """Copies ready at the row 38 baseline (before the moves); all their loader fingerprints changed."""
    copies = json.loads(BASELINE.read_text(encoding="utf-8"))["copies"]
    return [tuple(k.split("/", 1)) for k, v in sorted(copies.items()) if v["state"] == "ready"]


def fingerprint(manifest) -> str:
    return runner.copy_fingerprint(manifest) if hasattr(runner, "copy_fingerprint") else hashlib.sha256(
        json.dumps([[p["file"], p["bytes"], p["sha256"]] for p in manifest["parts"]], sort_keys=True).encode()
    ).hexdigest()


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def same_stats(a, b) -> bool:
    return json.loads(json.dumps(a, default=str)) == json.loads(json.dumps(b, default=str))


def repack(package: str, unit: str, manifest: dict, guard) -> dict:
    """The unit's parts in order, one Parquet file per run of equal schema; returns the staged manifest (not yet verified)."""
    directory = processed.unit_directory(package, unit)
    staged_path = directory / STAGED
    def intact(staged):
        return all((directory / q["file"]).is_file() and (directory / q["file"]).stat().st_size == q["bytes"]
                   and processed._hashes(directory / q["file"])["sha256"] == q["sha256"] for q in staged["parts"])

    if staged_path.exists():
        staged = json.loads(staged_path.read_text(encoding="utf-8"))
        if staged.get("repacked_from") == fingerprint(manifest) and intact(staged):
            return staged   # a finished repack from an earlier attempt
    parts = manifest["parts"]
    # Consecutive parts with the same schema and attrs go into one file; a schema change starts a new file,
    # as the copy writer does. Most units end with one file.
    groups = []
    for p in parts:
        with pq.ParquetFile(directory / p["file"]) as f:
            schema = f.schema_arrow
        key = (schema, json.dumps(p.get("attrs", {}), sort_keys=True, default=str))
        if groups and groups[-1][0][0].equals(key[0]) and groups[-1][0][1] == key[1]:
            groups[-1][1].append(p)
        else:
            groups.append((key, [p]))
    generation = uuid.uuid4().hex
    out_dir = directory / f"generation={generation}"
    out_dir.mkdir(parents=True, exist_ok=False)
    new_parts, total = [], processed.ColumnStats()
    for number, ((schema, _), members) in enumerate(groups):
        out = out_dir / f"part-{number:06d}.parquet"
        months, invalid = set(), 0
        with pq.ParquetWriter(out, schema, compression="zstd") as writer:
            for p in members:
                with pq.ParquetFile(directory / p["file"]) as f:
                    for batch in f.iter_batches(batch_size=processed.ROW_GROUP_ROWS):
                        writer.write_batch(batch, row_group_size=processed.ROW_GROUP_ROWS)
                months.update(p.get("months") or [p.get("month", "undated")])
                invalid += int(p.get("invalid_time_rows", 0))
                guard()
        rows = 0
        with pq.ParquetFile(out) as f:
            for batch in f.iter_batches(batch_size=100_000):
                total.add(batch)
                rows += batch.num_rows
                guard()
        if rows != sum(p["rows"] for p in members):
            raise processed.StaleProcessed(f"{package} {unit}: repacked file {number} row count differs")
        months = sorted(months)
        new_parts.append({"file": out.relative_to(directory).as_posix(),
                          "month": months[0] if len(months) == 1 else "mixed", "months": months, "rows": rows,
                          "bytes": out.stat().st_size, "sha256": processed._hashes(out)["sha256"],
                          "columns": members[0]["columns"], "attrs": members[0].get("attrs", {}),
                          "invalid_time_rows": invalid})
    if total.rows != manifest["rows"] or not same_stats(total.columns, manifest["column_stats"]):
        raise processed.StaleProcessed(f"{package} {unit}: repacked rows or column stats differ from the verified copy")
    staged = {**manifest, "parts": new_parts, "repacked_from": fingerprint(manifest),
              "repacked_parts_before": len(parts)}
    write_json(staged_path, staged)
    return staged


def check_unit(package: str, unit: str, sources: list, version: dict, guard_gib: float = GUARD_GIB) -> dict:
    start = time.perf_counter()
    rec = {"package": package, "unit": unit, "status": "failed", "rows": 0, "detail": ""}

    def guard():
        if runner.peak_gib() >= guard_gib:
            raise MemoryError(f"peak memory over the {guard_gib:g} GiB guard")

    try:
        manifest = processed._read_manifest(package, unit)
        if manifest.get("verified") is not True or manifest.get("clean") is not False:
            raise processed.StaleProcessed("copy is not a verified raw copy")
        processed.validate(package, unit, sources=sources, version=manifest["code_version"])   # parts whole
        rec["parts_before"] = len(manifest["parts"])
        copy = repack(package, unit, manifest, guard) if package in REPACK else manifest
        if len(copy["parts"]) > processed.MAX_UNIT_PARTS:
            raise processed.StaleProcessed("part-count guard exceeded")
        rec["parts_after"] = len(copy["parts"])
        if manifest.get("standard_view") is False:
            # Copies of raw-loader frames (not the standard view), built and verified by exact frame equality:
            # unit "windows" is the loader's load(), any other unit name is the loader function of that name.
            import fielddata
            import pandas as pd
            loader = fielddata._loader(package)
            raw = (loader.load() if unit == "windows" else getattr(loader, unit)()).reset_index(drop=True)
            restored = pd.concat(processed.iter_load(package, unit, manifest=copy), ignore_index=True)
            pd.testing.assert_frame_equal(restored, raw, check_exact=True)
            stats = processed.ColumnStats()
            stats.add(raw)
            rows = len(raw)
            if stats.rows != manifest["rows"] or not same_stats(stats.columns, manifest["column_stats"]):
                raise processed.StaleProcessed("loader stats differ from the verified copy")
            updated = {**copy, "code_version": version, "verified": True, "column_stats": stats.columns,
                       "sources": sources}
            write_json(processed.unit_directory(package, unit) / "manifest.json", updated)
            rec.update(status="equal", rows=rows, copy_fingerprint=fingerprint(copy))
            rec.update(seconds=round(time.perf_counter() - start, 2), peak_gib=round(runner.peak_gib(), 3),
                       loader_sha256=version.get("loader_sha256", ""))
            return rec
        rows, stats = runner.compare_streams(processed.raw_frames(package, unit),
                                             processed.iter_load(package, unit, manifest=copy), memory_guard=guard)
        processed._assert_unchanged(package, sources)
        if package in REPACK and (stats.rows != manifest["rows"] or not same_stats(stats.columns, manifest["column_stats"])):
            raise processed.StaleProcessed("loader stats differ from the verified copy")
        updated = {**copy, "code_version": version, "verified": True, "column_stats": stats.columns,
                   "sources": sources, "verification_basis": runner.EXACT_BASIS}
        directory = processed.unit_directory(package, unit)
        write_json(directory / (STAGED if package in REPACK else "manifest.json"), updated)
        rec.update(status="staged" if package in REPACK else "equal", rows=rows,
                   copy_fingerprint=fingerprint(copy))
    except Exception as error:   # recorded and reported; nothing is rebuilt
        rec["detail"] = f"{type(error).__name__}: {error}"[:500]
    rec["seconds"] = round(time.perf_counter() - start, 2)
    rec["peak_gib"] = round(runner.peak_gib(), 3)
    rec["loader_sha256"] = version.get("loader_sha256", "")
    return rec


def load_records() -> dict:
    if not CSV_PATH.exists():
        return {}
    with CSV_PATH.open(encoding="utf-8", newline="") as fh:
        return {(r["package"], r["unit"]): r for r in csv.DictReader(fh)}


def append(rec: dict) -> None:
    new = not CSV_PATH.exists()
    with CSV_PATH.open("a", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerow(rec)


def switch(units: list[tuple[str, str]]) -> int:
    """Staged repacks become the copies; old parts and manifests move to _to_delete (never deleted)."""
    trash = processed.cache_root() / "_to_delete" / "row38_repack"
    moved = 0
    for package, unit in units:
        if package not in REPACK:
            continue
        directory = processed.unit_directory(package, unit)
        staged = json.loads((directory / STAGED).read_text(encoding="utf-8"))
        old = processed._read_manifest(package, unit)
        keep = {Path(p["file"]).parts[0] for p in staged["parts"]}
        dest = trash / package / directory.name
        dest.mkdir(parents=True, exist_ok=True)
        tops = {Path(p["file"]).parts[0] for p in old["parts"]}
        tops |= {d.name for d in directory.iterdir() if d.is_dir() and d.name.startswith("generation=")}
        for top in sorted(tops - keep):   # old parts and folders left by failed attempts
            shutil.move(str(directory / top), str(dest / top))
            moved += 1
        shutil.move(str(directory / "manifest.json"), str(dest / "manifest.json"))
        os.replace(directory / STAGED, directory / "manifest.json")
        processed.ready_manifest(package, unit)   # the switched copy must read as ready
    return moved


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--big-guard", type=float, default=10.0, help="GiB guard for the one-at-a-time second pass")
    ap.add_argument("--only", type=int, help="first N units (trial)")
    ap.add_argument("--switch", action="store_true", help="switch the repacked copies after every unit passed")
    a = ap.parse_args(argv)
    units = affected()
    units = units[:a.only] if a.only else units
    done = load_records() if a.resume else {}
    if not a.resume and CSV_PATH.exists() and not a.switch:
        raise SystemExit(f"{CSV_PATH.name} exists: pass --resume to continue it")
    passed = lambda r: r is not None and r["status"] in ("equal", "staged")
    if a.switch:
        missing = [u for u in units if not passed(done.get(u) or load_records().get(u))]
        if missing:
            raise SystemExit(f"switch refused: {len(missing)} units have not passed, e.g. {missing[:3]}")
        print(f"switched: {switch(units)} old part folders moved to _to_delete", flush=True)
        return 0
    todo = [u for u in units if not passed(done.get(u))]
    packages = sorted({p for p, _ in todo})
    sources = {p: processed.verify_sources(p) for p in packages}
    versions = {p: processed.producing_version(p) for p in packages}
    print(f"row 38 re-check: {len(units)} affected copies, {len(units) - len(todo)} already passed, "
          f"{len(todo)} to check", flush=True)
    def run_pass(items, workers, guard_gib, label):
        failed, memory, started = 0, [], time.perf_counter()
        with ProcessPoolExecutor(max_workers=workers, max_tasks_per_child=1) as pool:   # fresh process per unit
            futures = [pool.submit(check_unit, p, u, sources[p], versions[p], guard_gib) for p, u in items]
            for n, f in enumerate(as_completed(futures), 1):
                rec = f.result()
                append(rec)
                if rec["status"] == "failed":
                    if rec["detail"].startswith("MemoryError"):
                        memory.append((rec["package"], rec["unit"]))
                    else:
                        failed += 1
                        print(f"FAILED {rec['package']} {rec['unit']}: {rec['detail']}", flush=True)
                if n % 10 == 0 or n == len(items):
                    el = (time.perf_counter() - started) / 60
                    print(f"{label}: done {n} of {len(items)}, {failed} failed, {len(memory)} deferred for memory, "
                          f"{el:.1f} min, about {el / n * (len(items) - n):.0f} min left", flush=True)
                if failed >= 20:
                    for other in futures:
                        other.cancel()
                    print("stopping: 20 units failed", flush=True)
                    return failed, memory
        return failed, memory

    failed, memory = run_pass(todo, a.workers, GUARD_GIB, "re-check")
    if memory and failed < 20:
        print(f"{len(memory)} units over the {GUARD_GIB:g} GiB guard: second pass one at a time, {a.big_guard:g} GiB guard",
              flush=True)
        more, memory = run_pass(memory, 1, a.big_guard, "re-check large")
        failed += more + len(memory)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
