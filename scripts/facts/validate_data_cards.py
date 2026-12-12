"""Validate card YAML without rebuilding held data cards or reading released data.

Reads validation YAML and its template. Writes nothing.
Run: python scripts/facts/validate_data_cards.py --strict [package ...].
Rendering into docs/DATA_CARDS.md is a separate coordinated rebuild.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.facts.validation_inputs import VALIDATION, field_report, read_cards


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("packages", nargs="*")
    args = parser.parse_args(argv)
    try:
        cards = read_cards()
        template = yaml.safe_load((VALIDATION / "_TEMPLATE.yaml").read_text(encoding="utf-8"))
        expected = [item["item"] for item in template["items"]]
        selected = [card for card in cards if not args.packages or card["dataset"] in args.packages]
        missing = set(args.packages) - {card["dataset"] for card in selected}
        if missing:
            raise ValueError(f"No validation card for {sorted(missing)}")
        for card in selected:
            actual = [item["item"] for item in card["items"]]
            if actual != expected:
                raise ValueError(f"{card['yaml']}: items do not match the current template")
            if args.strict and any(item["status"] == "Not yet checked" for item in card["items"]):
                raise ValueError(f"{card['yaml']}: contains Not yet checked")
        if args.strict:
            report = field_report()
            if report["missing"]:
                raise ValueError(f"Missing structured fields: {report['missing']}")
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"STOP: {error}", file=sys.stderr)
        return 1
    print(f"Validated {len(selected)} card(s), {len(expected)} items each. No rendered outputs changed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
