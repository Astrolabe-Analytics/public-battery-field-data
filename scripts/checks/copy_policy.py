"""Time one original-loader unit per release, without building or verifying copies.

Reads saved manifests for representative selection and originals through loaders.
Writes an incremental policy CSV. Run under the shared raw-read lease.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def measure(package):
    import pandas as pd
    import fielddata
    from fielddata import processed
    from fielddata._standard import raw_frame

    manifests = []
    for path in (processed.cache_root() / package).glob("unit=*/manifest.json"):
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifests.append((manifest["rows"], manifest["unit"]))
    unit = sorted(manifests)[len(manifests) // 2][1] if manifests else None
    tick = time.perf_counter()
    loader = fielddata._loader(package)
    if package == "cell_to_pack":
        raise ValueError("Original telemetry is executable pickle. Loader only reads sandbox-converted Parquet.")
    if package == "giu_ebike":
        unit = "pack"
        frames = (loader.load(recording=name) for name in loader.RECORDINGS)
    elif package == "cornejo_stabl":
        unit = "system"
        frames = [loader.load()]
    elif package == "li2026_evfault":
        unit = "all released windows"
        frames = [loader.load()]
    elif package == "rise_conbat":
        table = loader.systems()
        unit = str(table.unit.iloc[len(table) // 2])
        windows = loader.windows()
        window = windows.window.iloc[len(windows) // 2]
        unit_label = f"{unit}, window={window}"
        frames = [loader.load(window, unit=unit)]
        unit = unit_label
    else:
        if unit is None:
            table = fielddata.standard_systems(package)
            table = table[table.standard_status == "supported"]
            if table.empty:
                raise ValueError("No supported representative unit.")
            unit = str(table.unit.iloc[len(table) // 2])
        if package == "stanford_ev":
            frames = loader.iter_load(session=loader.sessions().session.tolist(), chunksize=100_000)
        elif package == "schaeffer":
            frames = loader.load(system=int(unit), chunksize=100_000)
        elif package == "m5bat-pbacid":
            frames = loader.iter_load(source=unit.rsplit(":", 1)[1], chunksize=100_000)
        elif package in {"rwth-home", "zhou2026", "tumftm"}:
            frames = loader.iter_load(unit, chunksize=100_000)
        elif package == "changan":
            frames = loader.load(unit, chunksize=25_000)
        else:
            frames = [raw_frame(package, unit)]
    rows = 0
    for frame in frames:
        if not isinstance(frame, pd.DataFrame):
            raise TypeError(f"{package}: loader returned {type(frame).__name__}, not a DataFrame")
        rows += len(frame)
    print(json.dumps(dict(unit=unit, rows=rows, seconds=time.perf_counter() - tick)))


def run(output, saved):
    from fielddata.registry import PACKAGES

    fields = ["release", "policy", "seconds", "timing_source", "unit", "rows", "status"]
    done = {}
    if output.exists():
        with output.open(encoding="utf-8", newline="") as stream:
            done = {row["release"]: row for row in csv.DictReader(stream)}
    if saved:
        with saved.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                done.setdefault(row["release"], row)
    output.parent.mkdir(parents=True, exist_ok=True)
    for index, package in enumerate(PACKAGES, 1):
        if package not in done:
            command = [sys.executable, str(Path(__file__)), "--measure", package]
            started = time.monotonic()
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=120)
            except subprocess.TimeoutExpired:
                row = dict(seconds=">120", status="capped", unit="representative selected by loader",
                           rows="", policy="large")
            else:
                if result.returncode:
                    row = dict(seconds="", status="blocked", unit="", rows="", policy="large")
                    row["timing_source"] = result.stderr.strip().splitlines()[-1]
                else:
                    values = json.loads(result.stdout.strip().splitlines()[-1])
                    row = dict(values, status="measured",
                               policy="small" if values["seconds"] < 10 else "large")
                    row["seconds"] = f'{values["seconds"]:.6f}'
            row.setdefault("timing_source", "original loader, copy_policy.py, 2026-12-08")
            row["release"] = package
            done[package] = row
            if time.monotonic() - started > 125:
                raise RuntimeError(f"{package}: subprocess did not respect the two-minute cap")
        with output.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(done[p] for p in PACKAGES if p in done)
        if index % 5 == 0 or index == len(PACKAGES):
            print(f"done {index} of {len(PACKAGES)}", flush=True)


def inventory(policy, output):
    from fielddata import processed

    with policy.open(encoding="utf-8", newline="") as stream:
        large = [row["release"] for row in csv.DictReader(stream) if row["policy"] == "large"]
    rows = []
    for package in large:
        manifests = [json.loads(p.read_text(encoding="utf-8"))
                     for p in (processed.cache_root() / package).glob("unit=*/manifest.json")]
        full = [m for m in manifests if m.get("verified") is True
                and isinstance(m.get("column_stats"), dict) and m["column_stats"]]
        rows.append(dict(release=package, copies=len(manifests), full_marker=len(full),
                         without_marker=len(manifests) - len(full)))
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["release", "copies", "full_marker", "without_marker"])
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--measure")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--saved", type=Path)
    parser.add_argument("--inventory", type=Path, help="Manifest-only inventory output, with --output policy CSV")
    args = parser.parse_args()
    if args.measure:
        measure(args.measure)
    elif args.output and args.inventory:
        inventory(args.output, args.inventory)
    elif args.output:
        run(args.output, args.saved)
    else:
        parser.error("--measure or --output is required")
