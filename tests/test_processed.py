"""Processed-copy integrity, partitioning, restart and explicit-block tests."""
import json

import pandas as pd
import pandas.testing as pdt
import pytest

from fielddata import processed
from fielddata._standard import from_raw


@pytest.mark.parametrize("package", [
    "schaeffer", "xie", "zhang2023", "evbattery", "deng", "rwth-home",
    "shenzhen_charging", "zhou2026", "cell_to_pack",
])
def test_source_input_table_preserves_released_filenames(package, monkeypatch, tmp_path):
    from fielddata.registry import metadata

    expected = {
        "schaeffer": ["field_data.zip"],
        "xie": ["DataForPub.rar"],
        "zhang2023": [f"battery_brand{i}.tar.gz" for i in (1, 2, 3)],
        "evbattery": [f"battery_dataset{i}.tar.gz" for i in (1, 2, 3)],
        "deng": [f"#{number}.rar" for number in range(1, 21)],
        "rwth-home": [f"Data_ID_{number:02d}.zip" for number in range(1, 22)],
        "shenzhen_charging": ["processed_data.xlsx"],
        "zhou2026": ["Vehicle data.zip"],
        "cell_to_pack": [f"Pack_field#{number}.zip" for number in range(1, 17)]
                        + ["ESSH1.zip", "ESSL1.zip", "ESSL2.zip", "PBSL1.zip"],
    }[package]
    monkeypatch.setattr(processed, "data_root", lambda: tmp_path)
    directory = tmp_path / metadata(package)["data_directory"]
    directory.mkdir(parents=True)
    for name in [*expected, "unrelated.csv", "unrelated.zip"]:
        (directory / name).touch()
    assert processed.source_paths(package) == sorted(directory / name for name in expected)
    (directory / expected[-1]).unlink()
    if len(expected) > 1:
        assert processed.source_paths(package) == sorted(directory / name for name in expected[:-1])
    else:
        with pytest.raises(FileNotFoundError, match="no loader input"):
            processed.source_paths(package)


@pytest.mark.parametrize("package,suffix", [("pnnl_epri", ".feather"), ("rise_conbat", ".zip")])
def test_source_input_table_retains_suffix_filter(package, suffix, monkeypatch, tmp_path):
    monkeypatch.setattr(processed, "data_root", lambda: tmp_path)
    monkeypatch.setattr(processed, "metadata", lambda package: {
        "data_directory": "fixture", "data_files": ["*"],
    })
    directory = tmp_path / "fixture"
    directory.mkdir()
    selected = directory / ("recording" + suffix)
    selected.touch()
    (directory / "README.md").touch()
    assert processed.source_paths(package) == [selected]


@pytest.fixture
def storage(monkeypatch, tmp_path):
    monkeypatch.setattr(processed, "cache_root", lambda: tmp_path / "_processed")
    monkeypatch.setattr(processed, "data_root", lambda: tmp_path)
    monkeypatch.setattr(processed, "code_version", lambda: {"revision": "test", "code_sha256": "abc",
                                                         "format_version": 1, "pandas": pd.__version__})
    monkeypatch.setattr(processed, "verify_sources", lambda package: [])
    monkeypatch.setattr(processed, "MIN_AVERAGE_PART_ROWS", 1)
    return tmp_path


def test_partition_roundtrip_and_corruption(storage):
    raw = pd.DataFrame({"current_A": [-1.0, 2.0], "voltage_V": [12.0, 12.1]},
                       index=pd.to_datetime(["2020-01-31", "2020-02-01"], utc=True))
    view = from_raw("aitio", "1", raw)
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    writer.append(view)
    manifest = writer.finish()
    assert [part["month"] for part in manifest["parts"]] == ["mixed"]
    pdt.assert_frame_equal(processed.load("aitio", "1"), view)
    assert len(processed.load("aitio", "1", month="2020-02")) == 1
    path = processed.unit_directory("aitio", "1") / manifest["parts"][0]["file"]
    path.write_bytes(b"corrupt")
    with pytest.raises(processed.StaleProcessed, match="damaged"):
        processed.load("aitio", "1")


