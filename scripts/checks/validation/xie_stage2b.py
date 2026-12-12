"""Validate the Xie data-card stage-2b file against saved evidence.

Reads the validation YAML, saved current-sign report and source audit. It does not read released data.
Writes reports/checks/validation/xie_stage2b.csv and .md.

Run: python scripts/checks/validation/xie_stage2b.py
"""
from __future__ import annotations

import csv
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
YAML_PATH = ROOT / "fielddata" / "loaders" / "validation" / "xie.yaml"
SIGN_PATH = ROOT / "reports" / "checks" / "xie_current_sign.md"
AUDIT_PATH = ROOT / "reports" / "source_audit_2026-10-04" / "xie.md"
OUT_DIR = ROOT / "reports" / "checks" / "validation"
ITEMS = ["Current sign", "Current units", "Voltage units", "Sampling interval", "Timestamps and time zone",
         "Channel order and indexing", "Temperature channels and units", "SOC source", "Pack-voltage meaning",
         "Missing-value placeholders", "Chemistry", "Pack configuration (series x parallel)",
         "Unit identity and overlaps with other releases", "Window and snippet structure",
         "Label definitions and provenance", "Publisher alterations"]


def main() -> None:
    card = yaml.safe_load(YAML_PATH.read_text(encoding="utf-8"))
    rows = card["items"]
    assert card["dataset"] == "xie"
    assert [row["item"] for row in rows] == ITEMS
    assert all(row["source"].strip() and row["claims"].strip() for row in rows)

    sign = SIGN_PATH.read_text(encoding="utf-8")
    assert "5 of 271" in sign and "266 (98.2%)" in sign
    current = next(row for row in rows if row["item"] == "Current sign")
    assert "only the size of the current" in current["value"]

    audit = AUDIT_PATH.read_text(encoding="utf-8")
    assert "paper Table 1: 26, 31, 34, 18" in audit
    labels = next(row for row in rows if row["item"].startswith("Label definitions"))
    assert "24/28/35/29" in labels["value"]
    assert "earlier or different version" in labels["value"]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = OUT_DIR / "xie_stage2b.csv"
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["item", "status", "value", "source", "claims"])
        writer.writeheader()
        writer.writerows(rows)
        handle.flush()

    status_counts = {status: sum(row["status"] == status for row in rows)
                     for status in sorted({row["status"] for row in rows})}
    note = [
        "# Xie validation stage 2b",
        "",
        "Reproduce: `python scripts/checks/validation/xie_stage2b.py`.",
        "",
        "This check reads the staged validation YAML and saved reports only. It does not rescan released data.",
        "",
        f"All {len(rows)} required items load in order. Status counts: " +
        ", ".join(f"{status} {count}" for status, count in status_counts.items()) + ".",
        "",
        "The saved sign check supports charge positive in only five devices and is indeterminate for 266. Our Xie rules use only absolute current magnitude, have no sign-dependent branch and are therefore unaffected by the sign.",
        "",
        "The released CSV label version differs from the paper table. The released distinct-cell counts are 24/28/35/29 for codes 1/2/3/4, with 14 double-labelled cells, rather than the paper's 26/31/34/18. The release is the measured basis for released-data calculations.",
        "",
    ]
    (OUT_DIR / "xie_stage2b.md").write_text("\n".join(note), encoding="utf-8", newline="\n")
    print("done 1 of 1: xie")
    print(f"wrote {out_csv}")


if __name__ == "__main__":
    main()
