"""Build headline Markdown and descriptor JSON from long-form package facts."""
from __future__ import annotations

import csv
import importlib.util
import json
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fielddata.registry import PACKAGES

FACTS = ROOT / "fielddata" / "package_facts.csv"
VERIFY = ROOT / "reports" / "verify_log_ssd_2026-09.csv"
OUTPUT = ROOT / "reports" / "TOTALS.md"
JSON_OUTPUT = ROOT / "reports" / "totals.json"
FAULTS = ROOT / "docs" / "descriptor" / "TABLE3_faults.md"
BASES = ("measured", "stated", "derived", "not_in_release", "open")


def read_csv(path: Path) -> list[dict[str, str]]:
    """The 15 facts per release. The data_card_* rows (scripts/facts/data_cards.py) describe what a release logs and are
    read from data/data_cards.csv instead, so they are left out here."""
    with path.open(newline="", encoding="utf-8") as handle:
        return [row for row in csv.DictReader(handle) if not row.get("field", "").startswith("data_card_")]


def validate(rows: list[dict[str, str]]) -> None:
    required = {"package", "field", "value", "basis", "source", "note"}
    if not rows or set(rows[0]) != required:
        raise ValueError("package_facts.csv has the wrong columns")
    if len(rows) != len(PACKAGES) * 15:
        raise ValueError(f"package_facts.csv must contain 15 facts for each of {len(PACKAGES)} packages")
    if {row["package"] for row in rows} != set(PACKAGES):
        raise ValueError("package_facts.csv packages do not match registry")
    if any(row["basis"] not in {"measured", "stated", "derived", "not_in_release", "open"} for row in rows):
        raise ValueError("invalid fact basis")


def indexed(rows: list[dict[str, str]]) -> dict[str, dict[str, dict[str, str]]]:
    result: dict[str, dict[str, dict[str, str]]] = defaultdict(dict)
    for row in rows:
        result[row["package"]][row["field"]] = row
    return result


def numeric(row: dict[str, str]) -> Decimal | None:
    return Decimal(row["value"]) if row["value"] else None


def coverage(rows: list[dict[str, str]]) -> str:
    counts = Counter(row["basis"] for row in rows)
    return ", ".join(f"{basis} {counts[basis]}" for basis in BASES)


def packages(rows: list[dict[str, str]]) -> str:
    return ", ".join(sorted(row["package"] for row in rows if row["value"]))


def energy_split(package: str, facts: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]:
    """A release's energy row by basis. A release with a split basis ("stated and computed", maintainer 2026-10-16:
    pnnl_epri) has its two parts in the energy_split_* facts of reports/facts/<package>.json."""
    basis = facts["energy_basis"]["value"]
    if basis == "stated and computed":
        extra = json.loads((ROOT / "reports" / "facts" / f"{package}.json").read_text(encoding="utf-8"))
        return {part: {**facts["energy_mwh"], "value": str(extra[f"energy_split_{part}_mwh"]["value"])} for part in ("stated", "computed")}
    return {basis: facts["energy_mwh"]} if basis in ("stated", "computed") else {}


def total(rows: list[dict[str, str]]) -> Decimal:
    return sum((numeric(row) for row in rows if numeric(row) is not None), Decimal(0))


def fmt(value: Decimal, places: int = 0) -> str:
    return f"{value:,.{places}f}"


def source_fingerprint() -> str:
    """A content hash of the committed inputs. Unlike a run date or a commit id, it is known before committing and is
    identical for any two runs on the same inputs, on any day or machine (line endings normalized)."""
    import hashlib
    digest = hashlib.sha256()
    for name in ("fielddata/package_facts.csv", "reports/verify_log_ssd_2026-09.csv"):
        digest.update((ROOT / name).read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]


def license_summary() -> str:
    grouped: dict[str, list[str]] = defaultdict(list)
    for package, entry in PACKAGES.items():
        grouped[entry["license"]].append(package)
    return "\n".join(f"{license}: {', '.join(sorted(grouped[license]))}" for license in sorted(grouped))


def loader_packages() -> list[str]:
    return sorted(package for package in PACKAGES if importlib.util.find_spec(f"fielddata.loaders.{package.replace('-', '_')}") is not None)