def test_undated_and_code_staleness(storage, monkeypatch):
    raw = pd.DataFrame({"current_A": [-1.0], "soc_pct": [50.0]})
    writer = processed._Writer("cao", "QAS:0", [], processed.code_version())
    writer.append(from_raw("cao", "QAS:0", raw))
    manifest = writer.finish()
    assert manifest["parts"][0]["month"] == "undated"
    monkeypatch.setattr(processed, "code_version", lambda: {"code_sha256": "different"})
    with pytest.raises(processed.StaleProcessed, match="code changed"):
        processed.load("cao", "QAS:0")


def test_ppl_mixed_epoch_copy_matches_combined_standard(storage, monkeypatch):
    import fielddata
    from fielddata.loaders import ppl

    frames = {
        2021: pd.DataFrame({"CellVoltMax": [3.4]}, index=pd.to_datetime(["2022-01-01"], utc=True)),
        2022: pd.DataFrame({"DCCurrent": [float("nan")]}, index=pd.to_datetime(["2022-01-01"], utc=True)),
    }
    monkeypatch.setattr(ppl, "load", lambda years: frames[years[0]])
    monkeypatch.setattr(ppl, "systems", lambda: pd.DataFrame({"years": [[2021, 2022]]}))
    unit = "E_W_Brown_BESS"
    writer = processed._Writer("ppl", unit, [], processed.code_version())
    for raw in frames.values():
        writer.append(from_raw("ppl", unit, raw))
    manifest = writer.finish()
    assert "pack_current" not in manifest["parts"][0]["columns"]
    assert "cell_v_max" not in manifest["parts"][1]["columns"]
    expected = fielddata.standard("ppl", unit)
    pdt.assert_frame_equal(processed.load("ppl", unit), expected)
    assert expected["data_tier"].tolist() == ["max-min", "pack-only"]
    monkeypatch.setattr(ppl, "_ess_files", lambda: [(2021, None), (2022, None)])
    streamed = pd.concat(processed.raw_frames("ppl", unit), ignore_index=True, sort=False)
    pdt.assert_frame_equal(streamed, expected)


def test_changed_source_content(storage):
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    writer.append(pd.DataFrame({"elapsed_time_s": [0], "unit": ["1"]}))
    writer.finish()
    with pytest.raises(processed.StaleProcessed, match="source content changed"):
        processed.validate("aitio", "1", sources=[{"file": "x", "bytes": 1, "sha256": "x"}])


def test_build_continues_after_known_block_and_resumes(storage, monkeypatch):
    import fielddata
    table = pd.DataFrame({"unit": ["GIS:0", "DTI:0"], "standard_status": ["blocked", "supported"],
                          "standard_reason": ["column meanings not established", ""]})
    monkeypatch.setattr(fielddata, "standard_systems", lambda package: table)
    monkeypatch.setattr(processed, "raw_frame", lambda *args: pd.DataFrame({"current_A": [-1.0]}))
    result = processed.build("cao")
    assert result["status"].tolist() == ["blocked", "built"]
    result = processed.build("cao")
    assert result["status"].tolist() == ["blocked", "reused"]
    path = processed.unit_directory("cao", "DTI:0") / "manifest.json"
    manifest = json.loads(path.read_text())
    assert manifest["rows"] == 1 and manifest["code_version"]["revision"] == "test"


def test_invalid_time_is_flagged_and_not_dropped(storage):
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    writer.append(pd.DataFrame({"time": pd.to_datetime([None], utc=True), "source__Timestamp_raw": [""]}))
    manifest = writer.finish()
    assert manifest["rows"] == 1
    assert manifest["invalid_time_rows"] == 1
    assert manifest["parts"][0]["month"] == "undated"
    frame = processed.load("aitio", "1")
    assert pd.isna(frame["time"].iloc[0])
    assert frame["source__Timestamp_raw"].iloc[0] == ""


def test_mixed_integer_and_string_source_values_are_losslessly_encoded(storage):
    frame = pd.DataFrame({"source__raw_code": [362, "0365", None]})
    writer = processed._Writer("birds_cubesat", "TSURU", [], processed.code_version())
    writer.append(frame)
    manifest = writer.finish()
    loaded = processed.load("birds_cubesat", "TSURU")
    assert loaded["source__raw_code"].tolist()[:2] == [
        '{"type": "int", "value": 362}',
        '{"type": "str", "value": "0365"}',
    ]
    assert loaded["source__raw_code"].isna().tolist() == [False, False, True]
    assert manifest["parts"][0]["attrs"]["source_value_encodings"]["source__raw_code"].startswith("JSON tagged")


