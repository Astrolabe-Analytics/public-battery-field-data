"""Check the e-bike clock evidence, then optionally build and fully verify its copy.

Reads author documentation and all six recordings through the existing loader.
Writes a small JSON check record, never publisher data.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd
from fielddata import processed
from fielddata.loaders import giu_ebike as eb


def check(output, build=False):
    readme = eb.readme()
    if "UTC+2" not in readme:
        raise ValueError("Author README no longer states UTC+2. Stop and review the clock basis.")
    frames = {name: eb.load(recording=name) for name in eb.RECORDINGS}
    raw = frames[eb.RAW]
    spans = []
    matched = []
    channels = ["pack_V", "current_A", *eb.CELL_COLUMNS]
    raw_keys = raw[channels].copy()
    raw_keys["raw_time"] = raw.utc_time
    raw_keys = raw_keys.drop_duplicates(channels, keep=False)
    for name, frame in frames.items():
        utc = (frame.utc_time if name == eb.RAW else
               frame.time.dt.tz_localize("Etc/GMT-2").dt.tz_convert("UTC"))
        spans.append(dict(recording=name, rows=len(frame), first_utc=str(utc.min()),
                          last_utc=str(utc.max()),
                          source_files=sorted(frame.source_file.unique().tolist()) if "source_file" in frame else []))
        if name != eb.RAW:
            unique = frame.drop_duplicates(channels, keep=False)
            pairs = unique.merge(raw_keys, on=channels, how="inner")
            if not pairs.empty:
                offsets = (pairs.time - pairs.raw_time.dt.tz_localize(None)).dt.total_seconds()
                matched.extend(offsets.tolist())
    overlap = any(
        pd.Timestamp(span["first_utc"]) <= raw.utc_time.max()
        and pd.Timestamp(span["last_utc"]) >= raw.utc_time.min()
        for span in spans if span["recording"] != eb.RAW)
    # A unique row of all 15 released electrical channels can anchor a shared recording.
    if matched and any(offset != 7200 for offset in matched):
        raise ValueError(f"Matched electrical rows contradict UTC+2: offsets {sorted(set(matched))}. Stop.")
    result = dict(basis="raw released values, no cleaning", recordings=spans,
                  cleaned_raw_time_overlap=bool(overlap), unique_electrical_matches=len(matched),
                  matching_offsets_seconds=sorted(set(matched)),
                  offset_conclusion=("Matched rows confirm UTC+2." if matched else
                                     "No overlapping or uniquely matching recording. UTC+2 follows the README, "
                                     "not an independent matched-clock measurement. No contradiction found."))
    if build:
        processed.build("giu_ebike")
        sources = processed.verify_sources("giu_ebike")
        manifest = processed.certify_existing("giu_ebike", "pack", sources=sources,
                                               version=processed.producing_version("giu_ebike"))
        processed.ready_manifest("giu_ebike", "pack")
        result["copy"] = dict(rows=manifest["rows"], parts=len(manifest["parts"]),
                              verified=manifest["verified"], verification_basis=manifest["verification_basis"])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(result["offset_conclusion"])
    if "copy" in result:
        print(json.dumps(result["copy"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "checks" / "giu_ebike_copy.json")
    args = parser.parse_args()
    check(args.output, args.build)
