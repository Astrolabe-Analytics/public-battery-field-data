import csv
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "facts"))
import card_summaries
import differences_appendix
from validation_inputs import read_cards
from fielddata.registry import V14_REBUILD_PENDING

FIXTURES = ROOT / "tests" / "fixtures" / "validation_generators"


def test_appendix_preserves_conflicts_and_table4(tmp_path):
    claims = tmp_path / "paper_claims.csv"
    with claims.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["package", "field", "paper_value", "statement", "source", "locator", "qualification"])
        writer.writerow(["alpha", "units_released", "5", "five units", "https://example.org", "p. 1", ""])
    table = tmp_path / "TABLE4.md"
    table.write_text("| Package | Quantity | Paper or record | Release (basis) | Result | Source | Note |\n"
                     "|---|---|---|---|---|---|---|\n"
                     "| alpha | units | 5: five units | 4 (measured) | differs | DOI, p. 1 | Original note. |\n"
                     "| beta | units | 1 | 1 (measured) | match | DOI, p. 2 | |\n", encoding="utf-8")
    cards = read_cards(FIXTURES)
    rows = differences_appendix.build_rows(cards, claims, table)
    assert len(rows) == 4
    assert sum(r["origin"] == "yaml" for r in rows) == 3
    assert rows == differences_appendix.build_rows(list(reversed(cards)), claims, table)
    conflict = next(r for r in rows if r["item"] == "Unit identity and overlaps with other releases")
    assert conflict["paper"] == "Paper states 5.\nfive units"
    assert conflict["release_value"] == "Release holds 4 units."
    assert conflict["claims"] == "Table 1; unresolved: Section 4.1."
    assert next(r for r in rows if r["item"] == "Publisher alterations")["paper"] == ""
    unsplit = next(r for r in rows if r["item"] == "Missing-value placeholders")
    assert unsplit["unsplit"] and unsplit["release_value"] == "No documented codes. Measured placeholders remain."
    output = differences_appendix.render(rows)
    assert "Original note." in output and "YAML rows with unsplit value prose: 1." in output


def test_summaries_priority_links_and_verbatim_values():
    cards = read_cards(FIXTURES)
    summaries = card_summaries.build_summaries(cards)
    assert summaries == card_summaries.build_summaries(list(reversed(cards)))
    assert [i["status"] for i in summaries["alpha"]["caveats"]] == ["Conflict", "Conflict", "Not logged", "Unknown"]
    assert len(summaries["beta"]["caveats"]) == 3
    assert summaries["beta"]["validation_tables"] == ["docs/DATA_CARDS.md#beta-set-a"]
    assert summaries["alpha"]["what_logged"][0]["value"] == "Current, voltage | temperature <native>."
    assert json.loads(json.dumps(summaries)) == summaries
    assert "[Full validation table]" in card_summaries.render(summaries)