def verification_counts(rows: list[dict[str, str]]) -> tuple[int, int, int, int, int]:
    physical_rows = [row for row in rows if " :: " not in row["file"] and row["file"] != "<package>" and not row["status"].lower().startswith("missing")]
    member_rows = [row for row in rows if " :: " in row["file"]]
    physical = {(row["package"], row["file"]) for row in physical_rows}
    referenced_files = {(row["package"], row["file"]) for row in physical_rows if row["expected"]}
    referenced_members = {(row["package"], row["file"]) for row in member_rows if row["expected"]}
    matches_files = sum(row["status"].lower() == "match" for row in physical_rows)
    matches_members = sum(row["status"].lower() == "match" for row in member_rows)
    return len(physical), len(referenced_files), len(referenced_members), matches_files, matches_members


# Research groups: v1.1 counted 17 (DESCRIPTOR.md abstract). Groups new in v1.2, one per entry (pnnl_epri counts as two,
# PNNL and EPRI, maintainer 2026-10-13). tum_id3_2022 (TUM) and cell_to_pack (the deng release's group, BatICM) are existing.
RESEARCH_GROUPS_V11 = 17
RESEARCH_GROUPS_NEW_V12 = {
    "PNNL": "pnnl_epri", "EPRI": "pnnl_epri", "Southwest Forestry University": "beijing_ev", "Coventry University": "brazil_star",
    "Kyushu Institute of Technology": "birds_cubesat", "University of Michigan": "ved",
    "Hong Kong Polytechnic University and Autosun": "shenzhen_charging", "Tongji University": "tongji_rest",
    "RISE Research Institutes of Sweden": "rise_conbat", "Stanford University": "stanford_ev",
}
# Groups new in v1.3 (2026-11-24). li2026_evfault's corresponding authors are at RWTH ISEA (rwth-home, m5bat) and Chongqing
# University (taken as the BatICM group of deng and cell_to_pack), so it adds no group; judgement noted in reports/V13_CHANGES.md.
RESEARCH_GROUPS_NEW_V13 = {"German International University (Egypt)": "giu_ebike"}


