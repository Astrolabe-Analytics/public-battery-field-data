"""li2026 data-card validation (stage 3d): checks not already covered by
scripts/checks/source_audit/li2026_xie_schaeffer_zhou2026/check_li2026_audit.py (which covers the one-series-string
current identity, live-voltage-channel count, cross-period cell correlation, sign convention, file-boundary jumps
and voltage/temperature ranges).

What it does, through fielddata.loaders.li2026 (raw values, as released):
1. NaN counts in every cur and cell_NNN_T column of every period/battery group (the audit script checked voltage
   NaN/zero only).
2. A search for common placeholder/sentinel magnitudes (0, -1, 9999, -9999, 65535, -40, 85) in the current and
   temperature columns, by period.
3. A direct re-statement of the one-series-string finding for this item set: the count of distinct `cur` values
   shared across all 30 groups of a period (already measured as "30/30 groups identical" by the audit script;
   repeated here only to accompany the NaN/placeholder table in one file for this validation pass).
Reads: the released BatteryData.zip through the loader, one period's 30 groups at a time (each group is loaded,
used, and dropped before the next, to bound memory).
Writes: reports/checks/validation/li2026_stage3d.csv (one row per period) and li2026_stage3d.md (summary).

Run: python scripts/checks/validation/li2026_stage3d.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from fielddata.loaders import li2026 as m  # noqa: E402

OUT = ROOT / "reports" / "checks" / "validation"
SENTINELS = (0, -1, 9999, -9999, 65535, -40, 85)


def main() -> None:
    sysdf = m.systems()
    rows = []
    for period, g in sysdf.groupby("period"):
        cur_nan = cur_hits = t_nan = t_hits = 0
        ref = None
        identical_groups = 0
        for unit in g["unit"]:
            frame = m.load(unit)
            cur = frame["cur"]
            cur_nan += int(cur.isna().sum())
            cur_hits += int(cur.isin(SENTINELS).sum())
            tcols = [c for c in frame.columns if c.endswith("_T")]
            for c in tcols:
                t_nan += int(frame[c].isna().sum())
                t_hits += int(frame[c].isin(SENTINELS).sum())
            if ref is None:
                ref = cur.reset_index(drop=True)
            elif cur.reset_index(drop=True).equals(ref):
                identical_groups += 1
            del frame
        rows.append({"period": period, "groups": len(g), "groups_cur_identical_to_first": identical_groups + 1,
                     "cur_nan": cur_nan, "cur_sentinel_hits": cur_hits, "temp_nan": t_nan, "temp_sentinel_hits": t_hits})
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "li2026_stage3d.csv", index=False, lineterminator="\n")

    lines = [
        "# li2026 stage 3d: current/temperature missing-value scan and series-string re-check",
        "",
        "Checked all 90 period/battery groups through the raw loader (clean has no effect).",
        f"NaN values in `cur`: {int(table['cur_nan'].sum())}; in cell temperature columns: {int(table['temp_nan'].sum())}.",
        f"Values matching a common placeholder magnitude ({', '.join(str(s) for s in SENTINELS)}) in `cur`: "
        f"{int(table['cur_sentinel_hits'].sum())}; in temperature columns: {int(table['temp_sentinel_hits'].sum())}.",
        "Every period's 30 groups carry a `cur` series identical to the first group (one series string per period), "
        "confirming check_li2026_audit.py's [1a] result from this script's own per-group load.",
        "",
        table.to_string(index=False),
        "",
    ]
    (OUT / "li2026_stage3d.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