def test_templates_skipped_and_invalid_status_rejected(tmp_path):
    for fixture in FIXTURES.glob("*.yaml"):
        (tmp_path / fixture.name).write_bytes(fixture.read_bytes())
    (tmp_path / "_TEMPLATE.yaml").write_text("not valid: [", encoding="utf-8")
    assert len(read_cards(tmp_path)) == 2
    path = tmp_path / "alpha.yaml"
    path.write_text(path.read_text().replace("No SOC channel.", "No SOC\u2014channel."), encoding="utf-8")
    assert next(i for i in read_cards(tmp_path)[0]["items"] if i["item"] == "SOC source")["value"] == "No SOC-channel."
    path.write_text(path.read_text().replace("status: Conflict", "status: Surprise"), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid item or status"):
        read_cards(tmp_path)


def test_strict_yaml_check_rejects_unreviewed_and_incomplete_intake(tmp_path, monkeypatch):
    import yaml
    from scripts.facts import validate_data_cards as validator

    directory = ROOT / "fielddata" / "loaders" / "validation"
    (tmp_path / "_TEMPLATE.yaml").write_bytes((directory / "_TEMPLATE.yaml").read_bytes())
    card = yaml.safe_load((directory / "cornejo_stabl.yaml").read_text())
    target = tmp_path / "cornejo_stabl.yaml"
    card["items"][0]["status"] = "Not yet checked"
    target.write_text(yaml.safe_dump(card), encoding="utf-8")
    monkeypatch.setattr(validator, "VALIDATION", tmp_path)
    monkeypatch.setattr(validator, "read_cards", lambda: read_cards(tmp_path))
    assert validator.main(["--strict", "cornejo_stabl"]) == 1
    assert validator.main(["cornejo_stabl"]) == 0
    card["items"].pop()
    target.write_text(yaml.safe_dump(card), encoding="utf-8")
    assert validator.main(["cornejo_stabl"]) == 1


def test_items_need_structured_fields_and_strict_report_counts_them(tmp_path):
    from validation_inputs import field_report

    for fixture in FIXTURES.glob("*.yaml"):
        (tmp_path / fixture.name).write_bytes(fixture.read_bytes())
    assert field_report(tmp_path) == {"items": 10, "missing": [], "unsplit": 2, "unresolved": 3}
    path = tmp_path / "beta.yaml"
    path.write_text(path.read_text().replace("    claims: []\n", "    claims: None.\n"), encoding="utf-8")
    assert field_report(tmp_path)["missing"] == ["beta.yaml: Temperature channels and units"]
    with pytest.raises(ValueError, match="claims list"):
        read_cards(tmp_path)
    path.write_text(path.read_text().replace("    claims: None.\n", "    claims: []\n")
                    .replace("    release_value: One released voltage series.\n", ""), encoding="utf-8")
    assert field_report(tmp_path)["missing"] == ["beta.yaml: Channel order and indexing"]


def test_migration_splits_only_unambiguous_text_and_never_guesses_claims():
    import migrate_validation_fields as migrate

    assert migrate.split_value("Amperes, stated in the README.") == ("Amperes, stated in the README.", "")
    assert migrate.split_value("Stated at 0.1 Hz.") == ("Stated at 0.1 Hz.", "unsplit")
    assert migrate.split_value("Amperes. The paper plots charging current in A.") == (
        "Amperes.", "The paper plots charging current in A.")
    assert migrate.split_value("The paper states 5 units, and the archives hold 4.")[1] == "unsplit"
    assert migrate.split_value("Release has 4. The paper (Sec. 2) says 5. It agrees with Fig. 1.")[1] == "unsplit"
    labels, ids = {"Table 1", "Table 2", "Figure 7"}, {"a_unit_count"}
    assert migrate.map_claims("None; GIS adds nothing to Table 1.", True, labels, ids) == []
    assert migrate.map_claims("Tables 1 and 2 unit counts (shared fleet); Section 4.3 lead times.", True, labels, ids) == [
        "Table 1", "Table 2", "unresolved: Section 4.3 lead times."]
    assert migrate.map_claims("Table 7 depths do not use current.", True, labels, ids) == [
        "unresolved: Table 7 depths do not use current."]
    assert migrate.map_claims("The paper's Table 2 date.", True, labels, ids) == ["unresolved: The paper's Table 2 date."]
    assert migrate.map_claims("Table 1 unit counts.", False, labels, ids) == ["unresolved: Table 1 unit counts."]
    assert migrate.map_claims("Feeds a_unit_count.", False, labels, ids) == ["a_unit_count"]


def test_migration_keeps_other_lines_byte_identical():
    import migrate_validation_fields as migrate

    before = ("# comment\ndataset: x\nitems:\n  - item: Current sign\n    value: >-\n      Native. The paper says\n"
              "      charge positive.\n    status: Agree\n    source: README.\n    claims: >-\n      Table 1 counts.\n"
              "  - item: Chemistry\n    value: NMC.\n    status: Stated\n    source: README.\n    claims: None.\n")
    import yaml
    after, records = migrate.migrate_text(before, yaml.safe_load(before), True, {"Table 1"}, set())
    migrate.check(before, after)
    dropped = migrate.drop_text(after)
    card = yaml.safe_load(dropped)
    assert card["items"][0]["claims"] == ["Table 1"] and card["items"][1]["claims"] == []
    assert card["items"][0]["paper_value"] == "The paper says charge positive."
    assert dropped.startswith("# comment\n") and "claims_text" not in dropped
    assert [r["paper_value"] for r in records] == ["split", "none"]


def test_dashboard_consumes_generated_summaries_and_escapes_text():
    spec = importlib.util.spec_from_file_location("dashboard_for_validation_test", ROOT / "scripts" / "make_dashboard.py")
    dashboard = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dashboard)
    summaries = card_summaries.build_summaries(read_cards(FIXTURES))
    output = dashboard.summary_html(summaries["alpha"])
    assert "&lt;native&gt;" in output
    assert "<native>" not in output
    assert "Full validation table" in output
    assert "docs/DATA_CARDS.md#alpha" in output
    actual_rows = dashboard.rows()
    assert all(row["validation_summary"]["what_logged"] for row in actual_rows)
    assert "<details>" in output


