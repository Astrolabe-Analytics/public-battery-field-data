"""QAS-347 warning-to-collapse time under each frame interval the Cao paper and SI mention (1, 10 and 30 s).

Reads: the cached standard-view unit QAS:347 (raw values). Rules match reviews/newdata/final/qas347_timing.py in the analysis
repository: warning is the first frame with cell 10 more than 0.1 V below the row median of all cells, collapse is the first
frame with cell 10 below 2.5 V.
Writes: reports/checks/validation/cao_qas347_interval.csv

Run: python scripts/checks/validation/cao_qas347_interval.py
"""
from __future__ import annotations

import csv
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / "reports" / "checks" / "validation" / "cao_qas347_interval.csv"
UNIT = Path(r"D:/Public Battery Data/_processed/cao/unit=QAS%3A347/month=undated")
CURRENT_LIMIT = 900.0


def main() -> None:
    d = pd.read_parquet(next(UNIT.glob("*.parquet")))
    v = d.filter(regex=r"^cell_v_\d{3}$")
    warn = int(np.flatnonzero((v.median(axis=1) - v["cell_v_010"]).to_numpy() > 0.1)[0])
    coll = int(np.flatnonzero(v["cell_v_010"].to_numpy() < 2.5)[0])
    last = len(d) - 1
    window = d.iloc[warn:coll + 1]
    rows = [("frames_in_record", len(d)), ("warning_frame_zero_based", warn), ("collapse_frame_zero_based", coll), ("last_frame_zero_based", last),
            ("frames_warning_to_collapse", coll - warn), ("frames_collapse_to_end", last - coll),
            ("rows_abs_current_ge_900A_in_record", int((d.pack_current.abs() >= CURRENT_LIMIT).sum())),
            ("rows_abs_current_ge_900A_in_warning_window", int((window.pack_current.abs() >= CURRENT_LIMIT).sum())),
            ("rows_identical_to_previous_in_warning_window",
             int(((window[["pack_current", "soc", "temperature", "cell_v_001"]].diff() == 0).all(axis=1)).sum())),
            ("current_A_range_in_warning_window", f"{window.pack_current.min():.1f} to {window.pack_current.max():.1f}")]
    for dt in (1, 10, 30):
        rows += [(f"minutes_warning_to_collapse_at_{dt}s", round((coll - warn) * dt / 60, 2)),
                 (f"minutes_collapse_to_end_at_{dt}s", round((last - coll) * dt / 60, 2)),
                 (f"days_whole_record_at_{dt}s", round(len(d) * dt / 86400, 2))]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="") as h:
        w = csv.writer(h, lineterminator="\n")
        w.writerow(["measure", "value"])
        w.writerows(rows)
    print("\n".join(f"{k}: {x}" for k, x in rows))


if __name__ == "__main__":
    main()
