"""Stream and verify five releases, reuse matching parts, and checkpoint each unit.

Reads released files through existing loaders and the existing processed manifests.
Writes copies, scratch files, source hashes and resumable run records only on the data disk.
Run: python scripts/checks/parquet_five_releases.py
Run small card equivalence gate: python scripts/checks/parquet_five_releases.py --compare
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import ctypes
from ctypes import wintypes
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
import pandas as pd
import pandas.testing as pdt
import pyarrow as pa

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import fielddata
from fielddata import processed

RELEASES = ["stanford_ev", "m5bat-pbacid", "zhou2026", "changan", "rwth-home"]
SMALL = ["beijing_ev", "fei_bus"]
EXACT_BASIS = "all standardized raw rows and values compared exactly with the processed copy"


def run_root():
    path = processed.cache_root() / "_five_release_run"
    path.mkdir(parents=True, exist_ok=True)
    return path


def save(path, record):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
    temporary.replace(path)


def peak_gib():
    if sys.platform != "win32":
        import resource
        scale = 1 if sys.platform == "darwin" else 1024
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1024 ** 3

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return max(counters.PeakWorkingSetSize, counters.PeakPagefileUsage) / 1024 ** 3


def record_path(package, unit):
    return run_root() / f"{package}-{processed.unit_directory(package, unit).name}.json"


class CopyMismatch(ValueError):
    """The standardized raw rows differ from an existing copy."""

    def __init__(self, message, difference=None):
        super().__init__(message)
        self.difference = difference or {}


def _decode_source_values(frame):
    encodings = frame.attrs.get("source_value_encodings", {})
    if not encodings:
        return frame
    result = frame.copy()
    for column, encoding in encodings.items():
        if column not in result.columns or not encoding.startswith("JSON tagged int/string values"):
            raise ValueError(f"Unsupported source value encoding for {column}")

        def decode(value):
            if pd.isna(value):
                return None
            item = json.loads(value)
            kind, decoded = item["type"], item["value"]
            if kind == "str" and isinstance(decoded, str):
                return decoded
            if kind == "int" and isinstance(decoded, int) and not isinstance(decoded, bool):
                return decoded
            raise ValueError(f"Invalid tagged source value in {column}")

        result[column] = result[column].map(decode)
    return result


def compare_streams(raw_frames, copy_frames, memory_guard=None):
    """Compare every value in source order without requiring matching chunk boundaries."""
    raw_iter, copy_iter = iter(raw_frames), iter(copy_frames)
    raw, copy = None, None
    raw_offset = copy_offset = rows = 0
    stats = processed.ColumnStats()
    with ExitStack() as stack:
        for iterator in (raw_iter, copy_iter):
            if hasattr(iterator, "close"):
                stack.callback(iterator.close)
        while True:
            while raw is None or raw_offset == len(raw):
                raw = next(raw_iter, None)
                raw_offset = 0
                if raw is None or len(raw):
                    break
            while copy is None or copy_offset == len(copy):
                copy = next(copy_iter, None)
                copy_offset = 0
                if copy is None or len(copy):
                    break
            if raw is None or copy is None:
                if raw is not None or copy is not None:
                    raise CopyMismatch(f"Row counts differ after {rows} rows")
                if not rows:
                    raise CopyMismatch("Both streams contain no rows")
                return rows, stats
            count = min(len(raw) - raw_offset, len(copy) - copy_offset)
            left = raw.iloc[raw_offset:raw_offset + count].reset_index(drop=True)
            right = copy.iloc[copy_offset:copy_offset + count].reset_index(drop=True)
            stats.add(right)
            try:
                pdt.assert_frame_equal(left, _decode_source_values(right), check_dtype=False, check_exact=True)
            except AssertionError as error:
                decoded = _decode_source_values(right)
                if list(left.columns) != list(decoded.columns):
                    difference = {"row": rows, "column": "<columns>",
                                  "raw": list(left.columns), "copy": list(decoded.columns)}
                else:
                    difference = {}
                    for column in left.columns:
                        equal = left[column].eq(decoded[column]) | (
                            left[column].isna() & decoded[column].isna())
                        different = (~equal.fillna(False)).to_numpy().nonzero()[0]
                        if len(different):
                            index = int(different[0])
                            candidate = {"row": rows + index, "column": column,
                                         "raw": repr(left[column].iloc[index]),
                                         "copy": repr(decoded[column].iloc[index]),
                                         "raw_dtype": str(left[column].dtype),
                                         "copy_dtype": str(decoded[column].dtype)}
                            if not difference or candidate["row"] < difference["row"]:
                                difference = candidate
                    if not difference:
                        difference = {"row": rows, "column": "<metadata>", "reason": str(error)}
                raise CopyMismatch(json.dumps(difference, ensure_ascii=True), difference) from error
            rows += count
            raw_offset += count
            copy_offset += count
            if memory_guard:
                memory_guard()


def compare_existing(package, unit, manifest, memory_guard=None):
    return compare_streams(processed.raw_frames(package, unit),
                           processed.iter_load(package, unit, manifest=manifest),
                           memory_guard=memory_guard)


def _write_sort_cache(frames, path, memory_guard=None):
    """Store independent Arrow slices in one file, with only timestamps retained in memory."""
    batches, times = [], []
    rows = 0
    with path.open("xb") as stream:
        for frame in frames:
            if frame.empty:
                continue
            table = pa.Table.from_pandas(frame, preserve_index=False)
            buffer = pa.BufferOutputStream()
            with pa.ipc.new_stream(buffer, table.schema) as writer:
                writer.write_table(table)
            payload = buffer.getvalue()
            batches.append({"offset": stream.tell(), "bytes": payload.size,
                            "start": rows, "rows": len(frame), "attrs": frame.attrs})
            stream.write(payload)
            times.append(frame["time"].reset_index(drop=True))
            rows += len(frame)
            del table, payload, buffer
            if memory_guard:
                memory_guard()
        if not rows:
            raise CopyMismatch("Released partition contains no unit rows")
        index = pa.Table.from_pandas(pd.DataFrame({"time": pd.concat(times, ignore_index=True)}),
                                    preserve_index=False)
        buffer = pa.BufferOutputStream()
        with pa.ipc.new_stream(buffer, index.schema) as writer:
            writer.write_table(index)
        payload = buffer.getvalue()
        result = {"batches": batches, "rows": rows, "index_offset": stream.tell(),
                  "index_bytes": payload.size}
        stream.write(payload)
    result["sha256"] = processed._hashes(path)["sha256"]
    return result


def _read_sort_cache(path, metadata, memory_guard=None):
    with path.open("rb") as stream:
        stream.seek(metadata["index_offset"])
        with pa.ipc.open_stream(stream.read(metadata["index_bytes"])) as reader:
            times = reader.read_all().to_pandas()["time"]
        order = times.sort_values(kind="stable").index.to_numpy()
        del times
        starts = np.array([batch["start"] for batch in metadata["batches"]])
        for offset in range(0, len(order), 25_000):
            selected = order[offset:offset + 25_000]
            groups = np.searchsorted(starts, selected, side="right") - 1
            fragments = []
            attrs = None
            for group in np.unique(groups):
                batch = metadata["batches"][int(group)]
                positions = np.flatnonzero(groups == group)
                stream.seek(batch["offset"])
                with pa.ipc.open_stream(stream.read(batch["bytes"])) as reader:
                    frame = reader.read_all().to_pandas()
                fragment = frame.iloc[selected[positions] - batch["start"]].copy()
                fragment.index = positions
                fragments.append(fragment)
                attrs = batch["attrs"]
                del frame
                if memory_guard:
                    memory_guard()
            frame = pd.concat(fragments).sort_index().reset_index(drop=True)
            frame.attrs = attrs
            del fragments
            yield frame
            del frame


def compare_legacy_zhou(unit, manifest, memory_guard=None):
    """Match former stable partition ordering with disk-backed, bounded exact slices."""
    from fielddata._standard import from_raw
    from fielddata.loaders import zhou2026

    count = int(fielddata.standard_systems("zhou2026").set_index("unit").loc[unit, "partitions"])
    identity = {"unit": unit, "loader": processed.loader_hash("zhou2026"),
                "sources": processed._source_content(manifest["sources"]), "cache_version": 1}
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    directory = processed.data_root() / "_cache" / "recert_lfp01" / fingerprint
    directory.mkdir(parents=True, exist_ok=True)

    def frames():
        for part in range(count):
            path = directory / f"partition-{part:02d}.arrow"
            metadata_path = path.with_suffix(".json")
            if metadata_path.exists():
                cached = json.loads(metadata_path.read_text(encoding="utf-8"))
                if processed._hashes(path)["sha256"] != cached["sha256"]:
                    raise ValueError(f"Sort cache integrity failed: {path.name}")
            else:
                raw = zhou2026.iter_load(unit, part=part, chunksize=25_000)
                standardized = (from_raw("zhou2026", unit, frame) for frame in raw)
                with ExitStack() as stack:
                    if hasattr(raw, "close"):
                        stack.callback(raw.close)
                    stack.callback(standardized.close)
                    cached = _write_sort_cache(standardized, path, memory_guard)
                save(metadata_path, cached)
            yield from _read_sort_cache(path, cached, memory_guard)

    return compare_streams(frames(), processed.iter_load("zhou2026", unit, manifest=manifest),
                           memory_guard=memory_guard)


def worker(package, unit, guard_gib=3.0, exact=False):
    start = time.perf_counter()
    record = {"package": package, "unit": unit, "status": "error", "error": "", "rows": 0, "bytes": 0}
    try:
        def guard():
            if peak_gib() >= guard_gib:
                raise MemoryError(f"Conversion exceeded the {guard_gib:g} GiB peak-memory guard")

        from fielddata.loaders.changan import ArrowParseUnsupported

        def with_engine(action):
            # The pyarrow path declines rather than guesses; the whole unit then restarts on pandas.
            if package != "changan":
                return action("pandas")
            try:
                record["engine"] = "arrow"
                return action("arrow")
            except ArrowParseUnsupported as error:
                print(f"{package} {unit}: pandas parse instead: {error}", flush=True)
                record["engine"], record["arrow_declined"] = "pandas", str(error)
                return action("pandas")

        def rebuild(engine):
            writer = processed._Writer(package, unit, sources, version)
            try:
                for frame in processed.raw_frames(package, unit, engine=engine):
                    writer.append(frame)
                    guard()
                processed._assert_unchanged(package, sources)
                return writer.finish(memory_guard=guard)
            finally:
                writer.abort()

        sources = json.loads((run_root() / f"{package}-sources.json").read_text(encoding="utf-8"))
        version = processed.producing_version(package)
        if exact:
            manifest = processed._read_manifest(package, unit)
            if manifest.get("verified") is not True or manifest.get("clean") is not False:
                raise processed.StaleProcessed(f"{package} {unit}: old copy is not verified raw data")
            processed.validate(package, unit, sources=sources, version=manifest["code_version"])
            try:
                _, stats = compare_existing(package, unit, manifest, memory_guard=guard)
            except CopyMismatch as error:
                record["exact_difference"] = str(error)
                record["first_difference"] = error.difference
                record["parts_before"] = len(manifest["parts"])
                save(record_path(package, unit), record)
                legacy_equal = False
                if package == "zhou2026" and all(
                        part["file"].startswith("month=") for part in manifest["parts"]):
                    try:
                        _, stats = compare_legacy_zhou(unit, manifest, memory_guard=guard)
                    except CopyMismatch as legacy_error:
                        record["legacy_difference"] = str(legacy_error)
                        save(record_path(package, unit), record)
                    else:
                        legacy_equal = True
                        record["comparison_order"] = "stable timestamp order within each source partition"
                if legacy_equal:
                    record["status"] = "reverified"
                else:
                    manifest = with_engine(rebuild)
                    _, stats = compare_existing(package, unit, manifest, memory_guard=guard)
                    record["status"] = "built"
            else:
                record["status"] = "reverified"
            processed._assert_unchanged(package, sources)
            manifest.update(code_version=version, verified=True, column_stats=stats.columns,
                            sources=sources, verification_basis=EXACT_BASIS)
            if "comparison_order" in record:
                manifest["comparison_order"] = record["comparison_order"]
        else:
            try:
                manifest = processed.ready_manifest(package, unit)
            except (processed.StaleProcessed, OSError, ValueError, KeyError) as reason:
                record["stale_reason"] = str(reason)
                try:
                    manifest = with_engine(lambda engine: processed.certify_existing(
                        package, unit, sources=sources, version=version, memory_guard=guard, engine=engine))
                except processed.StaleProcessed as error:
                    print(f"{package} {unit}: rebuilding: {error}", flush=True)
                    record["certify_failed"] = str(error)
                    manifest = with_engine(rebuild)
                    record["status"] = "built"
                else:
                    record["status"] = "reverified"
            else:
                processed.validate(package, unit, sources=sources, version=version)
                record["status"] = "reused"
        record["rows"] = manifest["rows"]
        record["parts_after"] = len(manifest["parts"])
        record["bytes"] = sum(part["bytes"] for part in manifest["parts"])
        peak = peak_gib()
        if peak >= guard_gib:
            raise MemoryError(f"Peak memory {peak:.3f} GiB exceeds the {guard_gib:g} GiB guard")
        manifest["peak_memory_gib"] = peak
        manifest["verification_seconds"] = time.perf_counter() - start
        save(processed.unit_directory(package, unit) / "manifest.json", manifest)
    except Exception as error:
        record["status"] = "error"
        record["error"] = f"{type(error).__name__}: {error}"
        print(record["error"], file=sys.stderr, flush=True)
    finally:
        record["seconds"] = time.perf_counter() - start
        record["peak_memory_gib"] = peak_gib()
        save(record_path(package, unit), record)
    return int(record["status"] == "error")


def compare():
    from scripts.facts.data_cards import Unit, frames_raw, measure_frames, time_kind

    records = []
    for package in SMALL:
        sources = processed.verify_sources(package)
        save(run_root() / f"{package}-sources.json", sources)
        table = fielddata.standard_systems(package)
        for unit in table.loc[table.standard_status.eq("supported"), "unit"].astype(str):
            code = worker(package, unit)
            if code:
                raise RuntimeError(f"{package} {unit}: conversion failed. See {record_path(package, unit)}")
            expected = Unit()
            for frame in frames_raw(package, unit):
                expected.add(frame, time_kind(frame, package))
            raw = measure_frames(lambda: frames_raw(package, unit), package)
            copy = measure_frames(lambda: processed.iter_load(package, unit), package)
            different = [key for key in raw if raw[key] != copy[key]]
            legacy_different = [key for key in raw if raw[key] != expected.row()[key]]
            row = {"package": package, "unit": unit, "equal": not different and not legacy_different,
                   "different_fields": different, "legacy_different_fields": legacy_different, "values": copy}
            records.append(row)
            save(run_root() / "card_equivalence.json", records)
            if not row["equal"]:
                raise AssertionError(f"{package} {unit}: card mismatch: {different}; prior builder: {legacy_different}")
        print(f"{package}: all card values equal from raw and verified Parquet", flush=True)


def later_seconds(packages, seconds_per_byte):
    """Project untimed releases from their existing copy sizes, explicitly an estimate."""
    import statistics
    total = 0.0
    for package in packages:
        table = fielddata.standard_systems(package)
        sizes, missing = [], 0
        for unit in table.loc[table.standard_status.eq("supported"), "unit"].astype(str):
            try:
                processed.ready_manifest(package, unit)
            except (processed.StaleProcessed, OSError, ValueError, KeyError):
                try:
                    manifest = processed._read_manifest(package, unit)
                except processed.StaleProcessed:
                    missing += 1
                else:
                    sizes.append(sum(p["bytes"] for p in manifest["parts"]))
        if sizes:
            total += (sum(sizes) + missing * statistics.median(sizes)) * seconds_per_byte
        elif missing:
            raise ValueError(f"{package}: no existing copy sizes for a remaining-run projection")
    return total


def comparisons_passed(records):
    expected = set()
    for package in SMALL:
        table = fielddata.standard_systems(package)
        expected.update((package, unit) for unit in
                        table.loc[table.standard_status.eq("supported"), "unit"].astype(str))
    return bool(expected) and {(r.get("package"), r.get("unit")) for r in records} == expected and all(
        r.get("equal") is True for r in records)


def run(packages, workers=4, hours=6.0, *, exact=False, on_unit=None, sources_by_package=None):
    gate = run_root() / "card_equivalence.json"
    if not gate.exists():
        raise ValueError("Run --compare first. No heavy conversion may start before the card equivalence gate.")
    comparisons = json.loads(gate.read_text(encoding="utf-8"))
    if not comparisons_passed(comparisons):
        raise ValueError("Small-release card equivalence gate failed or is incomplete")
    failed, stopped = 0, False
    summary = {"releases": packages, "units": [], "stopped": False, "reason": "", "workers": workers}
    start = time.perf_counter()
    guard_gib = min(3.0, 7.5 / workers)
    logs = run_root() / "logs"
    logs.mkdir(exist_ok=True)
    for package_index, package in enumerate(packages):
        table = fielddata.standard_systems(package)
        units = list(table.loc[table.standard_status.eq("supported"), "unit"].astype(str))
        if len(units) != len(table):
            raise ValueError(f"{package}: unsupported units must be resolved before claiming full coverage")
        pending = []
        for unit in units:
            try:
                manifest = processed.ready_manifest(package, unit)
                if exact:
                    if manifest.get("verification_basis") != EXACT_BASIS:
                        pending.append(unit)
                    else:
                        processed.validate(package, unit, sources=manifest["sources"],
                                           version=manifest["code_version"])
            except (processed.StaleProcessed, OSError, ValueError, KeyError):
                pending.append(unit)
        done = len(units) - len(pending)
        # One release-level checksum pass avoids hashing a shared archive again for each unit.
        if pending:
            print(f"{package}: verifying source checksums for {len(pending)} pending units", flush=True)
            if sources_by_package is None:
                sources = processed.verify_sources(package)
            else:
                sources = sources_by_package[package]
                processed._assert_unchanged(package, sources)
            save(run_root() / f"{package}-sources.json", sources)
        weights = {unit: 1.0 for unit in pending}
        if package == "changan":  # published per-vehicle row counts weight the projection
            from fielddata.loaders import changan
            rows = changan.fleet().set_index("veh")["rows"]
            weights = {unit: float(rows.get(unit, rows.median())) for unit in pending}
        package_start = time.perf_counter()
        queue, running, finished_weight = list(pending), {}, 0.0
        while queue or running:
            limit_reached = time.perf_counter() - start >= hours * 3600
            while queue and len(running) < workers and not stopped and not limit_reached:
                unit = queue.pop(0)
                log = (logs / f"{package}-{processed.unit_directory(package, unit).name}.log").open("w", encoding="utf-8")
                command = [sys.executable, str(Path(__file__).resolve()), "--worker", package, unit,
                           "--guard-gib", str(guard_gib)]
                if exact:
                    command.append("--exact")
                process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
                running[unit] = (process, log)
            if not running:
                if limit_reached and queue:
                    stopped = True
                    summary["reason"] = (f"{package}: stopped at the {hours:g}-hour mark with {len(queue)} units "
                                         "not started; the next run resumes")
                break
            time.sleep(2)
            for unit, (process, log) in list(running.items()):
                code = process.poll()
                if code is None:
                    continue
                log.close()
                del running[unit]
                record = json.loads(record_path(package, unit).read_text(encoding="utf-8"))
                summary["units"].append(record)
                finished_weight += weights[unit]
                if code:
                    failed += 1
                    print(f"{package} {unit}: {record['error']}", flush=True)
                else:
                    done += 1
                wall = time.perf_counter() - package_start
                left_weight = sum(weights.values()) - finished_weight
                remaining = wall / finished_weight * left_weight if finished_weight else 0.0
                print(f"release {package}: done {done} of {len(units)} units, est. {remaining / 3600:.2f} hours left; "
                      f"unit {unit}: {record['status']} in {record['seconds'] / 60:.1f} min, "
                      f"peak {record['peak_memory_gib']:.3f} GiB", flush=True)
                if len(summary["units"]) == 3 or (len(summary["units"]) > 3 and len(summary["units"]) % 25 == 0):
                    completed_bytes = sum(r["bytes"] for r in summary["units"] if r["status"] != "error")
                    completed_seconds = sum(r["seconds"] for r in summary["units"] if r["status"] != "error")
                    future = (later_seconds(packages[package_index + 1:], completed_seconds / completed_bytes / workers)
                              if completed_bytes else 0)
                    remaining_run = remaining + future
                    summary["projected_remaining_hours"] = remaining_run / 3600
                    print(f"{package}: projected total {(wall + remaining) / 3600:.2f} hours with {workers} workers; "
                          f"remaining run {remaining_run / 3600:.2f} hours", flush=True)
                if failed >= 2 and not stopped:
                    stopped = True
                    summary["reason"] = "Stopped after two failed unit attempts; running units finish first"
                summary.update(stopped=stopped, seconds=time.perf_counter() - start)
                save(run_root() / "summary.json", summary)
                if on_unit is not None:
                    on_unit(record)
        summary.update(stopped=stopped, seconds=time.perf_counter() - start)
        save(run_root() / "summary.json", summary)
        if stopped:
            print(summary["reason"], flush=True)
            break
    return 0 if not failed else 1


def report(review_path):
    import pandas as pd
    from scripts.facts.data_cards import CACHE

    cache = pd.read_csv(CACHE, dtype=str, keep_default_na=False).drop_duplicates(
        ["package", "sub_release", "unit"], keep="last")
    summary_path = run_root() / "summary.json"
    run_summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
    gate_path = run_root() / "card_equivalence.json"
    comparisons = json.loads(gate_path.read_text(encoding="utf-8")) if gate_path.exists() else []
    gate_result = ("Small-release gate passed for every supported Beijing EV and Fei Bus unit, including equality with the prior card accumulator."
                   if comparisons_passed(comparisons) else
                   "No complete passing small-release comparison is recorded. Run --compare before conversion.")
    lines = ["# Five-release Parquet review", "", "Basis: raw released values after standard unit and sign conversion.",
             "New measurements use complete verified units, without cleaning, sampling, resampling or hand-filled values.",
             "Prior successful raw measurements, including the earlier Changan sample, are retained separately.", "",
             "| Release | Card coverage / total | Units remeasured from current copies / total | Current verified copies | Rows in verified copies | Conversion and verification minutes | Peak GiB |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    status = ROOT / "STATUS.md"
    text = status.read_text(encoding="utf-8")
    errors = []
    for package in RELEASES:
        units = list(fielddata.standard_systems(package).unit.astype(str))
        manifests, records, unavailable = [], [], {}
        for unit in units:
            try:
                manifest = processed.ready_manifest(package, unit)
                manifests.append(manifest)
                physical = any(c in {"pack_voltage", "pack_current", "cell_v_max", "cell_v_min", "cell_v_mean"}
                               or (c.startswith("cell_v_") and c.removeprefix("cell_v_").isdigit())
                               for c in manifest["column_stats"])
                if not physical:
                    errors.append((package, unit, "Schema limitation: the existing standard mapping has no standardized voltage or current. Electrical channels remain under source names. Copy statistics are verified, but telemetry-contract compliance is incomplete."))
            except (processed.StaleProcessed, OSError, ValueError, KeyError) as error:
                unavailable[unit] = f"{type(error).__name__}: {error}"
            path = record_path(package, unit)
            if path.exists():
                records.append(json.loads(path.read_text(encoding="utf-8")))
        measured = cache[cache.package.eq(package) & cache.status.eq("measured") & cache.unit.isin(units)]
        missing = cache[cache.package.eq(package) & cache.status.eq("error") & cache.unit.isin(units)]
        conversion_errors = {r["unit"]: r["error"] for r in records if r["status"] == "error"}
        notes = dict(zip(missing.unit, missing.note))
        for unit in units:
            if unit in unavailable or unit not in set(measured.unit):
                error = conversion_errors.get(unit) or notes.get(unit) or unavailable.get(unit) or "No measured unit result recorded"
                if unit in set(measured.unit):
                    error += ". Previously measured raw values retained, not remeasured in this run."
                errors.append((package, unit, error))
        seconds = sum(r["seconds"] for r in records)
        peak = max((r["peak_memory_gib"] for r in records), default=0)
        rows = sum(m["rows"] for m in manifests)
        size = sum(p["bytes"] for m in manifests for p in m["parts"])
        fresh = measured[measured.reader.isin(["verified Parquet", "verified Parquet or raw standard fallback"])
                         & ~measured.unit.isin(unavailable)]
        minutes = f"{seconds / 60:.2f}" if records else "not run"
        peak_text = f"{peak:.3f}" if records else "not run"
        lines.append(f"| {package} | {len(measured)} / {len(units)} | {len(fresh)} / {len(units)} | "
                     f"{len(manifests)} / {len(units)} | {rows} | {minutes} | {peak_text} |")
        replacement = (f"| {package} | yes | {'yes' if len(manifests) == len(units) else 'partial'} | "
                       f"{rows} | {size} | {'yes' if len(manifests) == len(units) else 'no'} |")
        marker = "## Layer 2 rebuild and extension, 2026-10-18"
        before, _, after = text.partition(marker)
        table, separator, rest = after.partition("\n## ")
        import re
        table = re.sub(r"^\| " + re.escape(package) + r" \|.*$", replacement, table, flags=re.MULTILINE)
        text = before + marker + table + (separator + rest if separator else "")
    status.write_text(text, encoding="utf-8", newline="\n")
    lines += ["", "## Critical", "",
              f"- {gate_result}",
              "- Active engine measurement now prefers current verified full-cell, snippet and snapshot copies. Frozen rules_final, thresholds and paper results are unchanged.",
              f"- Run outcome: {run_summary.get('reason') or ('No timing or failure gate recorded' if run_summary else 'No conversion summary recorded')}.",
              "- Stanford hit the initial 3 GiB guard. Its resume path now standardizes bounded session slices, covered by a focused test. A fresh held-data run is still required before declaring that repair verified.",
              "- Pb1:bsc reproduces all raw standard values, but the existing mapping leaves its battery voltage and current under source names. Its copy is statistics-verified, not a fully compliant telemetry view. That mapping needs a source-backed follow-up, not a guessed conversion after the timing stop.",
              "- Shared archive SHA-256 verification is a separate once-per-release prepass. Column counts, nulls and envelopes are computed in the conversion or recertification pass and checked against every Parquet row.",
              "- The resume runner projects later releases from existing copy bytes and observed verification throughput. The initial run used only the timed release's remaining-time projection.",
              "", "## Less important", "",
              "- Stanford retains the existing pack-voltage-only signal copy. Other signals have independent clocks and are not joined.",
              "- Older copies for other releases remain raw fallbacks until full-stat certification. They are not silently trusted.",
              "- Review time for the maintainer: 10 minutes, plus any decision on remaining conversion time.",
              "- Existing successful raw measurements are retained for unconverted units. They are not counted as remeasured from current verified copies.",
              "", "## Units incomplete or requiring current-copy remeasurement", "", "| Release | Unit | Exact recorded error or remaining work |", "|---|---|---|"]
    for package, unit, error in errors:
        lines.append(f"| {package} | {unit} | {error.replace('|', '/').replace(chr(10), ' ')} |")
    if not errors:
        lines.append("| none | none | none |")
    lines += ["", "## Reproduction", "",
              "From the public development repository:", "",
              "```text",
              r'python "..\battery-field-analysis\scripts\raw_read_lock.py" run parquet-five python scripts\checks\parquet_five_releases.py --compare',
              r'python "..\battery-field-analysis\scripts\raw_read_lock.py" --change run parquet-five python scripts\checks\parquet_five_releases.py',
              r"python scripts\facts\data_cards.py --remeasure --verified-only stanford_ev m5bat-pbacid zhou2026 changan rwth-home",
              "```", "",
              "The verified-only measurement run respects a conversion stop without starting another slow raw scan.",
              "The raw-read lease was added by a parallel infrastructure task during this run. Resume commands use its automatic heartbeat wrapper. Do not nest it inside an already guarded paper-stage command.",
              "Coverage uses standard-view build units. M5BAT Pb1 has two source units, BMS and BSC, not two physical batteries.",
              "Run records and source hashes are on the data disk under `_processed/_five_release_run/`.",
              "Per-unit manifests hold complete column statistics and provenance. Timing includes verification work, not only writing.",
              ""]
    Path(review_path).write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join(lines[6:13]), flush=True)
    print(f"Units incomplete or requiring current-copy remeasurement: {len(errors)}", flush=True)


def stamp():
    """Link matching certified loader contents to their final committed revision without rereading data."""
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout.strip()
    count = 0
    for package in RELEASES:
        version = processed.producing_version(package)
        for unit in fielddata.standard_systems(package).unit.astype(str):
            try:
                manifest = processed.ready_manifest(package, unit)
            except (processed.StaleProcessed, OSError, ValueError, KeyError):
                continue
            manifest["certified_loader_git_hash"] = version["loader_git_hash"]
            manifest["certification_git_revision"] = revision
            save(processed.unit_directory(package, unit) / "manifest.json", manifest)
            count += 1
    print(f"Linked {count} current verified manifests to committed loader provenance; other units untouched")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="*")
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--worker", nargs=2, metavar=("PACKAGE", "UNIT"))
    parser.add_argument("--report", metavar="REVIEW_PATH")
    parser.add_argument("--stamp", action="store_true")
    parser.add_argument("--workers", type=int, default=4, help="Independent units converted at once")
    parser.add_argument("--hours", type=float, default=6.0, help="Start no new unit after this wall time")
    parser.add_argument("--guard-gib", type=float, default=3.0, help="Per-worker peak-memory guard")
    parser.add_argument("--exact", action="store_true", help="Compare every standardized value before reuse")
    args = parser.parse_args()
    if args.worker:
        return worker(*args.worker, guard_gib=args.guard_gib, exact=args.exact)
    if args.report:
        report(args.report)
        return 0
    if args.stamp:
        stamp()
        return 0
    if args.compare:
        compare()
        return 0
    packages = args.packages or RELEASES
    if set(packages) - set(RELEASES + SMALL):
        parser.error("Only the five requested releases and the two small comparison releases may be converted")
    return run(packages, workers=args.workers, hours=args.hours, exact=args.exact)


if __name__ == "__main__":
    sys.exit(main())
