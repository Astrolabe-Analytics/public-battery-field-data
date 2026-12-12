"""Measure the Cornejo release through its loader and save intake evidence.

Reads the publisher archive through fielddata and publisher record metadata.
Writes reports/candidates/cornejo_stabl/. --fetch holds the original release,
record JSON and paper in the configured package directory without replacing files.
Run under the shared raw-read lease: python scripts/facts/cornejo_stabl.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from urllib.request import urlopen

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from fielddata.fetch import fetch, plan_package
from fielddata import counting
from fielddata.loaders import cornejo_stabl as cs
from scripts.facts._common import fact

OUT = ROOT / "reports" / "candidates" / "cornejo_stabl"
ARCHIVE = "martincornejo/BatteryRecursiveGPs.jl-v0.1.0.zip"
SCRIPT = "scripts/facts/cornejo_stabl.py"
PAPER = "Cornejo et al., arXiv:2609.04487v1"
FAULT_CELLS = ("P1M6C1", "P3M5C12")  # Paper pp. 3, 9, 14, not the synthetic faults of Fig. S7.


def acquire() -> None:
    plan = plan_package("cornejo_stabl")
    if not plan.destination.parent.parent.is_dir():
        raise FileNotFoundError("Configured data drive is unavailable.")
    if fetch(plan):
        raise RuntimeError("Publisher download verification failed.")
    path = plan.destination / ARCHIVE
    digest = hashlib.md5(path.read_bytes()).hexdigest()
    if path.stat().st_size != 19516459 or digest != "3c8b7980e24692039e9f61f83e4d780f":
        raise ValueError("Held archive differs from the approved publisher size or MD5.")
    package = plan.destination.parent
    for relative, url in [
        ("record/zenodo_record.json", "https://zenodo.org/api/records/22281621"),
        ("paper/2609.04487.pdf", "https://arxiv.org/pdf/2609.04487"),
    ]:
        target = package / relative
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            with urlopen(url, timeout=120) as response:
                content = response.read()
            if target.suffix == ".pdf" and not content.startswith(b"%PDF"):
                raise ValueError("Paper response is not a PDF.")
            if target.suffix == ".json":
                json.loads(content)
            target.write_bytes(content)
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = []
    for held in sorted(package.rglob("*")):
        if held.is_file() and held.name != "MANIFEST.sha256":
            manifest.append(f"{hashlib.sha256(held.read_bytes()).hexdigest()}  {held.relative_to(package).as_posix()}")
    (package / "MANIFEST.sha256").write_text("\n".join(manifest) + "\n", encoding="utf-8", newline="\n")
    (OUT / "fetch_verify.txt").write_text(
        f"{ARCHIVE}\nbytes: {path.stat().st_size}\nmd5: {digest}\n"
        "Publisher size and MD5 match the approved source.\n",
        encoding="utf-8", newline="\n",
    )
    print("Publisher archive size and MD5 match. Record and paper held.")


def collect() -> tuple[dict, dict]:
    """Profile every table and every channel, using raw values only."""
    OUT.mkdir(parents=True, exist_ok=True)
    profiles, channels = [], []
    field_start, field_end = [], []
    for recording in cs.FIELD_RECORDINGS + cs.AUXILIARY_RECORDINGS:
        frame = cs.load(recording)
        time_column = next((name for name in ("_time", "timestamp_utc") if name in frame), None)
        numeric = frame.drop(columns=[time_column] if time_column else []).select_dtypes("number")
        row = {"recording": recording, "field_counts": recording in cs.FIELD_RECORDINGS,
               "rows": len(frame), "columns": len(frame.columns), "signal_channels": len(numeric.columns),
               "missing_raw": int(numeric.isna().sum().sum())}
        if time_column:
            time = frame[time_column]
            steps = time.diff().dt.total_seconds()
            row.update(first_utc=time.min().isoformat(), last_utc=time.max().isoformat(),
                       span_hours=(time.max() - time.min()).total_seconds() / 3600,
                       median_row_step_s=steps.median(), max_row_step_s=steps.max(),
                       duplicate_times=int(time.duplicated().sum()), missing_times=int(time.isna().sum()))
            if recording in cs.FIELD_RECORDINGS:
                field_start.append(time.min())
                field_end.append(time.max())
        for column in numeric:
            values = numeric[column]
            channel = {"recording": recording, "channel": column, "nonmissing_raw": int(values.notna().sum()),
                       "missing_raw": int(values.isna().sum()), "minimum_raw": values.min(),
                       "maximum_raw": values.max(), "zeros_raw": int(values.eq(0).sum())}
            if time_column:
                steps = frame.loc[values.notna(), time_column].diff().dt.total_seconds()
                channel.update(median_step_s=steps.median(), maximum_step_s=steps.max())
            channels.append(channel)
        profiles.append(row)
    profile = pd.DataFrame(profiles)
    profile.to_csv(OUT / "recordings.csv", index=False, lineterminator="\n")
    pd.DataFrame(channels).to_csv(OUT / "channels.csv", index=False, lineterminator="\n")
    mapping = cs.cells()
    mapping.to_csv(OUT / "cell_map.csv", index=False, lineterminator="\n")
    pd.DataFrame([{"logical_cell": cell, "fault": "busbar contact", "source": f"{PAPER}, p. 14 Discussion"}
                  for cell in FAULT_CELLS]).to_csv(OUT / "faults.csv", index=False, lineterminator="\n")
    start, end = min(field_start), max(field_end)
    hours = (end - start).total_seconds() / 3600
    path = plan_package("cornejo_stabl").destination / ARCHIVE
    facts = {
        "application": fact("distributed storage", "derived", f"{PAPER}, p. 3: second-life BESS research prototype"),
        "chemistry": fact("LMO/graphite", "stated", f"{PAPER}, p. 3: GS Yuasa LEV50N"),
        "units_released": fact(counting.units("cornejo_stabl"), "measured", "fielddata/counting.py through systems()",
                               "One system. Its MMC modules and later reference measurements are not additional units."),
        "cells_liion": fact(int(mapping["physical_cells"].sum()), "derived", f"{SCRIPT} -> cell_map.csv; {PAPER}, p. 3",
                            "Measured logical channels times the stated two physical cells per parallel pair. No replacement cells added."),
        "cells_leadacid": fact(None, "not_in_release", note="LMO/graphite system, no lead-acid cells."),
        "cell_channels_measured": fact(len(mapping), "measured", f"{SCRIPT} -> cell_map.csv"),
        "energy_mwh": fact(None, "not_in_release", note=(
            "Paper p. 3 states 100 Ah per logical cell/module but no nominal module voltage or system energy. "
            "LMO is not covered by the permitted 3.2 V LFP / 3.6 V NMC-class convention. "
            "MMC phases cannot be represented as one fixed series pack. No nominal energy invented.")),
        "energy_basis": fact("none", "derived", "energy_mwh is not available"),
        "span_unit_years": fact(hours / (24 * 365.25), "measured", f"{SCRIPT} -> recordings.csv, raw field timestamp envelope",
                                "Only cycling telemetry. No multiplication by modules or channels and no reference dates."),
        "obs_hours": fact(None, "not_in_release", note="Calendar span is available and counted as unit-years, not counted again as observation-hours."),
        "size_gb": fact(path.stat().st_size / 1e9, "measured", SCRIPT),
        "files": fact(1, "measured", f"{SCRIPT}: one publisher ZIP, nested tables are not separate downloads"),
        "fault_onset_timestamp": fact("no", "stated", f"{PAPER}, pp. 3, 14: fault identities, not onset timestamps"),
        "sentinels_documented": fact("no", "stated", "Publisher README and yuasa/src/model.jl",
                                    "Missing numeric samples remain NaN. No publisher sentinel codes documented. clean=True masks nothing."),
        "energy_coverage": fact(None, "not_in_release", note="No nominal energy established."),
    }
    extra = {
        "system_hours_raw": fact(hours, "measured", f"{SCRIPT} -> recordings.csv",
                                 "Raw field timestamp envelope, including gaps. Not gap-free observed time."),
        "faults_counted": fact(len(FAULT_CELLS), "stated", f"{PAPER}, pp. 3, 14",
                               "Two faulty logical cells with busbar-contact faults, counted once each under F1, not four physical-cell faults."),
        "fault_batteries_stated": fact(1, "stated", f"{PAPER}, pp. 3, 14: both faults in this one system"),
    }
    output = {"package": "cornejo_stabl", "status": "admitted v1.4, shared rebuild pending",
              "facts": facts, "extra": extra}
    (OUT / "facts.json").write_text(json.dumps(output, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    lines = [f"Raw field envelope: {start.isoformat()} to {end.isoformat()}, {hours:.9f} system-hours.",
             f"Units: {facts['units_released']['value']}. Modules: {mapping['module_id'].nunique()}. "
             f"Logical channels: {len(mapping)}. Physical cells: {facts['cells_liion']['value']}.",
             f"Paper-reported faults: {len(FAULT_CELLS)} in one system (p. 14). Nominal energy: Not stated."]
    (OUT / "facts.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))
    return facts, extra


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    if args.fetch:
        acquire()
    else:
        collect()