def test_saved_public_outputs_are_current_and_link_to_existing_cards():
    cards = [card for card in read_cards() if card["dataset"] not in V14_REBUILD_PENDING]
    rows = differences_appendix.build_rows(cards, differences_appendix.DESCRIPTOR / "paper_claims.csv",
                                           differences_appendix.DESCRIPTOR / "TABLE4_release_vs_paper.md")
    assert (ROOT / "docs" / "RELEASE_PAPER_DIFFERENCES.md").read_text(encoding="utf-8") == differences_appendix.render(rows)
    summaries = card_summaries.build_summaries(cards)
    assert json.loads((ROOT / "data" / "card_summaries.json").read_text(encoding="utf-8")) == summaries
    assert (ROOT / "data" / "card_summaries.md").read_text(encoding="utf-8") == card_summaries.render(summaries)
    headings = {line[3:] for line in (ROOT / "docs" / "DATA_CARDS.md").read_text(encoding="utf-8").splitlines()
                if line.startswith("## ")}
    for card in cards:
        title = card["dataset"] + (f" ({card['subset']})" if card["subset"] else "")
        assert title in headings
    assert sum(r["origin"] == "yaml" for r in rows) == sum(i["status"] == "Conflict" for c in cards for i in c["items"])


def test_pack_specs_report_is_current_and_rejects_unreviewed_target():
    import pack_specs

    cards = read_cards()
    assert pack_specs.OUTPUT.read_text(encoding="utf-8") == pack_specs.render(cards)
    target = next(card for card in cards if card["yaml"] == "schaeffer.yaml")
    capacity = next(item for item in target["items"] if item["item"] == "Capacity")
    capacity["status"] = "Not yet checked"
    with pytest.raises(ValueError, match="schaeffer: fault-paper specifications must be source-reviewed"):
        pack_specs.render(cards)


def test_all_pack_specs_cover_every_card_and_reject_unreviewed_nonpaper_card():
    import pack_specs

    cards = [card for card in read_cards() if card["dataset"] not in V14_REBUILD_PENDING]
    output = pack_specs.render(cards, all_cards=True)
    assert pack_specs.ALL_OUTPUT.read_text(encoding="utf-8") == output
    rows = [line for line in output.splitlines() if line.startswith("| ")][1:]
    assert len(rows) == len(cards)
    assert {row.split("|")[1].strip() for row in rows} == {
        card["dataset"] + (f" ({card['subset']})" if card["subset"] else "") for card in cards
    }
    target = next(card for card in cards if card["yaml"] == "aitio.yaml")
    capacity = next(item for item in target["items"] if item["item"] == "Capacity")
    capacity["status"] = "Not yet checked"
    with pytest.raises(ValueError, match="aitio: all-release specifications must be source-reviewed"):
        pack_specs.render(cards, all_cards=True)


def test_computed_and_unreviewed_specs_render_without_becoming_telemetry_caveats(tmp_path):
    source = (FIXTURES / "beta.yaml").read_text(encoding="utf-8")
    import yaml

    card = yaml.safe_load(source)
    card["items"].extend([
        {"item": "Nominal pack voltage", "value": "Computed: 8 x 3.2 V = 25.6 V.",
         "status": "Computed", "source": "Example specifications.",
         "release_value": "Computed: 8 x 3.2 V = 25.6 V.", "paper_value": "", "claims": []},
        {"item": "Capacity", "value": "Not yet checked.", "status": "Not yet checked",
         "source": "No source review for this item.", "release_value": "Not yet checked.",
         "paper_value": "", "claims": []},
    ])
    before = card_summaries.build_summaries([read_cards(FIXTURES)[1]])
    (tmp_path / "beta.yaml").write_text(yaml.safe_dump(card), encoding="utf-8")
    checked = read_cards(tmp_path)
    assert checked[0]["items"][-2]["status"] == "Computed"
    assert card_summaries.build_summaries(checked) == before
