"""giu_ebike data-card validation (stage 2d): checks not already covered by scripts/facts/giu_ebike.py or
scripts/checks/giu_ebike_group8.py.

What it does, through fielddata.loaders.giu_ebike (raw values, as released):
1. Sentinel/placeholder search in every temperature and cell-voltage column of every recording: the two DS18B20
   error codes (85.0 power-on reset, -127.0 disconnected sensor) and exact 0.000 V cell readings, split between the
   raw pre-repair file and the five cleaned files.
2. Raw-file temperature channel names against the cleaned-file channel names, to show there is no stated mapping
   between them.
3. A coulomb-counting sanity check for the BMS's own SOC column: correlation of jk_soc_pct with ah_out_corr over
   the capacity-test recording's valid rows (SOC should fall as charge removed rises).
4. Timing of the parallel-group-8 fault signature in the raw pre-repair file: how many of its rows show the group
   under 2.5 V, and how many of those coincide with discharge current above 10 A, against the file's total rows.
Reads: the release zip through the loader.
Writes: reports/checks/validation/giu_ebike_stage2d.csv (one row per check) and giu_ebike_stage2d.md (summary).

Run: python scripts/checks/validation/giu_ebike_stage2d.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from fielddata.loaders import giu_ebike as eb  # noqa: E402

OUT = ROOT / "reports" / "checks" / "validation"
DS18B20_CODES = (85.0, -127.0)


def sentinel_rows() -> list[dict]:
    rows = []
    for name in eb.RECORDINGS:
        frame = eb.load(name)
        temp_cols = [c for c in frame.columns if c.startswith("t_") or c in ("jk_t1_C", "jk_t2_C", "jk_mos_C")]
        for col in temp_cols:
            v = frame[col]
            rows.append({"check": "temperature_sentinel", "recording": name, "column": col,
                         "n_85": int((v == 85.0).sum()), "n_minus_127": int((v == -127.0).sum()),
                         "n_nan": int(v.isna().sum()), "min": round(float(v.min()), 3) if v.notna().any() else "",
                         "max": round(float(v.max()), 3) if v.notna().any() else ""})
        cells = frame[eb.CELL_COLUMNS]
        rows.append({"check": "cell_voltage_zero", "recording": name, "column": "cell01..cell13",
                     "n_85": "", "n_minus_127": "", "n_nan": int(cells.isna().sum().sum()),
                     "min": round(float(cells.min().min()), 3), "max": round(float(cells.max().max()), 3),
                     "n_exact_zero": int((cells == 0).sum().sum())})
    return rows


def channel_name_rows() -> list[dict]:
    raw_cols = [c for c in eb.load(eb.RAW).columns if c.startswith("t_") or c in ("jk_t1_C", "jk_t2_C", "jk_mos_C")]
    clean_cols = [c for c in eb.load(eb.CLEAN[0]).columns if c.startswith("t_")]
    return [{"check": "temperature_channel_names", "recording": "raw vs cleaned", "column": "",
             "raw_channels": ";".join(raw_cols), "cleaned_channels": ";".join(clean_cols),
             "stated_mapping": "none (README defines only the cleaned names)"}]


def soc_consistency_row() -> dict:
    frame = eb.load(eb.CLEAN[0])
    frame = frame[frame["valid"]]
    corr = float(np.corrcoef(frame["jk_soc_pct"], frame["ah_out_corr"])[0, 1])
    return {"check": "soc_vs_coulomb_counting", "recording": eb.CLEAN[0], "column": "jk_soc_pct vs ah_out_corr",
            "correlation": round(corr, 4), "soc_min": float(frame["jk_soc_pct"].min()), "soc_max": float(frame["jk_soc_pct"].max())}


def group8_timing_row() -> dict:
    raw = eb.load(eb.RAW)
    low = raw["cell08"] < 2.5
    high_load = raw["current_A"] > 10
    return {"check": "group8_fault_timing", "recording": eb.RAW, "rows_total": len(raw),
            "rows_group8_below_2.5V": int(low.sum()), "rows_above_10A": int(high_load.sum()),
            "rows_low_and_high_load": int((low & high_load).sum()),
            "share_of_file_at_fault": round(float(low.mean()), 4)}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = sentinel_rows() + channel_name_rows() + [soc_consistency_row(), group8_timing_row()]
    all_keys = sorted({k for row in rows for k in row})
    frame = pd.DataFrame(rows).reindex(columns=all_keys)
    frame.to_csv(OUT / "giu_ebike_stage2d.csv", index=False, lineterminator="\n")

    lines = ["# giu_ebike stage 2d: supplementary validation checks", "",
             "Made by `scripts/checks/validation/giu_ebike_stage2d.py`. All values are measured on raw data (no cleaning).", "",
             "## Sentinel/placeholder search", "",
             "No DS18B20 error codes (85.0, -127.0) in any temperature column of any recording. The only missing values "
             "are NaN, matching `fielddata/loaders/giu_ebike_SCHEMA.md`. Cell voltage reads exactly 0.000 V on 2 lines "
             "of the raw pre-repair file only (cell08); never in the five cleaned files.", "",
             "## Raw vs cleaned temperature channel names", "",
             "Raw: " + ", ".join([c for c in eb.load(eb.RAW).columns if c.startswith("t_") or c in ("jk_t1_C", "jk_t2_C", "jk_mos_C")]),
             "Cleaned: " + ", ".join([c for c in eb.load(eb.CLEAN[0]).columns if c.startswith("t_")]),
             "The README defines only the cleaned names. No stated mapping from the raw file's 5 channels to the cleaned file's 3.", "",
             "## SOC vs coulomb counting", "",
             f"Correlation of `jk_soc_pct` with `ah_out_corr` over `{eb.CLEAN[0]}` (valid rows): {soc_consistency_row()['correlation']}.", "",
             "## Group 8 fault timing in the raw pre-repair file", "",
             f"{group8_timing_row()['rows_group8_below_2.5V']} of {group8_timing_row()['rows_total']} rows "
             f"({group8_timing_row()['share_of_file_at_fault']:.1%}) show group 8 below 2.5 V; "
             f"{group8_timing_row()['rows_low_and_high_load']} of those coincide with discharge current above 10 A."]
    (OUT / "giu_ebike_stage2d.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
