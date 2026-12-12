"""Regression gates use public metadata and explicit, shrinking exceptions."""
from datetime import date
import json
from pathlib import Path

import pytest
import yaml

from scripts.checks import design_rules, release_completeness as completeness
from scripts.checks.design_rules_state import compare


def test_release_literals_and_imports_are_code_but_docstrings_are_not():
    source = '''"""cao is described here."""
# package == "cao"
def view(package):
    """A nested docstring mentions xie."""
    routes = {"cao": lambda: 1}
    if package == "xie":
        from fielddata.loaders import xie
        return routes["cao"]()
'''
    assert design_rules.hits(source, {"cao", "xie"}) == [
        (5, "cao"), (6, "xie"), (7, "xie"), (8, "cao"),
    ]


def test_allowlist_is_exact_and_rejects_new_changed_and_stale_code(tmp_path):
    package = tmp_path / "fielddata"
    package.mkdir()
    path = package / "shared.py"
    path.write_text('if package == "cao":\n    value = 1\n', encoding="utf-8")
    allowed = design_rules.check(tmp_path, {"cao", "xie"})
    assert design_rules.differences(allowed, allowed) == ([], [])
    path.write_text('if package != "cao":  # a changed branch\n    value = 1\n', encoding="utf-8")
    current = design_rules.check(tmp_path, {"cao", "xie"})
    assert design_rules.differences(current, allowed) == (current, allowed)
    path.write_text('if package == "cao":  # only a comment changed\n    value = 1\n', encoding="utf-8")
    assert design_rules.check(tmp_path, {"cao", "xie"}) == allowed
    path.write_text('if package == "xie":\n    value = 1\n', encoding="utf-8")
    assert design_rules.differences(design_rules.check(tmp_path, {"cao", "xie"}), allowed)[0]
    assert design_rules.differences([], allowed) == ([], allowed)


def test_registry_rows_are_owned_but_registry_logic_is_checked():
    source = '''PACKAGES = {"cao": {"files": ["a.zip"]}}
def metadata(package):
    if package == "cao":
        return PACKAGES[package]
'''
    assert design_rules.hits(source, {"cao"}, registry=True) == [(3, "cao")]


@pytest.fixture
def release_tree(tmp_path, monkeypatch):
    loaders = tmp_path / "fielddata" / "loaders"
    validation = loaders / "validation"
    validation.mkdir(parents=True)
    (loaders / "example.py").write_text(
        'def load():\n    pass\n\ndef systems():\n    pass\n\nSTANDARD_MAPPING = {"V": ("pack_voltage", 1)}\n',
        encoding="utf-8")
    (loaders / "example_SCHEMA.md").write_text("## Standard view\nDocumented mapping.\n", encoding="utf-8")
    (tmp_path / "fielddata" / "copy_policy.csv").write_text("release,policy\nexample,small\n", encoding="utf-8")
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "DATA_CARDS.md").write_text("# Data cards\n\n## example\n", encoding="utf-8")
    card = {
        "dataset": "example", "read": date(2026, 12, 8),
        "items": [{"item": item, "value": "Not stated.", "status": "Unknown", "source": "public record",
                   "release_value": "Not stated.", "paper_value": "", "claims": []}
                  for item in completeness.VALIDATION_ITEMS],
    }
    (validation / "example.yaml").write_text(yaml.safe_dump(card, sort_keys=False), encoding="utf-8")
    monkeypatch.setattr(completeness.processed, "loader_hash", lambda *args: "current")
    return tmp_path, card


def test_completeness_catches_missing_items_and_unreviewed_cards(release_tree):
    root, card = release_tree
    assert completeness.audit(root, ["example"])[0]["gaps"] == []
    card["items"][0]["status"] = "Not yet checked"
    (root / "fielddata" / "loaders" / "validation" / "example.yaml").write_text(
        yaml.safe_dump(card, sort_keys=False), encoding="utf-8")
    (root / "fielddata" / "loaders" / "example_SCHEMA.md").unlink()
    row = completeness.audit(root, ["example"])[0]
    assert set(row["unrecorded"]) == {"schema", "standard", "card"}
    assert "Not yet checked" in row["card"]


def test_large_copy_needs_ready_current_public_evidence_and_reason(release_tree):
    root, _ = release_tree
    (root / "fielddata" / "copy_policy.csv").write_text("release,policy\nexample,large\n", encoding="utf-8")
    assert completeness.audit(root, ["example"])[0]["unrecorded"] == ["copy"]
    evidence_path = root / completeness.COPY_EVIDENCE
    evidence_path.parent.mkdir(parents=True)
    evidence = {"metadata_only": True, "hashes_after": {"example": "current"},
                "inventory_after": {"example": {"copies": 1, "verified": 1, "ready": 1}}}
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    assert completeness.audit(root, ["example"])[0]["gaps"] == []
    evidence["hashes_after"]["example"] = "old"
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    assert completeness.audit(root, ["example"])[0]["unrecorded"] == ["copy_evidence"]
    evidence["hashes_after"]["example"] = "current"
    evidence["inventory_after"]["example"]["ready"] = 0
    evidence_path.write_text(json.dumps(evidence), encoding="utf-8")
    reasons = root / completeness.REASONS
    reasons.parent.mkdir(parents=True)
    reasons.write_text(json.dumps({"example": {"copy": {
        "reason": "Certification is pending.", "evidence": "fielddata/loaders/example_SCHEMA.md",
    }}}), encoding="utf-8")
    row = completeness.audit(root, ["example"])[0]
    assert row["unrecorded"] == []
    assert len(row["gaps"]) == 1
    assert "Recorded reason" in completeness.render([row])


def test_missing_subrelease_and_rendered_card_are_not_hidden(release_tree):
    root, _ = release_tree
    (root / "docs" / "DATA_CARDS.md").write_text("# Data cards\n", encoding="utf-8")
    data = root / "data"
    data.mkdir()
    (data / "data_cards.csv").write_text("package,sub_release\nexample,other\n", encoding="utf-8")
    card = completeness.audit(root, ["example"])[0]["card"]
    assert "rendered card missing" in card
    assert "validation missing for a saved sub-release" in card


def test_public_evidence_cannot_escape_repository(tmp_path):
    with pytest.raises(ValueError, match="public repository"):
        completeness.public_file(tmp_path, Path("..") / "outside.json")
    with pytest.raises(ValueError, match="public repository"):
        completeness.public_file(tmp_path, Path("config") / "local.toml")


def test_state_comparison_detects_ready_loss_or_manifest_mutation():
    before = {"snapshot_date": "2026-12-08", "hashes": {"example": "same"}, "copies": {"example/1": {
        "state": "ready", "manifest_sha256": "unchanged",
    }}, "inventory": {}}
    after = {**before, "copies": {"example/1": {"state": "not ready", "manifest_sha256": "changed"}}}
    result = compare(before, after)
    assert result["fingerprints_changed"] == []
    assert result["copies_changed"] == ["example/1"]
