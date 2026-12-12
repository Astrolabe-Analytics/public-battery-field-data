"""fei_bus data-card validation (stage 3d): missing-value and placeholder scan not already covered by
scripts/checks/source_audit/changan_cloverleaf_fei_agv/fei_bus_audit_checks.py (which covers SOH/SOH(OCV)
ranges, their rank correlation with mileage, and mileage monotonicity).

What it does, through fielddata.loaders.fei_bus (raw values, as released):
1. NaN counts in every column of every bus file.
2. A search for common placeholder/sentinel magnitudes (0, -1, 9999, -9999, 65535, 99999, 1e6) in SOH, SOH(OCV)
   and mileage, split by bus.
3. Min/max of each column per bus, to show the two SOH columns and mileage take a continuous range rather than
   clustering on round placeholder values.
Reads: the four released summary CSVs through the loader.
Writes: reports/checks/validation/fei_bus_stage3d.csv (one row per bus) and fei_bus_stage3d.md (summary).

Run: python scripts/checks/validation/fei_bus_stage3d.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from fielddata.loaders import fei_bus as fb  # noqa: E402

OUT = ROOT / "reports" / "checks" / "validation"
SENTINELS = (0, -1, 9999, -9999, 65535, 99999, 1_000_000)


def main() -> None:
    rows = []
    for unit in fb.systems()["unit"]:
        frame = fb.load(unit)
        row = {"unit": unit, "rows": len(frame)}
        for col in ("SOH", "SOH(OCV)", "mileage"):
            v = frame[col]
            row[f"{col}_nan"] = int(v.isna().sum())
            row[f"{col}_min"] = round(float(v.min()), 3)
            row[f"{col}_max"] = round(float(v.max()), 3)
            row[f"{col}_sentinel_hits"] = int(v.isin(SENTINELS).sum())
        rows.append(row)
    table = pd.DataFrame(rows)
    table.to_csv(OUT / "fei_bus_stage3d.csv", index=False, lineterminator="\n")

    total_nan = sum(int(table[c].sum()) for c in table.columns if c.endswith("_nan"))
    total_sentinel = sum(int(table[c].sum()) for c in table.columns if c.endswith("_sentinel_hits"))
    lines = [
        "# fei_bus stage 3d: missing-value and placeholder scan",
        "",
        f"Checked {len(table)} bus files, {int(table['rows'].sum())} rows total, through the raw loader (clean has no effect).",
        f"NaN values found across SOH, SOH(OCV) and mileage: {total_nan}.",
        f"Values matching a common placeholder magnitude ({', '.join(str(s) for s in SENTINELS)}) in SOH, SOH(OCV) "
        f"or mileage: {total_sentinel}.",
        "",
        table.to_string(index=False),
        "",
    ]
    (OUT / "fei_bus_stage3d.md").write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