def test_m5bat_iter_load_yields_bounded_parquet_batches(monkeypatch, tmp_path):
    import zipfile
    import pyarrow as pa
    import pyarrow.parquet as pq
    from fielddata.loaders import m5bat_pbacid

    monkeypatch.setattr(m5bat_pbacid, "data_root", lambda: tmp_path)
    archive_path = tmp_path / "source.zip"
    table = pa.Table.from_pandas(pd.DataFrame(
        {"current_A_bms": [1.0, 2.0, 3.0]},
        index=pd.DatetimeIndex(["2020-01-01", "2020-01-02", "2020-01-03"],
                               tz="UTC", name="timestamp_utc")))
    parquet_path = tmp_path / "Exide1_BMS_2020.parquet"
    pq.write_table(table, parquet_path)
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.write(parquet_path, "Exide1_BMS_2020.parquet")
    monkeypatch.setattr(m5bat_pbacid, "_archive_path", lambda: archive_path)

    batches = list(m5bat_pbacid.iter_load(source="bms", chunksize=2))
    assert [len(batch) for batch in batches] == [2, 1]
    assert all(batch.index.name == "timestamp_utc" for batch in batches)
    assert pd.concat(batches)["current_A_bms"].tolist() == [1.0, 2.0, 3.0]


def test_unexpected_failure_is_recorded_and_raised(storage, monkeypatch):
    import fielddata
    table = pd.DataFrame({"unit": ["DTI:0"], "standard_status": ["supported"], "standard_reason": [""]})
    monkeypatch.setattr(fielddata, "standard_systems", lambda package: table)
    def fail(*args):
        raise RuntimeError("unreadable source")
    monkeypatch.setattr(processed, "raw_frame", fail)
    with pytest.raises(RuntimeError, match="unreadable"):
        processed.build("cao")
    summary = pd.read_csv(processed.cache_root() / "build_summary.csv")
    assert summary.iloc[-1]["status"] == "failed"


def test_streaming_snippets_keep_unit_identity_and_sign(storage, monkeypatch):
    import numpy as np
    import fielddata
    table = pd.DataFrame({"unit": ["battery_brand1:1", "battery_brand1:2", "battery_brand1:3"],
                          "archive": ["battery_brand1.tar.gz"] * 3,
                          "standard_status": ["supported", "supported", "empty"],
                          "standard_reason": ["", "", "label only"]})
    monkeypatch.setattr(fielddata, "standard_systems", lambda package: table)
    array = np.zeros((2, 8))
    array[:, 1] = -5
    array[:, 7] = [100, 110]
    records = [(f"{i}.pkl", array, {"car": i, "charge_segment": 1, "label": "00"}) for i in (1, 2)]
    from fielddata.loaders import _snippets
    monkeypatch.setattr(_snippets, "iter_snippets", lambda *args: iter(records))
    summary = processed.build("zhang2023", chunksize=2)
    assert set(summary["status"]) == {"built", "empty"}
    for unit in ("battery_brand1:1", "battery_brand1:2"):
        frame = processed.load("zhang2023", unit)
        assert frame["unit"].unique().tolist() == [unit]
        assert frame["pack_current"].tolist() == [5, 5]
        assert frame["elapsed_time_s"].tolist() == [0, 10]


def test_failed_rebuild_preserves_completed_manifest(storage):
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    writer.append(pd.DataFrame({"elapsed_time_s": [0], "unit": ["1"]}))
    original = writer.finish()
    incomplete = processed._Writer("aitio", "1", [], processed.code_version())
    incomplete.append(pd.DataFrame({"elapsed_time_s": [1], "unit": ["1"]}))
    assert processed.validate("aitio", "1")["parts"] == original["parts"]


def test_empty_source_inventory_is_not_success(monkeypatch):
    monkeypatch.setattr(processed, "source_paths", lambda package: [])
    with pytest.raises(FileNotFoundError, match="no loader input files held"):
        processed.verify_sources("ppl")


def test_verified_stats_include_absent_columns_and_nulls(storage):
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    writer.append(pd.DataFrame({"pack_voltage": [12., None], "soc": [50., 60.]}))
    writer.append(pd.DataFrame({"pack_voltage": [13.]}))
    manifest = writer.finish()
    assert manifest["verified"]
    assert manifest["column_stats"]["soc"] == {"count": 2, "nulls": 1, "min": 50., "max": 60.}
    assert manifest["column_stats"]["pack_voltage"] == {"count": 2, "nulls": 1, "min": 12., "max": 13.}


