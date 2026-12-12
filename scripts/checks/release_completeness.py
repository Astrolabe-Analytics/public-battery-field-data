"""Audit every admitted release using public repository files only.

Reads loaders, schema notes, validation YAML, copy policy and saved metadata-only
copy evidence. Never opens local configuration, holdings or external paths.
Writes reports/checks/release_completeness.md. Recorded gaps remain visible.
"""
from __future__ import annotations

import argparse
import ast
import csv
from datetime import date
import json
from pathlib import Path
import re
import sys

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from fielddata.registry import PACKAGES
from fielddata import processed
from scripts.facts.data_cards import VALIDATION_ITEMS, VALIDATION_STATUS

REASONS = Path("scripts/checks/release_completeness_reasons.json")
COPY_EVIDENCE = Path("reports/checks/design_rules_state.json")


def public_file(root: Path, relative: str | Path) -> Path:
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or path.name == "local.toml":
        raise ValueError(f"Evidence must be a public repository file: {relative}")
    return path


def functions(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    return {node.name for node in ast.parse(path.read_text(encoding="utf-8-sig")).body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def card_errors(card: dict) -> list[str]:
    errors = []
    items = card.get("items")
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        return ["invalid or missing items"]
    if [item.get("item") for item in items] != VALIDATION_ITEMS:
        errors.append("template items missing, duplicated or out of order")
    if not isinstance(card.get("read"), (str, date)) or not str(card["read"]).strip():
        errors.append("source review not recorded")
    for item in items:
        if item.get("status") == "Not yet checked":
            errors.append(f"{item.get('item')}: Not yet checked")
        elif item.get("status") not in VALIDATION_STATUS:
            errors.append(f"{item.get('item')}: invalid status")
        if any(not isinstance(item.get(key), str) or not item[key].strip()
               for key in ("item", "value", "source", "release_value")):
            errors.append(f"{item.get('item')}: missing required text")
        if not isinstance(item.get("paper_value"), str) or not isinstance(item.get("claims"), list) \
                or not all(isinstance(claim, str) and claim.strip() for claim in item.get("claims", [])):
            errors.append(f"{item.get('item')}: missing structured provenance")
    return errors


def audit(root: Path = ROOT, packages=None) -> list[dict]:
    packages = PACKAGES if packages is None else packages
    reasons_path = public_file(root, REASONS)
    reasons = json.loads(reasons_path.read_text(encoding="utf-8")) if reasons_path.is_file() else {}
    evidence_path = public_file(root, COPY_EVIDENCE)
    evidence = json.loads(evidence_path.read_text(encoding="utf-8")) if evidence_path.is_file() else {}
    inventory = evidence.get("inventory_after", {})
    hashes = evidence.get("hashes_after", {})
    policy_path = public_file(root, "fielddata/copy_policy.csv")
    policies = {}
    if policy_path.is_file():
        with policy_path.open(encoding="utf-8", newline="") as stream:
            for entry in csv.DictReader(stream):
                if entry["release"] in policies:
                    raise ValueError(f"Duplicate copy policy: {entry['release']}")
                policies[entry["release"]] = entry["policy"]
    cards = {}
    for path in sorted(public_file(root, "fielddata/loaders/validation").glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        card = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        if not isinstance(card, dict) or not isinstance(card.get("dataset"), str):
            raise ValueError(f"{path.name}: missing dataset identity")
        cards.setdefault(card["dataset"], []).append((path.name, card))
    rendered_path = public_file(root, "docs/DATA_CARDS.md")
    headings = set(re.findall(r"^## (.+)$", rendered_path.read_text(encoding="utf-8"), flags=re.MULTILINE)) \
        if rendered_path.is_file() else set()
    expected_subsets = {}
    saved_cards_path = public_file(root, "data/data_cards.csv")
    if saved_cards_path.is_file():
        with saved_cards_path.open(encoding="utf-8", newline="") as stream:
            for entry in csv.DictReader(stream):
                expected_subsets.setdefault(entry["package"], set()).add(entry["sub_release"])
    mappings = set()  # releases whose own loader declares a STANDARD_MAPPING table (docs/DESIGN_RULES.md rule 1)
    for package in packages:
        source = public_file(root, f"fielddata/loaders/{package.replace('-', '_')}.py")
        if source.is_file() and any(
                isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "STANDARD_MAPPING"
                                                     for target in node.targets)
                for node in ast.parse(source.read_text(encoding="utf-8-sig")).body):
            mappings.add(package)
    rows = []
    for package in packages:
        row = {"release": package, "gaps": [], "unrecorded": []}
        used_reasons = set()

        def gap(item: str, detail: str) -> str:
            record = reasons.get(package, {}).get(item)
            message = detail
            if record:
                if set(record) != {"reason", "evidence"} or not isinstance(record["reason"], str) \
                        or not record["reason"].strip() or not public_file(root, record["evidence"]).is_file():
                    raise ValueError(f"{package}: {item}: invalid recorded reason or evidence")
                message += f". Recorded reason: {record['reason']} ({record['evidence']})"
                used_reasons.add(item)
            else:
                row["unrecorded"].append(item)
            row["gaps"].append(f"{item}: {message}")
            return f"GAP: {detail}"

        loader = public_file(root, f"fielddata/loaders/{package.replace('-', '_')}.py")
        schema = loader.with_name(loader.stem + "_SCHEMA.md")
        names = functions(loader)
        row["loader"] = "present" if {"load", "systems"} <= names else gap("loader", "loader API missing")
        row["schema"] = "present" if schema.is_file() and schema.stat().st_size else gap("schema", "schema note missing")
        schema_text = schema.read_text(encoding="utf-8") if schema.is_file() else ""
        if "standard" in reasons.get(package, {}):
            row["standard"] = gap("standard", "mapping has recorded limitations")
        elif package in mappings and "## Standard view" in schema_text:
            row["standard"] = "mapped, schema-documented"
        elif "standard" in names and "No physical mapping is enabled" not in schema_text \
                and "standard(" in schema_text:
            row["standard"] = "own standard view, schema-documented"
        else:
            row["standard"] = gap("standard", "no documented physical mapping")
        package_cards = cards.get(package, [])
        problems = []
        seen = set()
        for filename, card in package_cards:
            identity = card.get("subset") or ""
            if identity in seen:
                problems.append(f"{filename}: duplicate subset")
            seen.add(identity)
            problems.extend(f"{filename}: {error}" for error in card_errors(card))
            title = package + (f" ({identity})" if identity else "")
            if title not in headings:
                problems.append(f"{filename}: rendered card missing")
        if expected_subsets.get(package, set()) - seen:
            problems.append("validation missing for a saved sub-release card")
        if not package_cards:
            problems.append("no validated card")
        row["card"] = gap("card", "; ".join(problems)) if problems else f"{len(package_cards)} validated"
        policy = policies.get(package)
        row["policy"] = policy if policy in {"small", "large"} else gap("policy", "small/large policy missing")
        counts = inventory.get(package)
        if policy == "small":
            row["copy"] = "not required (small)"
        elif counts is None or evidence.get("metadata_only") is not True:
            row["copy"] = gap("copy", "no saved metadata inventory")
        elif hashes.get(package) != processed.loader_hash(package, root):
            row["copy"] = gap("copy_evidence", "saved copy inventory does not match current loader code")
        elif not counts.get("ready"):
            row["copy"] = gap("copy", f"0 ready, {counts.get('verified', 0)} marked, {counts.get('copies', 0)} copies")
        elif counts.get("ready") != counts.get("copies"):
            row["copy"] = gap("copy", f"{counts['ready']}/{counts['copies']} copies ready")
        else:
            row["copy"] = f"{counts['ready']} ready (saved manifest check)"
        stale = set(reasons.get(package, {})) - used_reasons
        if stale:
            raise ValueError(f"{package}: stale recorded reasons: {sorted(stale)}")
        rows.append(row)
    return rows


def render(rows: list[dict]) -> str:
    lines = ["# Release completeness", "",
             "Reproduce: `python scripts/checks/release_completeness.py`.", "",
             "Public repository files only. Mapping presence and schema documentation are checked here.",
             "Loader/standard regression tests establish behavior separately. Originals are not opened.",
             "Copy readiness is the saved manifest-only snapshot, not a live check or fresh certification.",
             "Marked copies are not necessarily ready. All recorded gaps remain listed below.", "",
             "| Release | Loader | Schema note | Standard view | Validated cards | Policy | Verified copy |",
             "|---|---|---|---|---|---|---|"]
    for row in rows:
        values = [str(row[key]).replace("|", "\\|").replace("\n", " ")
                  for key in ("release", "loader", "schema", "standard", "card", "policy", "copy")]
        lines.append("| " + " | ".join(values) + " |")
    lines.extend(["", "## Gaps", ""])
    for row in rows:
        for detail in row["gaps"]:
            lines.append(f"- {row['release']}: {detail}.")
    unrecorded = sum(len(row["unrecorded"]) for row in rows)
    lines.extend(["", f"Admitted releases: {len(rows)}. Recorded gaps: "
                  f"{sum(len(row['gaps']) for row in rows) - unrecorded}. "
                  f"Unrecorded gaps: {unrecorded}.", ""])
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    rows = audit(args.root)
    output = args.output or args.root / "reports" / "checks" / "release_completeness.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(rows), encoding="utf-8", newline="\n")
    missing = sum(len(row["unrecorded"]) for row in rows)
    print(f"Release completeness: {len(rows)} releases, {sum(len(row['gaps']) for row in rows)} gaps, "
          f"{missing} without recorded reasons.")
    return int(bool(missing))


if __name__ == "__main__":
    raise SystemExit(main())
