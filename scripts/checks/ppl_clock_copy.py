"""Record PPL raw-loader values before the clock fix, then check and rebuild.

Reads annual originals through the PPL loader under the caller's raw-read lease.
Writes per-year counts, time bounds and value digests, and full-copy verification
evidence. No publisher rows are copied into the repository.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import pandas as pd
from fielddata import processed
from fielddata.loaders import ppl


def profile(undo_shift_hours=0):
    rows = []
    for year in ppl.systems().years.iloc[0]:
        frame = ppl.load(years=[year], clean=False)
        values = pd.util.hash_pandas_object(frame, index=False).to_numpy().tobytes()
        wall_clock = frame.index.tz_localize(None) - pd.Timedelta(hours=undo_shift_hours)
        stamps = pd.util.hash_pandas_object(wall_clock, index=False).to_numpy().tobytes()
        rows.append(dict(year=year, rows=len(frame), first=str(frame.index.min()), last=str(frame.index.max()),
                         values_sha256=hashlib.sha256(values).hexdigest(),
                         naive_time_sha256=hashlib.sha256(stamps).hexdigest(),
                         columns=list(frame.columns), dtypes=[str(dtype) for dtype in frame.dtypes]))
    return rows


def check(output, before=False):
    if before:
        if output.exists():
            raise FileExistsError("Before-fix evidence already exists. Do not overwrite it.")
        result = dict(basis="raw annual loader values, no cleaning", before=profile())
        manifest = processed._read_manifest("ppl", "E_W_Brown_BESS")
        result["previous_copy"] = dict(rows=manifest["rows"], verified=manifest.get("verified", False))
    else:
        result = json.loads(output.read_text(encoding="utf-8"))
        if "after" in result:
            raise ValueError("Completed check already recorded. Do not repeat the full build.")
        after = profile(undo_shift_hours=5)
        for old, new in zip(result["before"], after, strict=True):
            for key in ("year", "rows", "values_sha256", "columns", "dtypes"):
                if old[key] != new[key]:
                    raise ValueError(f"{new['year']}: non-time field {key} changed")
            for key in ("first", "last"):
                if pd.Timestamp(new[key]) != pd.Timestamp(old[key]) + pd.Timedelta(hours=5):
                    raise ValueError(f"{new['year']}: {key} did not shift by exactly five hours")
            if new["naive_time_sha256"] != old["naive_time_sha256"]:
                raise ValueError(f"{new['year']}: some timestamps did not shift by exactly five hours")
        processed.build("ppl", force=True)
        sources = processed.verify_sources("ppl")
        manifest = processed.certify_existing("ppl", "E_W_Brown_BESS", sources=sources,
                                               version=processed.producing_version("ppl"))
        processed.ready_manifest("ppl", "E_W_Brown_BESS")
        result.update(after=after, after_time_digest_basis="UTC timestamps minus five hours, compared with before",
                      only_timestamp_values_changed=True,
                      copy=dict(rows=manifest["rows"], verified=manifest["verified"],
                                verification_basis=manifest["verification_basis"], parts=len(manifest["parts"])))
        if manifest["rows"] != sum(row["rows"] for row in result["before"]):
            raise ValueError("Rebuilt copy row count differs from the original pre-fix loader")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    key = "before" if before else "after"
    print(f"{key}: {sum(row['rows'] for row in result[key])} raw rows, "
          f"{result[key][0]['first']} to {result[key][-1]['last']}")
    if "copy" in result:
        print(json.dumps(result["copy"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT / "reports" / "checks" / "ppl_clock_copy.json")
    args = parser.parse_args()
    check(args.output, args.before)