def test_failed_stats_verification_keeps_old_manifest(storage):
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    writer.append(pd.DataFrame({"pack_voltage": [12.]}))
    original = writer.finish()
    changed = processed._Writer("aitio", "1", [], processed.code_version())
    changed.append(pd.DataFrame({"pack_voltage": [13.]}))
    changed._flush()
    changed._close_part()
    path = changed.directory / changed.parts[0]["file"]
    pd.DataFrame({"pack_voltage": [14.]}).to_parquet(path, index=False)
    with pytest.raises(processed.StaleProcessed, match="stats differ"):
        changed.finish()
    assert processed._read_manifest("aitio", "1") == original


@pytest.mark.full_only  # over 5 s in quick mode
def test_alternating_months_and_small_appends_make_large_parts(storage, monkeypatch):
    import numpy as np
    import pyarrow.parquet as pq

    monkeypatch.setattr(processed, "MIN_AVERAGE_PART_ROWS", 100_000)
    times = pd.to_datetime(["2020-01-01", "2021-02-01"], utc=True)
    frame = pd.DataFrame({"time": times.take(np.arange(25_000) % 2),
                          "pack_voltage": np.arange(25_000, dtype=float)})
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    for _ in range(48):
        writer.append(frame)
    manifest = writer.finish()
    assert len(manifest["parts"]) == 2
    assert [part["rows"] for part in manifest["parts"]] == [1_000_000, 200_000]
    metadata = [pq.read_metadata(writer.directory / part["file"]) for part in manifest["parts"]]
    assert [item.num_row_groups for item in metadata] == [10, 2]
    assert all(item.row_group(group).num_rows == 100_000
               for item in metadata for group in range(item.num_row_groups))
    loaded = processed.load("aitio", "1", month="2021-02")
    assert len(loaded) == 600_000
    assert loaded.pack_voltage.iloc[:3].tolist() == [1., 3., 5.]


@pytest.mark.parametrize("guard", ["count", "density"])
def test_part_guard_aborts_before_next_file_and_preserves_old_copy(storage, monkeypatch, guard):
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    writer.append(pd.DataFrame({"x": [1.]}))
    original = writer.finish()
    original_path = writer.directory / original["parts"][0]["file"]
    changed = processed._Writer("aitio", "1", [], processed.code_version())
    changed.append(pd.DataFrame({"x": [2.]}))
    changed._flush()
    changed._close_part()
    monkeypatch.setattr(processed, "MIN_AVERAGE_PART_ROWS", 100_000 if guard == "density" else 1)
    monkeypatch.setattr(processed, "MAX_UNIT_PARTS", 1 if guard == "count" else 2_000)
    changed.append(pd.DataFrame({"x": [3.]}))
    with pytest.raises(processed.StaleProcessed, match="guard|average part"):
        changed.finish()
    changed.abort()
    assert len(list(changed.generation_directory.glob("*.parquet"))) == 1
    assert processed._read_manifest("aitio", "1") == original
    assert original_path.is_file()


def test_completed_rebuild_keeps_previous_generation(storage):
    paths = []
    for value in (1., 2.):
        writer = processed._Writer("aitio", "1", [], processed.code_version())
        writer.append(pd.DataFrame({"x": [value]}))
        manifest = writer.finish()
        paths.append(writer.directory / manifest["parts"][0]["file"])
    assert all(path.is_file() for path in paths)


def test_part_guard_enforces_exact_requested_limits(storage, monkeypatch):
    monkeypatch.setattr(processed, "MIN_AVERAGE_PART_ROWS", 100_000)
    writer = processed._Writer("aitio", "1", [], processed.code_version())
    writer._check_parts(2_000, 200_000_000)
    with pytest.raises(processed.StaleProcessed, match="2000"):
        writer._check_parts(2_001, 200_100_000)
    writer._check_parts(2, 200_000)
    with pytest.raises(processed.StaleProcessed, match="100000"):
        writer._check_parts(2, 199_999)


