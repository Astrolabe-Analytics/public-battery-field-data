import json

import pandas as pd
import pandas.testing as pdt
import pytest

from fielddata import processed
from scripts.checks import parquet_five_releases as runner
from scripts.checks import recertify_stale_copies as recertify


def test_exact_comparison_handles_chunk_boundaries_and_tagged_values():
    raw = pd.DataFrame({"source": [1, "two", None, 4]})
    encoded = pd.DataFrame({"source": [
        json.dumps({"type": "int", "value": 1}),
        json.dumps({"type": "str", "value": "two"}),
        None,
        json.dumps({"type": "int", "value": 4}),
    ]})
    encoded.attrs["source_value_encodings"] = {
        "source": "JSON tagged int/string values; decode each non-null string to restore value and type"
    }

    rows, stats = runner.compare_streams(
        iter([raw.iloc[:1], raw.iloc[1:]]),
        iter([encoded.iloc[:3], encoded.iloc[3:]]),
    )

    assert rows == 4
    assert stats.rows == 4


def test_exact_comparison_detects_change_with_the_same_envelope():
    raw = pd.DataFrame({"voltage": [1.0, 2.0, 3.0]})
    copy = pd.DataFrame({"voltage": [1.0, 2.5, 3.0]})
    with pytest.raises(runner.CopyMismatch, match="voltage"):
        runner.compare_streams(iter([raw]), iter([copy]))


def test_exact_comparison_saves_first_row_column_and_values():
    raw = pd.DataFrame({"a": [1., 2., 3.], "b": [4., 5., 6.]})
    copy = pd.DataFrame({"a": [1., 2., 9.], "b": [4., 8., 6.]})
    with pytest.raises(runner.CopyMismatch) as caught:
        runner.compare_streams(iter([raw]), iter([copy]))
    assert caught.value.difference == {
        "row": 1, "column": "b", "raw": "np.float64(5.0)", "copy": "np.float64(8.0)",
        "raw_dtype": "float64", "copy_dtype": "float64",
    }


def test_exact_comparison_rejects_missing_rows():
    with pytest.raises(runner.CopyMismatch, match="Row counts differ"):
        runner.compare_streams(iter([pd.DataFrame({"x": [1, 2]})]),
                               iter([pd.DataFrame({"x": [1]})]))


def test_legacy_zhou_comparison_preserves_partition_and_duplicate_time_order(tmp_path, monkeypatch):
    from fielddata import _standard
    from fielddata.loaders import zhou2026

    monkeypatch.setattr(processed, "cache_root", lambda: tmp_path / "processed")
    monkeypatch.setattr(processed, "data_root", lambda: tmp_path)
    monkeypatch.setattr(runner.fielddata, "standard_systems",
                        lambda package: pd.DataFrame({"unit": ["LFP01"], "partitions": [2]}))
    frames = [
        pd.DataFrame({"time": pd.to_datetime([2, 1, 1], unit="D"), "x": [20., 10., 11.]}),
        pd.DataFrame({"time": pd.to_datetime([3, 0], unit="D"), "x": [30., 0.]}),
    ]
    monkeypatch.setattr(zhou2026, "iter_load", lambda unit, part, chunksize:
                        iter([frames[part].iloc[:1], frames[part].iloc[1:]]))
    monkeypatch.setattr(_standard, "from_raw", lambda package, unit, frame: frame)
    writer = processed._Writer("zhou2026", "LFP01", [], {})
    for frame in frames:
        writer.append(frame.sort_values("time", kind="stable"))
    manifest = writer.finish()
    rows, stats = runner.compare_legacy_zhou("LFP01", manifest)
    assert rows == stats.rows == 5
    with pytest.raises(runner.CopyMismatch):
        runner.compare_streams(iter(frames),
                               processed.iter_load("zhou2026", "LFP01", manifest=manifest))


def test_quarantine_moves_interleaved_folder_once_and_preserves_referenced_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(processed, "cache_root", lambda: tmp_path / "_processed")
    monkeypatch.setattr(processed, "data_root", lambda: tmp_path)
    monkeypatch.setattr(recertify, "CSV_PATH", tmp_path / "checkpoint.csv")
    writer = processed._Writer("zhou2026", "LFP01", [], {})
    writer.generation_directory = writer.directory / "month=2020-01"
    writer.append(pd.DataFrame({"x": [1., 2.]}))
    manifest = writer.finish()
    orphan = writer.generation_directory / "part-cd4befd46e8a4b4faf576829755808bb-000000.parquet"
    orphan.write_bytes(b"orphan evidence")
    before = (writer.directory / "manifest.json").read_bytes()
    recertify.quarantine_lfp01()
    quarantined = tmp_path / "_to_delete" / "recert_2026-12-05" / "unit=LFP01"
    assert (quarantined / orphan.relative_to(writer.directory)).read_bytes() == b"orphan evidence"
    assert (writer.directory / "manifest.json").read_bytes() == before
    assert (quarantined / manifest["parts"][0]["file"]).is_file()
    assert next(processed.iter_load("zhou2026", "LFP01", manifest=manifest)).x.tolist() == [1., 2.]
    recertify.quarantine_lfp01()
    assert len(pd.read_csv(recertify.CSV_PATH)) == 1


