"""Every registered release has a data card (scripts/facts/data_cards.py; docs/ADDING_DATASETS.md step 7).

Reads the committed outputs only (data/data_cards.csv, fielddata/package_facts.csv, docs/DATA_CARDS.md); no data access."""
import csv
import pytest
from pathlib import Path

from fielddata.registry import PACKAGES, V14_REBUILD_PENDING
from scripts.facts.data_cards import VALIDATION_ITEMS, sign_convention, validation_lines

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ["data_card_voltage_level", "data_card_cell_voltage_channels", "data_card_pack_current", "data_card_soc",
          "data_card_pack_voltage", "data_card_temperature", "data_card_timestamps", "data_card_sampling_interval_s",
          "data_card_record_length"]
PAPER = ["li2026_evfault", "cao", "evbattery", "zhang2023", "bilfinger2025", "xie", "giu_ebike", "schaeffer"]


def _cards():
    with (ROOT / "data" / "data_cards.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_every_release_has_a_data_card():
    cards = _cards()
    published = set(PACKAGES) - set(V14_REBUILD_PENDING)
    assert {row["package"] for row in cards} >= published, sorted(published - {row["package"] for row in cards})
    text = (ROOT / "docs" / "DATA_CARDS.md").read_text(encoding="utf-8")
    for package in published:
        assert f"## {package}" in text, package
    sections = text.split("\n## ")[1:]
    assert len(sections) == len(cards)
    assert all("\nCurrent sign convention: " in section for section in sections)
    if "current_sign_convention" in cards[0]:
        assert all(row["current_sign_convention"] for row in cards)


def test_native_sign_is_distinguished_from_standard_view_and_unmapped_current():
    assert "Native discharge positive" in sign_convention("cao", "QAS")
    assert "reverses" in sign_convention("cao", "QAS")
    assert "not stated or established" in sign_convention("birds_cubesat", "")
    assert "not logged" in sign_convention("li2026_evfault", "")
    assert "indeterminate" in sign_convention("xie", "", "271")


def test_paper_releases_come_first_and_are_measured():
    cards = _cards()
    order = list(dict.fromkeys(row["package"] for row in cards))
    assert order[:len(PAPER)] == PAPER
    for package in PAPER:   # a blocked sub-release (Cao GIS, Bilfinger laboratory references) may stay unmeasured
        assert any(row["voltage_level"] != "not measured" for row in cards if row["package"] == package), package


def test_package_facts_hold_the_data_card_rows():
    with (ROOT / "fielddata" / "package_facts.csv").open(encoding="utf-8", newline="") as handle:
        rows = [row for row in csv.DictReader(handle) if row["field"].startswith("data_card_")]
    published = set(PACKAGES) - set(V14_REBUILD_PENDING)
    assert {(row["package"], row["field"]) for row in rows} == {(p, f) for p in published for f in FIELDS}
    for row in rows:
        assert row["basis"] in {"measured", "open"}
        if row["basis"] == "measured":
            assert row["source"] == "scripts/facts/data_cards.py" and row["value"]


def test_admissions_awaiting_shared_rebuild_have_reviewed_intake_evidence():
    import json
    import yaml

    for package in V14_REBUILD_PENDING:
        assert package in PACKAGES
        card = yaml.safe_load((ROOT / "fielddata" / "loaders" / "validation" / f"{package}.yaml").read_text())
        assert [item["item"] for item in card["items"]] == VALIDATION_ITEMS
        assert all(item["status"] != "Not yet checked" for item in card["items"])
        facts = json.loads((ROOT / "reports" / "candidates" / package / "facts.json").read_text())
        assert "shared rebuild pending" in facts["status"]
        assert facts["facts"]["units_released"]["value"] > 0


def test_validation_template_is_blank_and_not_rendered_as_a_card():
    import yaml

    template = yaml.safe_load(
        (ROOT / "fielddata" / "loaders" / "validation" / "_TEMPLATE.yaml").read_text(encoding="utf-8")
    )
    assert [item["item"] for item in template["items"]] == VALIDATION_ITEMS
    assert all(item[field] == "" for item in template["items"]
               for field in ("value", "status", "source", "release_value", "paper_value"))
    assert all(item["claims"] == [] for item in template["items"])
    assert validation_lines("_TEMPLATE", "") == []


@pytest.mark.parametrize("flag", ["--cards-only", "--reuse"])
def test_cards_only_renders_saved_rows_without_inventory_or_measurement(monkeypatch, tmp_path, flag):
    from scripts.facts import data_cards as cards

    saved = (ROOT / "data" / "data_cards.csv").read_bytes()
    source = tmp_path / "cards.csv"
    source.write_bytes(saved)
    monkeypatch.setattr(cards, "ROOT", tmp_path)
    monkeypatch.setattr(cards, "CARDS", source)
    monkeypatch.setattr(cards, "DOC", tmp_path / "cards.md")
    monkeypatch.setattr(cards, "CACHE", tmp_path / "absent-unit-cache.csv")
    def unexpected(*a, **kw):
        pytest.fail("cards-only must not inventory or measure released data")
    monkeypatch.setattr(cards.fielddata, "standard_systems", unexpected)
    monkeypatch.setattr(cards.counting, "units", unexpected)
    monkeypatch.setattr(cards, "build_outputs", unexpected)
    cards.main([flag])
    text = cards.DOC.read_text(encoding="utf-8")
    assert "Yang et al. 2026" in text and "Yang et al. 2025/2026" not in text
    assert text.count("\n## ") == len(_cards())
    assert source.read_bytes() == saved


@pytest.mark.parametrize("currents", [
    [0., 2., -3., 0., 100., 1.],
    [0., 2., -3., 0., float("inf"), 1.],
])
def test_streamed_card_values_equal_whole_segments(monkeypatch, tmp_path, currents):
    import pandas as pd
    from scripts.facts import data_cards as cards

    monkeypatch.setattr(cards.processed, "cache_root", lambda: tmp_path)
    frame = pd.DataFrame({"elapsed_time_s": [0., 1., 2., 10., 11., 12.],
                          "pack_current": currents,
                          "soc": [50., 51., None, 50., 55., 56.],
                          "pack_voltage": [12.] * 6, "temperature": [20.] * 6})
    expected = cards.Unit()
    expected.add(frame, "relative")
    actual = cards.measure_frames(lambda: iter([frame.iloc[:2], frame.iloc[2:5], frame.iloc[5:]]), "changan")
    assert actual == expected.row()


def test_streaming_profiles_keep_sessions_separate(monkeypatch, tmp_path):
    import pandas as pd
    from scripts.facts import data_cards as cards

    monkeypatch.setattr(cards.processed, "cache_root", lambda: tmp_path)
    frame = pd.DataFrame({"session": ["a"] * 3 + ["b"] * 3, "elapsed_time_s": [0., 1., 2., 0., 5., 10.],
                          "pack_current": [1., 2., 3., -1., -2., -3.], "soc": [1., 2., 3., 3., 2., 1.]})
    expected = cards.Unit()
    for _, group in frame.groupby("session", sort=False):
        expected.add(group, "relative")
    actual = cards.measure_frames(lambda: iter([frame.iloc[:2], frame.iloc[2:4], frame.iloc[4:]]), "stanford_ev")
    assert actual == expected.row()


def test_verified_only_refresh_preserves_prior_successes_for_unconverted_units(monkeypatch, tmp_path):
    import pandas as pd
    from scripts.facts import data_cards as cards

    cache = tmp_path / "units.csv"
    rows = [{"package": "changan", "sub_release": "", "unit": unit, "status": "measured",
             "reader": "standard", "rows": 10} for unit in ("vin1", "vin2")]
    pd.DataFrame(rows).reindex(columns=cards.UNIT_FIELDS).fillna("").to_csv(cache, index=False)
    monkeypatch.setattr(cards, "CACHE", cache)
    monkeypatch.setattr(cards.processed, "cache_root", lambda: tmp_path)
    monkeypatch.setattr(cards.fielddata, "standard_systems", lambda package: pd.DataFrame(
        {"unit": ["vin1", "vin2"], "standard_status": ["supported"] * 2, "standard_reason": [""] * 2}))

    def ready(package, unit):
        if unit == "vin2":
            raise cards.processed.StaleProcessed("not verified")
        return {}

    monkeypatch.setattr(cards.processed, "ready_manifest", ready)
    frame = pd.DataFrame({"elapsed_time_s": [0., 1.], "pack_voltage": [12., 13.]})
    monkeypatch.setattr(cards.processed, "iter_load", lambda package, unit, **kwargs: iter([frame]))
    def unexpected_fallback(*args):
        raise AssertionError("Verified-only measurement must never select a raw fallback")
    monkeypatch.setattr(cards, "frames_standard", unexpected_fallback)
    built = []
    monkeypatch.setattr(cards, "build_outputs", lambda packages=None: built.append(packages))
    cards.main(["--remeasure", "--verified-only", "changan"])
    result = pd.read_csv(cache, dtype=str, keep_default_na=False).set_index("unit")
    assert result.loc["vin2", "rows"] == "10"
    assert result.loc["vin2", "reader"] == "standard"
    assert result.loc["vin1", "rows"] == "2"
    assert result.loc["vin1", "reader"] == "verified Parquet"
    assert built == [["changan"]]


def test_failed_unit_is_recorded_but_not_reported_as_measured(monkeypatch):
    import io
    import pandas as pd
    from scripts.facts import data_cards as cards

    monkeypatch.setattr(cards.fielddata, "standard_systems", lambda package: pd.DataFrame(
        {"unit": ["vin1"], "standard_status": ["supported"], "standard_reason": [""]}))

    def missing(package, unit):
        raise cards.processed.StaleProcessed("not verified")

    monkeypatch.setattr(cards.processed, "ready_manifest", missing)
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=cards.UNIT_FIELDS)
    writer.writeheader()
    assert cards.measure("changan", set(), writer, output, verified_only=True) == 0
    row = next(csv.DictReader(io.StringIO(output.getvalue())))
    assert row["status"] == "error" and row["note"] == "StaleProcessed: not verified"