def test_timestamp_issue_report_keeps_invalid_rows_in_mixed_month_parts(storage, monkeypatch):
    from scripts.checks import layer2_failed_releases as checker

    monkeypatch.setattr(checker, "OUT", storage / "reports")
    checker.OUT.mkdir()
    writer = processed._Writer("ku_leuven_bev", "1", [], processed.code_version())
    writer.append(pd.DataFrame({"time": pd.to_datetime([None, "2020-01-01"]),
                                "source__Timestamp_raw": ["invalid", "2020-01-01"],
                                "session": ["s", "s"]}))
    writer.finish()
    assert checker._timestamp_issues("ku_leuven_bev", ["1"]) == 1
    report = pd.read_csv(checker.OUT / "timestamp_issues.csv")
    assert report.loc[0, "source_timestamp_value"] == "invalid"


def test_stanford_spot_check_is_independent_of_part_and_session_boundaries(storage, monkeypatch):
    from scripts.checks import layer2_extension as checker

    frame = pd.DataFrame({"time": pd.date_range("2020-01-01", periods=6), "pack_voltage": range(6)})
    writer = processed._Writer("stanford_ev", "EV1", [], processed.code_version())
    writer.append(frame)
    writer.finish()
    monkeypatch.setattr(processed, "raw_frames", lambda *args:
                        (chunk for chunk in [frame.iloc[:2], frame.iloc[2:]]))
    assert checker._spot_check("stanford_ev", "EV1") == 2


def test_preferred_reader_rejects_stale_loader_and_streams_verified(storage, monkeypatch):
    version = processed.code_version()
    version["loader_sha256"] = "current"
    monkeypatch.setattr(processed, "loader_hash", lambda package: "current")
    writer = processed._Writer("aitio", "1", [], version)
    writer.append(pd.DataFrame({"pack_voltage": [12., 13., 14.]}))
    writer.finish()
    assert [len(f) for f in processed.preferred_frames("aitio", "1", chunksize=2)] == [2, 1]
    monkeypatch.setattr(processed, "loader_hash", lambda package: "changed")
    fallback = lambda: iter([pd.DataFrame({"pack_voltage": [99.]})])
    assert next(processed.preferred_frames("aitio", "1", fallback=fallback)).pack_voltage.tolist() == [99.]


@pytest.mark.parametrize("strict", [False, True])
def test_small_missing_copy_reads_originals_quietly(storage, monkeypatch, caplog, strict):
    monkeypatch.setattr(processed, "local_config", lambda: {"require_verified_copy_for_large": strict})
    monkeypatch.setattr(processed, "_WARNED_ORIGINALS", set())
    frame = pd.DataFrame({"pack_voltage": [12.]})
    result = list(processed.preferred_frames("aitio", "missing", fallback=lambda: iter([frame])))
    pdt.assert_frame_equal(result[0], frame)
    assert not caplog.records


@pytest.mark.parametrize("state", ["missing", "unverified", "stale", "invalid"])
def test_large_copy_failure_warns_once_per_release(storage, monkeypatch, caplog, state):
    monkeypatch.setattr(processed, "local_config", lambda: {})
    monkeypatch.setattr(processed, "_WARNED_ORIGINALS", set())
    if state != "missing":
        path = processed.unit_directory("evbattery", "one") / "manifest.json"
        path.parent.mkdir(parents=True)
        path.write_text({
            "unverified": json.dumps({"package": "evbattery", "unit": "one", "verified": False}),
            "stale": json.dumps({"package": "evbattery", "unit": "one", "verified": True,
                                 "code_version": {"loader_sha256": "obsolete"}}),
            "invalid": "{broken",
        }[state])
    frame = pd.DataFrame({"pack_voltage": [99.]})
    for unit in ["one", "two"]:
        assert list(processed.preferred_frames("evbattery", unit, fallback=lambda: iter([frame])))[0] is frame
    assert len(caplog.records) == 1
    assert "evbattery" in caplog.text and "python -m fielddata.processed evbattery --force" in caplog.text
    assert "Reading original files" in caplog.text


def test_strict_large_stops_and_escape_hatch_logs_every_use(storage, monkeypatch, caplog):
    monkeypatch.setattr(processed, "local_config", lambda: {"require_verified_copy_for_large": True})
    calls = []

    def fallback():
        calls.append("read")
        yield pd.DataFrame({"pack_voltage": [99.]})

    with pytest.raises(processed.StaleProcessed, match="ppl.*python -m fielddata.processed ppl --force"):
        list(processed.preferred_frames("ppl", "E_W_Brown_BESS", fallback=fallback))
    assert not calls
    for _ in range(2):
        list(processed.preferred_frames("ppl", "E_W_Brown_BESS", fallback=fallback, allow_original=True))
    assert calls == ["read", "read"]
    assert len(caplog.records) == 2 and "allow_original=True" in caplog.text