def test_disk_sort_cache_preserves_duplicate_times_nulls_and_every_value(tmp_path):
    raw = pd.DataFrame({"time": pd.to_datetime(["2020-02-01", None, "2020-01-01", "2020-01-01"]),
                        "x": [2., None, 1., 1.1], "source": ["b", "", "a", "c"]})
    path = tmp_path / "partition.arrow"
    metadata = runner._write_sort_cache(iter([raw.iloc[:1], raw.iloc[1:3], raw.iloc[3:]]), path)
    actual = pd.concat(runner._read_sort_cache(path, metadata), ignore_index=True)
    pdt.assert_frame_equal(actual, raw.sort_values("time", kind="stable").reset_index(drop=True))
    assert len(list(tmp_path.iterdir())) == 1

@pytest.mark.parametrize(("middle", "status"), [(2.0, "reverified"), (2.5, "built")])
def test_exact_worker_reuses_equal_copy_and_rebuilds_changed_values(tmp_path, monkeypatch, middle, status):
    monkeypatch.setattr(processed, "cache_root", lambda: tmp_path / "processed")
    monkeypatch.setattr(processed, "data_root", lambda: tmp_path)
    monkeypatch.setattr(processed, "producing_version",
                        lambda package: {"format_version": 1, "code_sha256": "new"})
    monkeypatch.setattr(runner, "peak_gib", lambda: 0.1)
    new = pd.DataFrame({"measurement": [1.0, middle, 3.0]})
    monkeypatch.setattr(processed, "raw_frames", lambda package, unit, **kwargs: iter([new]))

    writer = processed._Writer("aitio", "1", [], {"format_version": 1, "code_sha256": "old"})
    writer.append(pd.DataFrame({"measurement": [1.0, 2.0, 3.0]}))
    before = writer.finish()
    runner.save(runner.run_root() / "aitio-sources.json", [])

    assert runner.worker("aitio", "1", exact=True) == 0
    record = json.loads(runner.record_path("aitio", "1").read_text(encoding="utf-8"))
    after = processed._read_manifest("aitio", "1")
    assert record["status"] == status
    assert after["verification_basis"] == runner.EXACT_BASIS
    assert (before["parts"][0]["file"] == after["parts"][0]["file"]) == (status == "reverified")
    if status == "built":
        assert "measurement" in record["exact_difference"]
    pdt.assert_frame_equal(pd.concat(processed.iter_load("aitio", "1", manifest=after), ignore_index=True), new)


def test_preflight_mismatch_stops_before_parallel_run(tmp_path, monkeypatch):
    monkeypatch.setattr(recertify, "RELEASES", ["aitio"])
    monkeypatch.setattr(recertify, "CSV_PATH", tmp_path / "checkpoint.csv")
    monkeypatch.setattr(recertify, "REPORT_PATH", tmp_path / "report.md")
    monkeypatch.setattr(recertify.fielddata, "standard_systems",
                        lambda package: pd.DataFrame({"unit": ["1"], "standard_status": ["supported"]}))
    manifest = {"package": "aitio", "unit": "1", "verified": True, "clean": False, "rows": 3,
                "sources": [], "parts": [{"file": "part", "bytes": 1, "rows": 3, "sha256": "a"}],
                "code_version": {}}
    monkeypatch.setattr(processed, "verify_sources", lambda package: [])
    monkeypatch.setattr(processed, "_read_manifest", lambda package, unit: manifest)
    monkeypatch.setattr(processed, "validate", lambda package, unit, **kwargs: manifest)
    monkeypatch.setattr(processed, "loader_hash", lambda package: "loader")

    def mismatch(*args, **kwargs):
        raise runner.CopyMismatch("voltage differs")

    def unexpected_run(*args, **kwargs):
        pytest.fail("The parallel run must not start after a preflight mismatch")

    monkeypatch.setattr(runner, "compare_existing", mismatch)
    monkeypatch.setattr(runner, "run", unexpected_run)
    assert recertify.main() == 1
    assert "voltage differs" in recertify.REPORT_PATH.read_text(encoding="utf-8")
    records = pd.read_csv(recertify.CSV_PATH, keep_default_na=False)
    assert records.loc[0, "status"] == "failed"


@pytest.mark.parametrize("problem", ["error", "unselected change"])
def test_card_rebuild_rejects_incomplete_or_unrelated_changes(tmp_path, monkeypatch, problem):
    cache = tmp_path / "cache.csv"
    cards = tmp_path / "cards.csv"
    facts = tmp_path / "facts.csv"
    monkeypatch.setattr(recertify.data_cards, "CACHE", cache)
    monkeypatch.setattr(recertify.data_cards, "CARDS", cards)
    monkeypatch.setattr(recertify.data_cards, "FACTS", facts)
    pd.DataFrame([
        {"package": "aitio", "unit": "1", "status": "measured", "reader": "old"},
        {"package": "other", "unit": "2", "status": "measured", "reader": "old"},
    ]).to_csv(cache, index=False)
    pd.DataFrame([{"package": "aitio", "units_measured": 1},
                  {"package": "other", "units_measured": 1}]).to_csv(cards, index=False)
    pd.DataFrame([{"package": "aitio", "value": "a"},
                  {"package": "other", "value": "b"}]).to_csv(facts, index=False)

    def build(argv):
        assert argv == ["--remeasure", "--verified-only", "aitio"]
        rows = pd.read_csv(cache, dtype=str)
        rows.loc[0, "reader"] = "verified Parquet"
        if problem == "error":
            rows.loc[0, "status"] = "error"
        else:
            rows.loc[1, "reader"] = "changed"
        rows.to_csv(cache, index=False)

    monkeypatch.setattr(recertify.data_cards, "main", build)
    with pytest.raises((ValueError, AssertionError)):
        recertify.rebuild_cards({"aitio": ["1"]})
