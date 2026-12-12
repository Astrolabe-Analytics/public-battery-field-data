"""Show the released (unconverted) units of Cao DTI and QAS by loading one vehicle per brand with the raw loader.

Reads: one vehicle from each of DTI.zip and QAS_1.zip (cached units are already converted, so the archive is read once per vehicle).
Writes: reports/checks/validation/cao_raw_units.csv
Run: python scripts/checks/validation/cao_raw_units.py
"""
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from fielddata.loaders import cao  # noqa: E402

rows = []
for brand, vehicle in (("DTI", "1"), ("QAS", "347")):
    f = cao.load(brand, vehicle, names="generic")
    v = f.iloc[:, 2:-3]
    n = (v.shape[1] - 2) // 2
    cells = f.iloc[:, 2:2 + n] if brand == "DTI" else f.iloc[:, 2:112]
    rows.append({"brand": brand, "vehicle": vehicle, "columns": f.shape[1], "rows": len(f),
                 "cell_block_median_as_released": float(cells.stack().median()), "cell_block_min_as_released": float(cells.stack().min()),
                 "cell_block_max_as_released": float(cells.stack().max()), "temperature_median_as_released": float(f.iloc[:, -3].median()),
                 "soc_max_as_released": float(f.iloc[:, -2].max()), "current_abs_p99_as_released": float(f.iloc[:, -1].abs().quantile(.99))})
out = ROOT / "reports" / "checks" / "validation" / "cao_raw_units.csv"
pd.DataFrame(rows).to_csv(out, index=False, lineterminator="\n")
print(pd.DataFrame(rows).T.to_string())