def test_strict_large_uses_verified_copy(storage, monkeypatch):
    monkeypatch.setattr(processed, "local_config", lambda: {"require_verified_copy_for_large": True})
    monkeypatch.setattr(processed, "loader_hash", lambda package: "current")
    version = dict(processed.code_version(), loader_sha256="current")
    writer = processed._Writer("ppl", "E_W_Brown_BESS", [], version)
    frame = pd.DataFrame({"pack_voltage": [12.]})
    writer.append(frame)
    writer.finish()
    result = list(processed.preferred_frames("ppl", "E_W_Brown_BESS"))
    pdt.assert_frame_equal(result[0], frame)


def test_rwth_csv_stream_is_bounded_and_preserves_order(monkeypatch, tmp_path):
    import zipfile
    from fielddata.loaders import rwth_home

    archive = tmp_path / "Data_ID_01.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("01/2020_01_System_ID_01.csv",
                   "Time,I_in_A\n02-Jan-2020 00:00:00,2\n01-Jan-2020 00:00:00,1\n")
    monkeypatch.setattr(rwth_home, "directory", lambda package: tmp_path)
    frames = list(rwth_home.iter_load("01", chunksize=1))
    assert [len(f) for f in frames] == [1, 1]
    assert pd.concat(frames).I_in_A.tolist() == [2, 1]
    assert all(f.unit.tolist() == ["01"] for f in frames)


def test_rwth_arrow_matches_standard_pandas_values(monkeypatch, tmp_path):
    import zipfile
    from fielddata.loaders import rwth_home

    with zipfile.ZipFile(tmp_path / "Data_ID_01.zip", "w") as archive:
        archive.writestr("01/2020_01_System_ID_01.csv",
                        "Time,P_in_W,V_in_V,I_in_A,T_Bat_in_C,T_Room_in_C,Interpolated\n"
                        "02-Jan-2020 00:00:00,1234.5,51.25,24,22.5,20,0\n"
                        "01-Jan-2020 00:00:00,-1000,48,-20,NaN,19.25,1\n"
                        "01-Jan-2020 00:00:00,NaN,1.48791e-37,NaN,NaN,NaN,0\n")
    monkeypatch.setattr(rwth_home, "directory", lambda package: tmp_path)
    expected = list(processed.raw_frames("rwth-home", "01", chunksize=2))
    actual = list(processed.raw_frames("rwth-home", "01", chunksize=2, engine="arrow"))
    assert [len(frame) for frame in actual] == [2, 1]
    pd.testing.assert_frame_equal(pd.concat(actual), pd.concat(expected), check_dtype=False)
    assert actual[0].pack_power.tolist() == [1.2345, -1.]
    assert actual[0].pack_current.tolist() == [24., -20.]
    assert actual[1].pack_voltage.iloc[0] == expected[1].pack_voltage.iloc[0]


def test_zhou_stream_filters_vin_and_keeps_released_order(monkeypatch, tmp_path):
    import zipfile
    from fielddata.loaders import zhou2026

    frame = pd.DataFrame({"vin": ["vehicle45", "other", "vehicle45"],
                          "Timestamp": [20200102000000, 20200103000000, 20200101000000],
                          "TotalCurrent": [1., 99., 2.]})
    path = tmp_path / "part.parquet"
    frame.to_parquet(path, index=False)
    with zipfile.ZipFile(tmp_path / "Vehicle data.zip", "w") as z:
        z.write(path, "Vehicle data/part.parquet")
    monkeypatch.setattr(zhou2026, "directory", lambda package: tmp_path)
    monkeypatch.setattr(zhou2026, "data_root", lambda: tmp_path)
    monkeypatch.setattr(zhou2026, "_index", lambda: pd.DataFrame(
        {"vin": ["vehicle45"], "partition": ["Vehicle data/part.parquet"]}))
    frames = list(zhou2026.iter_load("vehicle45", chunksize=1))
    assert [len(f) for f in frames] == [1, 1]
    assert pd.concat(frames).TotalCurrent.tolist() == [1., 2.]
    assert not list((tmp_path / "_processed" / ".zhou2026-tmp").iterdir())


