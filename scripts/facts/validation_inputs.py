"""Read validation metadata only. Normalize em dash punctuation to ASCII hyphens.

Each item has item, value, status and source, plus release_value (what the release holds), paper_value
(what the paper states, "" when it states nothing, or "unsplit" when the value prose was not separated)
and claims (a list of stable IDs or "unresolved: <text>" entries). field_report backs the strict check.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
VALIDATION = ROOT / "fielddata" / "loaders" / "validation"
STATUSES = {"Stated", "Measured", "Agree", "Conflict", "Inferred", "Not logged", "Unknown",
            "Computed", "Not yet checked"}
GROUPS = {
    "counts": {"Unit identity and overlaps with other releases", "Pack configuration (series x parallel)",
               "Window and snippet structure", "Vehicle type"},
    "labels": {"Label definitions and provenance", "Labels"},
    "units/encoding": {"Current sign", "Current units", "Voltage units", "Sampling interval",
                       "Timestamps and time zone", "Channel order and indexing",
                       "Temperature channels and units", "SOC source", "Pack-voltage meaning", "Chemistry",
                       "Nominal pack voltage", "Capacity"},
    "cleaning": {"Missing-value placeholders", "Publisher alterations"},
}


def published_cards(directory: Path = VALIDATION) -> list[dict]:
    """Cards of published releases. Admitted releases waiting for the shared v1.4 rebuild (fielddata.registry
    V14_REBUILD_PENDING) join the saved outputs in that rebuild, so they are left out here, as their tests do."""
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from fielddata.registry import V14_REBUILD_PENDING
    return [card for card in read_cards(directory) if card["dataset"] not in V14_REBUILD_PENDING]


def read_cards(directory: Path = VALIDATION) -> list[dict]:
    cards = []
    identities = set()
    for path in sorted(directory.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        card = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        if not isinstance(card, dict) or not isinstance(card.get("dataset"), str) or not card["dataset"]:
            raise ValueError(f"{path.name}: dataset must be a nonempty string")
        subset = card.get("subset") or ""
        if not isinstance(subset, str) or not isinstance(card.get("items"), list) or not card["items"]:
            raise ValueError(f"{path.name}: invalid subset or items")
        identity = (card["dataset"], subset)
        if identity in identities:
            raise ValueError(f"{path.name}: duplicate dataset/subset")
        identities.add(identity)
        names = set()
        for row in card["items"]:
            if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip()
                                               for k in ("item", "value", "status", "source", "release_value")):
                raise ValueError(f"{path.name}: every item needs nonempty text fields")
            if not isinstance(row.get("paper_value"), str) or not isinstance(row.get("claims"), list) \
                    or not all(isinstance(c, str) and c.strip() for c in row["claims"]):
                raise ValueError(f"{path.name}: {row.get('item')} needs paper_value text and a claims list")
            if row["status"] not in STATUSES or row["item"] not in set().union(*GROUPS.values()):
                raise ValueError(f"{path.name}: invalid item or status: {row}")
            if row["item"] in names:
                raise ValueError(f"{path.name}: duplicate item {row['item']}")
            names.add(row["item"])
            for key in ("value", "source", "release_value", "paper_value"):
                row[key] = row[key].replace("\u2014", "-")
            row["claims"] = [c.replace("\u2014", "-") for c in row["claims"]]
        cards.append({**card, "subset": subset, "yaml": path.name})
    if not cards:
        raise ValueError(f"No validation YAMLs found in {directory}")
    return sorted(cards, key=lambda c: (c["dataset"], c["subset"]))


def claims_text(claims: list[str]) -> str:
    return "; ".join(claims) if claims else "None"


def field_report(directory: Path = VALIDATION) -> dict:
    """Items missing the structured fields, and counts of unsplit and unresolved items, read as plain YAML."""
    missing, unsplit, unresolved, items = [], 0, 0, 0
    for path in sorted(directory.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        card = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
        for row in card.get("items") or []:
            items += 1
            name = f"{path.name}: {row.get('item') if isinstance(row, dict) else row}"
            if not isinstance(row, dict) or not isinstance(row.get("release_value"), str) \
                    or not row["release_value"].strip() or not isinstance(row.get("paper_value"), str) \
                    or not isinstance(row.get("claims"), list):
                missing.append(name)
                continue
            unsplit += row["paper_value"] == "unsplit"
            unresolved += any(isinstance(c, str) and c.startswith("unresolved: ") for c in row["claims"])
    return {"items": items, "missing": missing, "unsplit": unsplit, "unresolved": unresolved}


def card_title(card: dict) -> str:
    return card["dataset"] + (f" ({card['subset']})" if card["subset"] else "")


def validation_link(card: dict) -> str:
    anchor = re.sub(r"[^\w\- ]", "", card_title(card).lower()).replace(" ", "-")
    return f"docs/DATA_CARDS.md#{anchor}"


def cell(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>")


def markdown_rows(path: Path) -> list[dict]:
    lines = [line for line in path.read_text(encoding="utf-8-sig").splitlines() if line.startswith("|")]
    if len(lines) < 2:
        raise ValueError(f"{path}: no Markdown table")
    split = lambda line: [s.strip().replace(r"\|", "|").replace("\u2014", "-")
                          for s in re.split(r"(?<!\\)\|", line)[1:-1]]
    header = split(lines[0])
    rows = []
    for line in lines[2:]:
        values = split(line)
        if len(values) != len(header):
            raise ValueError(f"{path}: malformed table row")
        rows.append(dict(zip(header, values)))
    return rows
