"""Synthetic archive checks, with no released-data access."""
import io
import zipfile

import pandas as pd
import pandas.testing as pdt
import pytest

import fielddata
from fielddata import counting
from fielddata.loaders import cornejo_stabl as cs


@pytest.fixture
def release(tmp_path, monkeypatch):
    path = tmp_path / cs.ARCHIVE
    path.parent.mkdir(parents=True)
    time = ["2025-12-10T14:00:00Z", "2025-12-10T14:00:10Z"]
    # Keep the publisher's lexical order, distinct from numerical cell order.
    cells = {f"cell_voltage_1_1_1_{n}": [3.8, 3.9] for n in sorted(range(1, 13), key=str)}
    cells["cell_voltage_1_1_1_1"] = [0.0, float("nan")]
    tables = {"cell_voltages": pd.DataFrame({"_time": time, **cells}),
              "module_current_average": pd.DataFrame({"_time": time, "module_average_current_1_1": [5.0, -4.0]}),
              "module_voltage": pd.DataFrame({"_time": time, "module_voltage_1_1": [45.0, 46.0]}),
              "battery_temperature": pd.DataFrame({"_time": time, "battery_sensor_temperature_1_1_1": [25.0, 80.0]})}
    reference = pd.DataFrame({"timestamp_utc": pd.to_datetime(["2026-01-31 20:09:48"]),
                              "m1_current": [-2.0], "m1_cell01": [3.8]})
    content = io.BytesIO()
    reference.to_parquet(content, index=False)
    with zipfile.ZipFile(path, "w") as archive:
        for name, frame in tables.items():
            archive.writestr(f"publisher/yuasa/data/cycles/{name}.csv", frame.to_csv(index=False))
        archive.writestr("publisher/yuasa/data/validation/test.parquet", content.getvalue())
        archive.writestr("publisher/yuasa/data/validation/reference_ocv.csv", "v,soc\n3.8,0.5\n")
        archive.writestr("publisher/README.md", "Field data and separate reference measurements.")
    monkeypatch.setattr(cs, "directory", lambda package: tmp_path)
    return path, tables


def test_native_values_and_channel_identity_are_preserved(release):
    path, tables = release
    before = path.read_bytes()
    raw = fielddata.load("cornejo_stabl")
    expected = tables["cell_voltages"].copy()
    expected["_time"] = pd.to_datetime(expected["_time"], utc=True)
    pdt.assert_frame_equal(raw, expected)
    pdt.assert_frame_equal(cs.load(clean=True), expected)
    assert cs.load(clean=True).attrs["masked_value_count"] == 0
    mapping = cs.cells()
    assert mapping["cell"].tolist() == list(range(1, 13))
    assert mapping["physical_cells"].sum() == 24
    assert counting.units("cornejo_stabl") == 1
    assert cs.systems().iloc[0]["modules"] == 1
    assert path.read_bytes() == before


def test_standard_is_charge_positive_and_does_not_invent_pack_signals(release):
    native = cs.load("cycles/module_current_average")
    result = fielddata.standard("cornejo_stabl", unit="system", module="P1M1")
    assert native["module_average_current_1_1"].tolist() == [5.0, -4.0]
    assert result["module_current"].tolist() == [-5.0, 4.0]
    assert result["temperature"].tolist() == [25.0, 80.0]
    assert "pack_voltage" not in result and "pack_current" not in result
    assert result["cell_v_001"].iloc[0] == 0.0
    assert result["cell_v_001"].isna().iloc[1]
    assert str(result.index.tz) == "UTC"
    with pytest.raises(ValueError, match="only system"):
        cs.standard(unit="P1M1")
    with pytest.raises(ValueError, match="invalid module"):
        cs.standard(module="P4M1")


def test_publisher_reference_is_explicit_and_never_a_new_unit(release):
    before = release[0].read_bytes()
    frame = cs.load("validation/test.parquet")
    assert frame["m1_current"].iloc[0] == -2
    assert str(frame["timestamp_utc"].dt.tz) == "UTC"
    assert list(cs.load("validation/reference_ocv").columns) == ["v", "soc"]
    assert not any(name.startswith("validation/") for name in cs.FIELD_RECORDINGS)
    assert "cycles/oscilloscope_p1_m9" not in cs.FIELD_RECORDINGS
    assert cs.source("README.md").startswith("Field data")
    with pytest.raises(ValueError, match="Use load"):
        cs.source("yuasa/data/cycles/cell_voltages.csv")
    with pytest.raises(ValueError, match="unknown"):
        cs.load("cycles/missing")
    assert release[0].read_bytes() == before


def test_standard_keeps_asynchronous_missing_samples(release, monkeypatch):
    original = cs.load

    def asynchronous(recording="cycles/cell_voltages", **kwargs):
        frame = original(recording, **kwargs)
        if recording == "cycles/module_current_average":
            frame["_time"] += pd.Timedelta(seconds=1)
        return frame

    monkeypatch.setattr(cs, "load", asynchronous)
    frame = cs.standard()
    assert len(frame) == 4
    assert frame["module_current"].isna().sum() == 2
    assert frame["module_voltage"].isna().sum() == 2


@pytest.mark.parametrize("channel", ["cell_voltage_4_1_1_1", "cell_voltage_1_1_2_1", "unnamed_signal"])
def test_unrecognized_cell_indices_are_not_silently_counted(monkeypatch, channel):
    monkeypatch.setattr(cs, "load", lambda: pd.DataFrame({"_time": [0], channel: [3.8]}))
    with pytest.raises(ValueError, match="unexpected cell indices|unrecognized cell-voltage"):
        cs.cells()
