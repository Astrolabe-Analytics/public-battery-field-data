"""cloverleaf stage-3c validation check: missing-value placeholders.

What it does, through fielddata.loaders.cloverleaf only (raw data, clean=False):
  For each of the four sheets (three HV packs and the typical-day sheet), counts nulls in every released
  column and out-of-range values for SOC/SOH (outside 0-100) and the four cell-voltage columns and Vpack
  (<= 0 or > 5 V, implausible for an NMC-class pack).
Reads: SNAM/export.xlsx inside the released zip, through the loader.
Writes: reports/checks/validation/cloverleaf_stage3c.csv and prints a summary.
Run from the repo root: PYTHONPATH=. .venv/Scripts/python.exe scripts/checks/validation/cloverleaf_stage3c.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT = ROOT / "reports" / "checks" / "validation"


def main() -> None:
    from fielddata.loaders import cloverleaf

    rows = []
    for unit in list(cloverleaf.systems()["unit"]) + ["typical day"]:
        df = cloverleaf.load(unit)
        n = len(df)
        nulls = {c: int(df[c].isna().sum()) for c in df.columns if c not in ("unit",)}
        soc_bad = int(((df["SOC"] < 0) | (df["SOC"] > 100)).sum())
        soh_bad = int(((df["SOH"] < 0) | (df["SOH"] > 100)).sum())
        vpack_bad = int(((df["Vpack"] <= 0) | (df["Vpack"] > 500)).sum())
        cellv_bad = int((((df[["Vcavg", "Vcmax", "Vcmin"]] <= 0) | (df[["Vcavg", "Vcmax", "Vcmin"]] > 5)).any(axis=1)).sum())
        rows.append({"unit": unit, "rows": n, "soc_out_of_0_100": soc_bad, "soh_out_of_0_100": soh_bad,
                     "vpack_le_0_or_gt_500": vpack_bad, "cellv_le_0_or_gt_5": cellv_bad,
                     **{f"nulls_{c}": v for c, v in nulls.items() if v}})
    table = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    table.to_csv(OUT / "cloverleaf_stage3c.csv", index=False, lineterminator="\n")
    print(table.to_string(index=False))


if __name__ == "__main__":
    main()
