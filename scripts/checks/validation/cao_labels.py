"""Count the released Cao vehicle labels by brand through the package loader (reads only the Labels.xls sheets and archive indexes).

Writes: reports/checks/validation/cao_labels.csv
Run: python scripts/checks/validation/cao_labels.py
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from fielddata.loaders import cao  # noqa: E402

s = cao.systems()
t = s.assign(label=s.label.map(lambda x: "no label" if x != x else int(x))).groupby(["brand", "label"]).size().rename("vehicles").reset_index()
out = ROOT / "reports" / "checks" / "validation" / "cao_labels.csv"
t.to_csv(out, index=False, lineterminator="\n")
print(t.to_string(index=False))