def test_stanford_conversion_is_bounded_and_preserves_session_seconds(monkeypatch):
    from fielddata.loaders import stanford_ev

    name = "20200101_000000"
    raw = pd.DataFrame({"session": [name] * 5, "t": [0., .01, .02, .03, .04],
                        "V_pack_bms": [300., 301., 302., 303., 304.]})
    monkeypatch.setattr(stanford_ev, "load", lambda **kwargs: raw)
    monkeypatch.setattr(stanford_ev, "sessions", lambda: pd.DataFrame({"session": [name]}))
    frames = list(processed.raw_frames("stanford_ev", "EV1", chunksize=2))
    assert [len(f) for f in frames] == [2, 2, 1]
    assert pd.concat(frames).elapsed_time_s.tolist() == raw.t.tolist()
    assert pd.concat(frames).pack_voltage.tolist() == raw.V_pack_bms.tolist()


def test_requested_stanford_conversion_does_not_reuse_provenance(storage, monkeypatch, tmp_path):
    import json
    from scripts.checks import stanford_rwth_finish as runner

    version = processed.code_version() | {"loader_sha256": "current"}
    monkeypatch.setattr(processed, "loader_hash", lambda package: "current")
    writer = processed._Writer("stanford_ev", "EV1", [], version)
    writer.append(pd.DataFrame({"pack_voltage": [12.]}))
    writer.finish()
    (tmp_path / "stanford_ev-sources.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(runner, "run_root", lambda: tmp_path)
    monkeypatch.setattr(runner, "peak_gib", lambda: 0.1)
    monkeypatch.setattr(runner, "provenance_reason", lambda *args: "")
    monkeypatch.setattr(processed, "producing_version", lambda package: version)
    monkeypatch.setattr(processed, "raw_frames", lambda *args, **kwargs:
                        iter([pd.DataFrame({"pack_voltage": [13.]})]))
    assert runner.worker("stanford_ev", "EV1", force_conversion=True) == 0
    assert processed.ready_manifest("stanford_ev", "EV1")["column_stats"]["pack_voltage"]["max"] == 13.
    assert json.loads((tmp_path / "stanford_ev-EV1.json").read_text())["status"] == "reconverted"


def test_read_ahead_keeps_order_raises_errors_and_closes_on_early_stop():
    closed = []

    def frames(fail=False):
        try:
            for i in range(50):
                if fail and i == 3:
                    raise OSError("read failed")
                yield i
        finally:
            closed.append(fail)

    assert list(processed._read_ahead(frames())) == list(range(50))
    with pytest.raises(OSError, match="read failed"):
        list(processed._read_ahead(frames(fail=True)))
    reader = processed._read_ahead(frames())
    assert [next(reader), next(reader)] == [0, 1]
    reader.close()
    assert closed == [False, True, False]


@pytest.mark.parametrize("workers,step_hours,calls_expected,stopped", [
    (2, 1., ["1", "2", "3", "4", "5"], False),
    (1, 2.5, ["1", "2", "3"], True),
])
def test_conversion_pool_stops_at_wall_clock_limit(storage, monkeypatch, workers, step_hours, calls_expected, stopped):
    from scripts.checks import parquet_five_releases as runner
    import fielddata
    from fielddata.loaders import changan

    root = runner.run_root()
    (root / "card_equivalence.json").write_text(json.dumps(
        [{"package": p, "unit": str(unit), "equal": True} for p in runner.SMALL for unit in range(1, 6)]))
    table = pd.DataFrame({"unit": ["1", "2", "3", "4", "5"],
                          "standard_status": ["supported"] * 5})
    monkeypatch.setattr(fielddata, "standard_systems", lambda package: table)
    monkeypatch.setattr(changan, "fleet", lambda: pd.DataFrame({"veh": list("12345"), "rows": [10] * 5}))

    def missing(*args):
        raise processed.StaleProcessed("not verified")

    monkeypatch.setattr(processed, "ready_manifest", missing)
    clock, calls, active = [0.], [], []
    monkeypatch.setattr(runner.time, "perf_counter", lambda: clock[0])
    monkeypatch.setattr(runner.time, "sleep", lambda seconds: None)

    class Process:
        def __init__(self, args, **kwargs):
            package, unit = args[args.index("--worker") + 1:args.index("--worker") + 3]
            assert args[args.index("--guard-gib") + 1] == str(min(3.0, 7.5 / workers))
            calls.append(unit)
            active.append(unit)
            assert len(active) <= workers
            clock[0] += step_hours * 3600
            runner.save(runner.record_path(package, unit), {"package": package, "unit": unit, "status": "built",
                        "seconds": step_hours * 3600, "rows": 10, "bytes": 100, "peak_memory_gib": .1, "error": ""})
            self.unit = unit

        def poll(self):
            active.remove(self.unit)
            return 0

    monkeypatch.setattr(runner.subprocess, "Popen", Process)
    reported = []
    assert runner.run(["changan"], workers=workers, hours=6, on_unit=reported.append) == 0
    assert calls == calls_expected
    assert [row["unit"] for row in reported] == calls_expected
    summary = json.loads((root / "summary.json").read_text())
    assert summary["stopped"] == stopped
    assert "projected_remaining_hours" in summary


def test_changan_arrow_chunks_equal_pandas_chunks_exactly():
    import io
    from fielddata.loaders import changan

    text = ("terminaltime,soc,totalvoltage,speed,chargestatus,batteryvoltage,probetemperatures\n"
            "10,50,350.1,,3,3.201~3.202,22~23\n"
            "20,51,350.2,,3,3.203~3.204,22~24\n"
            "30,,350.3,0.0,1,NA~NA,22~24\n"
            "40,52,350.25,1.5,1,,null\n"
            "50,53,350,2,255,3.1~3.2,-40~-40\n"
            "60,54,1e2,,1,3.3~3.4,1~2\n"
            "70,55,0.1,,3,3.5~3.6,3~4\n")
    quoted = text + '80,"56",350.4,,3,"\\"3.7~3.8\\"",5~6\n90,57,350.5,,3,"3.9~4.0",""\n'
    for text in (text, quoted):
        for size in (1, 2, 3, 7, 50):
            expected = list(pd.read_csv(io.BytesIO(text.encode()), chunksize=size))
            for block_size in (5, 64, 1 << 20):
                actual = list(changan._arrow_chunks(io.BufferedReader(io.BytesIO(text.encode())), size, block_size))
                assert len(actual) == len(expected)
                for left, right in zip(actual, expected):
                    pdt.assert_frame_equal(left, right, check_exact=True)


@pytest.mark.parametrize("body,reason", [
    ('1,"3.2~3.3\n', "spans lines"),
    ("x,3.2~3.3\n", "outside the known string"),
    ("1,3.2\n2,3.2~3.3\n", "without a separator"),
    ("1,3.2~3.3,9\n", "could not parse"),
])
def test_changan_arrow_chunks_decline_what_pandas_might_read_differently(body, reason):
    import io
    from fielddata.loaders import changan

    stream = io.BufferedReader(io.BytesIO(("terminaltime,batteryvoltage\n" + body).encode()))
    with pytest.raises(changan.ArrowParseUnsupported, match=reason):
        list(changan._arrow_chunks(stream, 10))


def test_column_stats_from_parquet_batches_equal_stats_from_frames(tmp_path):
    import pyarrow.parquet as pq

    frame = pd.DataFrame({"a": [1.5, float("nan"), None, -2.0], "b": pd.array([1, None, 3, 4], dtype="Int64"),
                          "c": ["x", None, "z", "y"], "t": pd.to_datetime(["2020-01-01", None, "2021-05-01", "2019-01-01"])})
    frame.to_parquet(tmp_path / "p.parquet", index=False)
    from_frame, from_batches = processed.ColumnStats(), processed.ColumnStats()
    from_frame.add(frame)
    for batch in pq.ParquetFile(tmp_path / "p.parquet").iter_batches(batch_size=3):
        from_batches.add(batch)
    assert (from_batches.rows, from_batches.columns) == (from_frame.rows, from_frame.columns)


def test_conversion_rejects_incomplete_small_release_gate(storage, monkeypatch):
    from scripts.checks import parquet_five_releases as runner

    table = pd.DataFrame({"unit": ["1", "2"], "standard_status": ["supported"] * 2})
    monkeypatch.setattr(runner.fielddata, "standard_systems", lambda package: table)
    (runner.run_root() / "card_equivalence.json").write_text(json.dumps(
        [{"package": p, "unit": "1", "equal": True} for p in runner.SMALL]))

    def unexpected_raw_read(*args):
        raise AssertionError("An incomplete comparison must stop before any raw verification")

    monkeypatch.setattr(processed, "verify_sources", unexpected_raw_read)
    with pytest.raises(ValueError, match="incomplete"):
        runner.run(["changan"])
