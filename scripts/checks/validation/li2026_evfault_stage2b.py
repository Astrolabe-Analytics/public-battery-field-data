"""Validate the Li EV-snapshot data-card stage-2b file against saved evidence.

Reads the validation YAML, package facts and the saved Li linking report. It does not read released data.
Writes reports/checks/validation/li2026_evfault_stage2b.csv and .md.

Run: python scripts/checks/validation/li2026_evfault_stage2b.py
"""
from __future__ import annotations

import csv
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
YAML_PATH = ROOT / "fielddata" / "loaders" / "validation" / "li2026_evfault.yaml"
FACTS_PATH = ROOT / "fielddata" / "package_facts.csv"
LINKING_PATH = ROOT / "reports" / "candidates" / "li2026_evfault" / "LINKING.md"
OUT_DIR = ROOT / "reports" / "checks" / "validation"
ITEMS = ["Current sign", "Current units", "Voltage units", "Sampling interval", "Timestamps and time zone",
         "Channel order and indexing", "Temperature channels and units", "SOC source", "Pack-voltage meaning",
         "Missing-value placeholders", "Chemistry", "Pack configuration (series x parallel)",
         "Unit identity and overlaps with other releases", "Window and snippet structure",
         "Label definitions and provenance", "Publisher alterations"]


def main() -> None:
    card = yaml.safe_load(YAML_PATH.read_text(encoding="utf-8"))
    rows = card["items"]
    assert card["dataset"] == "li2026_evfault"
    assert [row["item"] for row in rows] == ITEMS
    assert all(row["source"].strip() and row["claims"].strip() for row in rows)

    with FACTS_PATH.open(encoding="utf-8", newline="") as handle:
        facts = {(row["package"], row["field"]): row for row in csv.DictReader(handle)
                 if row["package"] == "li2026_evfault"}
    assert facts["li2026_evfault", "units_released"]["value"] == "99"
    assert facts["li2026_evfault", "cell_channels_measured"]["value"] == "14"

    linking = LINKING_PATH.read_text(encoding="utf-8")
    assert "cannot be linked to vehicles reliably" in linking
    identity = next(row for row in rows if row["item"].startswith("Unit identity"))
    assert "produced 87 groups" in identity["value"]
    assert "certainty is low" in identity["value"]
    assert "must not be presented as released vehicle IDs" in identity["value"]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = OUT_DIR / "li2026_evfault_stage2b.csv"
    with out_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["item", "status", "value", "source", "claims"])
        writer.writeheader()
        writer.writerows(rows)
        handle.flush()

    status_counts = {status: sum(row["status"] == status for row in rows)
                     for status in sorted({row["status"] for row in rows})}
    note = [
        "# Li EV snapshots validation stage 2b",
        "",
        "Reproduce: `python scripts/checks/validation/li2026_evfault_stage2b.py`.",
        "",
        "This check reads only the staged validation YAML, package facts and the saved Li linking report. It does not rescan released data.",
        "",
        f"All {len(rows)} required items load in order. Status counts: " +
        ", ".join(f"{status} {count}" for status, count in status_counts.items()) + ".",
        "",
        "The 99-vehicle paper count is stated, not recoverable from identifiers in the release. The fault-paper grouping uses healthy-cell rest-offset fingerprints, splits file-order runs at a low correlation threshold and merges highly similar blocks, giving 87 groups: 77 with an author label and 10 without. The public linking check has no same-vehicle ground truth and threshold-dependent chains, so the grouping has low certainty, can merge vehicles and must not be presented as released vehicle IDs.",
        "",
    ]
    (OUT_DIR / "li2026_evfault_stage2b.md").write_text("\n".join(note), encoding="utf-8", newline="\n")
    print("done 1 of 1: li2026_evfault")
    print(f"wrote {out_csv}")


if __name__ == "__main__":
    main()