def charging_group(facts_dir) -> tuple[int, int]:
    """Charging sessions and their fault labels: sessions are a separate group, not systems. Since 2026-10-13 the labels are
    counted as battery faults (Table 3, per session, batteries not identified)."""
    sessions = labels = 0
    for path in sorted(facts_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        sessions += int(data.get("charging_sessions", {}).get("value") or 0)
        labels += int(data.get("charging_fault_labels", {}).get("value") or 0)
    return sessions, labels


def snapshot_group(facts_dir) -> tuple[int, int]:
    """Voltage snapshots without vehicle identifiers and their fault labels (li2026_evfault, v1.3): one fault per labelled
    snapshot, batteries not identified (Table 3; maintainer, 2026-11-20)."""
    snapshots = labels = 0
    for path in sorted(facts_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        snapshots += int(data.get("snapshots", {}).get("value") or 0)
        labels += int(data.get("snapshot_fault_labels", {}).get("value") or 0)
    return snapshots, labels


# Releases whose units belong to more than one service class: units per class.
# zhou2026: two NMC passenger cars and one LFP bus (doi:10.1038/s41560-026-02131-5, Supplementary Table 1, p. 16).
MIXED_CLASSES = {"zhou2026": {"passenger car": 2, "bus": 1}}


def fault_totals(sessions: bool = False):
    """Faults and batteries from the Total row of Table 3's Fault count section, checked against the rows above it.
    A row whose batteries are not identified (shenzhen_charging, per-session labels without vehicle ID) adds faults only;
    with sessions=True those faults are also returned, as a third value."""
    section = FAULTS.read_text(encoding="utf-8").split("## Fault count", 1)[1]
    faults = batteries = unidentified = 0
    for line in section.splitlines():
        cells = [c.strip().strip("*").replace(",", "") for c in line.strip().strip("|").split("|")]
        if len(cells) < 3 or not cells[1].isdigit():
            continue
        if cells[0] == "Total":
            if (faults, batteries) != (int(cells[1]), int(cells[2])):
                raise SystemExit(f"Table 3 Total row {cells[1]}/{cells[2]} does not match its rows {faults}/{batteries}")
            return (faults, batteries, unidentified) if sessions else (faults, batteries)
        if cells[2].isdigit():
            batteries += int(cells[2])
        else:
            unidentified += int(cells[1])
        faults += int(cells[1])
    raise SystemExit("Table 3 has no Total row in its Fault count section")


def build() -> tuple[str, dict]:
    rows = read_csv(FACTS)
    verify = read_csv(VERIFY)
    validate(rows)
    facts = indexed(rows)
    overlap = int(json.loads((ROOT / "reports" / "facts" / "evbattery.json").read_text(encoding="utf-8"))["overlap_identifiers"]["value"])

    units = [facts[p]["units_released"] for p in sorted(facts)]
    bilfinger_overlap = int(json.loads((ROOT / "reports" / "facts" / "bilfinger2026.json").read_text(encoding="utf-8")).get("overlap_identifiers", {}).get("value") or 0)
    bilfinger_facts = json.loads((ROOT / "reports" / "facts" / "bilfinger2026.json").read_text(encoding="utf-8"))
    # Dedup rule (fielddata/counting.py): a release whose row holds cells, channels, energy or time already counted under
    # another release records them in overlap_* facts, and totals subtract them once. bilfinger2026 (the two bilfinger2024
    # vehicles) and tum_id3_2022 (tumftm's ID1 cells) have them as of 2026-10-16.
    bilfinger_dup = {key: Decimal(0) for key in ["cells_liion", "cell_channels_measured", "energy_mwh", "span_unit_years"]}
    dedup_rows = []
    for path in sorted((ROOT / "reports" / "facts").glob("*.json")):
        extra = json.loads(path.read_text(encoding="utf-8"))
        for key in bilfinger_dup:
            value = (extra.get(f"overlap_{key}") or {}).get("value")
            if value:
                bilfinger_dup[key] += Decimal(str(value))
                dedup_rows.append((path.stem, key, value))
    m5bat_overlap = int(json.loads((ROOT / "reports" / "facts" / "m5bat-2023-04.json").read_text(encoding="utf-8")).get("overlap_identifiers", {}).get("value") or 0)
    # evbattery's row is net of the 49 vehicles it shares with zhang2023 (home zhang2023, 2026-10-16), so only the
    # bilfinger and m5bat overlaps are subtracted here
    units_total = total(units) - Decimal(bilfinger_overlap) - Decimal(m5bat_overlap)
    application_rows: dict[str, list[dict[str, str]]] = defaultdict(list)
    for package in sorted(facts):
        if package in MIXED_CLASSES:
            for application, count in MIXED_CLASSES[package].items():
                application_rows[application].append({**facts[package]["units_released"], "value": str(count)})
        else:
            application_rows[facts[package]["application"]["value"]].append(facts[package]["units_released"])

    cells_liion = [facts[p]["cells_liion"] for p in sorted(facts)]
    cells_leadacid = [facts[p]["cells_leadacid"] for p in sorted(facts)]
    channels = [facts[p]["cell_channels_measured"] for p in sorted(facts)]
    spans = [facts[p]["span_unit_years"] for p in sorted(facts)]
    hours = [facts[p]["obs_hours"] for p in sorted(facts)]
    sizes = [facts[p]["size_gb"] for p in sorted(facts)]
    files = [facts[p]["files"] for p in sorted(facts)]
    energy_parts = {p: energy_split(p, facts[p]) for p in sorted(facts)}
    stated_energy = [parts["stated"] for parts in energy_parts.values() if "stated" in parts]
    computed_energy = [parts["computed"] for parts in energy_parts.values() if "computed" in parts]
    all_energy = [facts[p]["energy_mwh"] for p in sorted(facts) if energy_parts[p]]
    files_held, files_with_reference, members_with_reference, checksum_matches_files, checksum_matches_members = verification_counts(verify)
    loaders = loader_packages()
    sentinels_documented = sorted(package for package in facts if facts[package]["sentinels_documented"]["value"] == "yes")
    overlap_data = json.loads((ROOT / "reports" / "facts" / "_cache" / "zhang2023_evbattery_overlap.json").read_text(encoding="utf-8"))
    tolerance_n = sum(len(v.get("tolerance_matched", {})) for v in overlap_data["archive_pairs"].values())
    unmatched = overlap_data["overlap_vehicles_counted"] - overlap
    overlap_sentence = (f"Their vehicle numbers do not correspond, so the overlap was tested by content: {overlap_data['identical_snippets']:,} identical snippets "
                        f"confirm {overlap - tolerance_n} vehicles one-to-one between zhang2023 brand 2 and evbattery dataset 3, tolerance matching with agreeing "
                        f"charging-session numbers confirms the other {tolerance_n}, and no snippets are shared between any other archives. "
                        f"All {overlap} are counted once, by subtracting {overlap} from the package sum.")
    if unmatched > 0:
        overlap_sentence += f" The {unmatched} vehicles in each of those archives that could not be matched are counted as distinct."

    lines = [
        "# Headline totals", "",
        f"Generated by `scripts/rebuild.py` | inputs sha256 {source_fingerprint()} (fielddata/package_facts.csv, reports/verify_log_ssd_2026-09.csv)", "",
        "Stated and computed energy are listed separately and then summed. Counts in the final column describe package inputs, not data rows.", "",
        "## Headline", "",
        "| Measure | Value | Packages covered | Input status |",
        "|---|---:|---|---|",
    ]
    units_by_class = {}
    for application in sorted(application_rows):
        selected = application_rows[application]
        value = total(selected)
        note = ""
        if application == "passenger car":
            value -= Decimal(bilfinger_overlap)
            note = "; overlap adjustment (bilfinger2024/2026) measured 1"
        if application == "EV (type not disclosed)":
            note = "; evbattery's row is net of its 49 zhang2023 vehicles"
        if application == "grid-scale storage":
            value -= Decimal(m5bat_overlap)
            note = "; overlap adjustment (m5bat-2023-04 Pb1 is m5bat-pbacid) derived 1"
        units_by_class[application] = float(value)
        lines.append(f"| Released units: {application} | {fmt(value)} | {packages(selected)} | {coverage(selected)}{note} |")
    cells_total = total(cells_liion) - bilfinger_dup["cells_liion"]
    channels_total = total(channels) - bilfinger_dup["cell_channels_measured"]
    stated_total = total(stated_energy) - bilfinger_dup["energy_mwh"]
    spans_total = total(spans) - bilfinger_dup["span_unit_years"]
    adjusted = {"Li-ion cells": cells_total, "Measured cell channels": channels_total, "Energy (stated basis), MWh": stated_total,
                "Energy, all packages with a value, MWh": stated_total + total(computed_energy), "Released unit-years": spans_total}
    metrics = [
        ("Released units total", units_total, units, 0),
        ("Li-ion cells", total(cells_liion), cells_liion, 0),
        ("Lead-acid cells", total(cells_leadacid), cells_leadacid, 0),
        ("Measured cell channels", total(channels), channels, 0),
        ("Energy (stated basis), MWh", total(stated_energy), stated_energy, 5),
        ("Energy (computed basis), MWh", total(computed_energy), computed_energy, 5),
        ("Energy, all packages with a value, MWh", total(stated_energy) + total(computed_energy), all_energy, 5),
        ("Released unit-years", total(spans), spans, 3),
        ("Observation-hours", total(hours), hours, 1),
        ("Held size, decimal GB", total(sizes), sizes, 3),
        ("Released files", total(files), files, 0),
    ]
    for label, value, selected, places in metrics:
        if label in adjusted:
            value = adjusted[label]
        lines.append(f"| {label} | {fmt(value, places)} | {packages(selected)} | {coverage(selected)} |")
    lines.append(f"| Files held and verified | {files_held:,} | all {len(PACKAGES)} packages | measured {len(PACKAGES)}, stated 0, derived 0, open 0 |")
    lines.append(f"| Physical files with publisher-checksum references | {files_with_reference:,} | verification log | measured 1, stated 0, derived 0, not_in_release 0, open 0 |")
    lines.append(f"| Archive members with publisher-checksum references | {members_with_reference:,} | verification log | measured 1, stated 0, derived 0, not_in_release 0, open 0 |")
    lines.append(f"| Publisher-checksum matches: physical files | {checksum_matches_files:,} | verification log | measured 1, stated 0, derived 0, not_in_release 0, open 0 |")
    lines.append(f"| Publisher-checksum matches: archive members | {checksum_matches_members:,} | verification log | measured 1, stated 0, derived 0, not_in_release 0, open 0 |")
    faults, fault_batteries, unidentified = fault_totals(sessions=True)
    sessions, session_labels = charging_group(ROOT / "reports" / "facts")
    snapshots, snapshot_labels = snapshot_group(ROOT / "reports" / "facts")
    # Every counted fault has its batteries counted (ledger S1 and V1, 2026-11-24): shenzhen_charging's session labels are not
    # counted, and li2026_evfault counts its paper's vehicle-level faults, not its snapshots
    if unidentified:
        raise SystemExit(f"Table 3 counts {unidentified} faults without counted batteries; ledger S1 and V1 allow none")
    lines.append(f"| Faults (Table 3) | {faults:,} | in {fault_batteries:,} batteries; not counted: {session_labels:,} fault-labelled charging sessions (shenzhen_charging, ledger S1) "
                 f"and {snapshot_labels:,} fault-labelled voltage snapshots (li2026_evfault counts its paper's vehicle-level faults, ledger V1) | from docs/descriptor/TABLE3_faults.md |")
    research_groups = RESEARCH_GROUPS_V11 + len(RESEARCH_GROUPS_NEW_V12) + len(RESEARCH_GROUPS_NEW_V13)
    lines.append(f"| Charging sessions (separate group, not systems) | {sessions:,} | shenzhen_charging | measured 1 |")
    lines.append(f"| Fault-labelled charging sessions (not counted as faults, ledger S1) | {session_labels:,} | shenzhen_charging | measured 1 |")
    lines.append(f"| Fault-labelled voltage snapshots (not counted as faults, ledger V1) | {snapshot_labels:,} of {snapshots:,} snapshots | li2026_evfault | measured 1 |")
    lines.append(f"| Research groups | {research_groups} | {RESEARCH_GROUPS_V11} in v1.1 plus {', '.join(RESEARCH_GROUPS_NEW_V12)} (v1.2) and {', '.join(RESEARCH_GROUPS_NEW_V13)} (v1.3) | stated |")
    lines.append(f"| Packages with documented sentinels | {len(sentinels_documented):,} | {', '.join(sentinels_documented)} | stated {len(sentinels_documented)} |")

    data = {
        "title_tail": f"a curated and verifiable collection of {len(PACKAGES)} releases",
        "cells_liion": float(cells_total), "cells_liion_packages": packages(cells_liion),
        "cells_leadacid": float(total(cells_leadacid)), "cells_leadacid_packages": packages(cells_leadacid),
        "cell_channels": float(channels_total), "released_units_total": float(units_total),
        "energy_stated_mwh": float(stated_total), "energy_stated_packages": packages(stated_energy),
        "energy_computed_mwh": float(total(computed_energy)), "energy_computed_packages": packages(computed_energy),
        "energy_total_mwh": float(stated_total + total(computed_energy)),
        "energy_total_package_count": len(all_energy),
        "units_by_class": units_by_class,
        "unit_years": float(spans_total), "unit_years_packages": packages(spans),
        "obs_hours": float(total(hours)), "obs_hours_packages": packages(hours),
        "faults": faults, "fault_batteries": fault_batteries, "faults_in_batteries": faults - unidentified,
        "faults_unidentified_batteries": unidentified,
        "voltage_snapshots": snapshots, "voltage_snapshot_fault_labels": snapshot_labels,
        "charging_fault_labels_note": "shenzhen_charging session labels, not counted as battery faults (ledger S1, 2026-11-24)",
        "charging_sessions": sessions, "charging_fault_labels": session_labels, "research_groups": research_groups,
        "size_gb": float(total(sizes)), "files_held": files_held, "files_released": float(total(files)),
        "files_with_reference": files_with_reference,
        "members_with_reference": members_with_reference,
        "checksum_matches_files": checksum_matches_files,
        "checksum_matches_members": checksum_matches_members,
        "sentinels_documented_count": len(sentinels_documented),
        "sentinels_documented_packages": sentinels_documented,
        "zhang_evbattery_overlap": overlap, "bilfinger_overlap": bilfinger_overlap, "m5bat_overlap": m5bat_overlap, "loader_count": len(loaders),
        "zhang_evbattery_overlap_sentence": overlap_sentence,
        "loader_packages": ", ".join(loaders), "license_summary": license_summary(),
    }
    return "\n".join(lines) + "\n", data


def main() -> None:
    markdown, data = build()
    OUTPUT.write_text(markdown, encoding="utf-8", newline="\n")
    JSON_OUTPUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {OUTPUT.relative_to(ROOT)}")
    print(f"wrote {JSON_OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
