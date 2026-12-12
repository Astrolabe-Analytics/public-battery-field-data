"""Synthetic regressions for the v1.4 standard-view mappings (Pb1:bsc, tum_id3_2022, tumftm, shenzhen_charging,
cell_to_pack, rise_conbat, Cao GIS). Evidence for each mapping: reports/checks/standard_view_evidence/ and
reports/checks/pb1_bsc_voltage_point.json."""
import numpy as np
import pandas as pd
import pandas.testing as pdt
import pytest

import fielddata
from fielddata._standard import UnsupportedStandard, from_raw


def test_m5bat_pb1_bsc_maps_battery_side_voltage_and_reverses_sign():
    raw = pd.DataFrame({"voltage_bat_V_bsc": [620.0, 615.0], "voltage_inv_V_bsc": [625.3, 0.0],
                        "current_A_bsc": [100.0, -50.0], "current_ac_A_bsc": [10.0, 5.0]})
    before = raw.copy(deep=True)
    out = from_raw("m5bat-pbacid", "Pb1:bsc", raw)
    assert out["pack_voltage"].tolist() == [620.0, 615.0]
    assert out["pack_current"].tolist() == [-100.0, 50.0]   # publisher discharge positive
    assert out["source__voltage_inv_V_bsc"].tolist() == [625.3, 0.0]
    assert out["source__current_ac_A_bsc"].tolist() == [10.0, 5.0]
    pdt.assert_frame_equal(raw, before)


def test_m5bat_pb1_bms_mapping_unchanged():
    raw = pd.DataFrame({"current_A_bms": [10.0], "voltage_bat_V_bms": [620.0], "soc_pct_bms": [50.0],
                        "power_dc_W_bms": [6200.0]})
    out = from_raw("m5bat-pbacid", "Pb1:bms", raw)
    assert out[["pack_current", "pack_voltage", "soc", "pack_power"]].iloc[0].tolist() == [-10.0, 620.0, 50.0, -6.2]
    assert not any(column.endswith("_bsc") for column in out.columns)


def test_tum_id3_cells_temperatures_and_charge_positive_current():
    raw = pd.DataFrame({"time": [1, 2], "hv_battery_current": [5.0, -3.0], "hv_battery_voltage": [400.0, 401.0],
                        "hv_soc": [50.0, 51.0], "cell_voltage_1": [3.7, 3.8], "cell_voltage_108": [3.6, 3.7],
                        "pack_temp_0": [20.0, 21.0], "pack_temp_18": [22.0, 23.0], "hv_battery_temp_inlet": [15.0, 16.0]})
    out = from_raw("tum_id3_2022", "ID3", raw)
    assert out["pack_current"].tolist() == [5.0, -3.0]
    assert out["cell_v_001"].tolist() == [3.7, 3.8] and out["cell_v_108"].tolist() == [3.6, 3.7]
    assert out["temperature"].tolist() == [20.0, 21.0] and out["temp_018"].tolist() == [22.0, 23.0]
    assert "source__hv_battery_temp_inlet" in out and "source__time" in out and "time" not in out
    assert out["data_tier"].iloc[0] == "per-cell"


def test_tumftm_long_format_signals_get_their_own_columns_without_filling():
    raw = pd.DataFrame({"vehicle_id": ["ID1"] * 4, "time": pd.date_range("2024-01-01", periods=4, freq="s"),
                        "value_id": [1200, 900, 4, 1209], "value": [400.0, 55.0, 30.0, 25.0]})
    before = raw.copy(deep=True)
    out = from_raw("tumftm", "ID1", raw)
    assert len(out) == 4
    assert out["pack_voltage"].tolist()[0] == 400.0 and out["pack_voltage"].isna().tolist() == [False, True, True, True]
    assert out["soc"].tolist()[1] == 55.0 and out["temp_max"].tolist()[3] == 25.0
    assert out["temp_min"].isna().all()
    assert out["source__value"].tolist() == [400.0, 55.0, 30.0, 25.0]
    pdt.assert_frame_equal(raw, before)


def test_shenzhen_charger_signals_map_charge_positive():
    raw = pd.DataFrame({"end_time": ["2021-01-01 00:00:00", "2021-01-01 00:01:00"], "chargingv": [350.0, 351.0],
                        "charginga": [100.0, 99.0], "current_soc": [40.0, 41.0], "out_power": [35.0, 34.75],
                        "charging_gun_temperature1": [30.0, 31.0]})
    out = from_raw("shenzhen_charging", "1", raw)
    assert out["pack_current"].tolist() == [100.0, 99.0] and out["pack_power"].tolist() == [35.0, 34.75]
    assert out["pack_voltage"].tolist() == [350.0, 351.0] and out["soc"].tolist() == [40.0, 41.0]
    assert "source__charging_gun_temperature1" in out and "temperature" not in out


def test_cell_to_pack_field_pack_maps_and_lab_units_stay_blocked():
    raw = pd.DataFrame({"item": [0, 0], "time(s)": [0.0, 10.0], "current(A)": [-63.3, -63.4], "SOC": [10.0, 10.2],
                        "Vpack": [7.0, 7.1], "V1": [3.5, 3.55], "V2": [3.5, 3.55]})
    out = from_raw("cell_to_pack", "Pack_field#3", raw)
    assert out["pack_current"].tolist() == [63.3, 63.4]   # charging is negative as released
    assert out["cell_v_001"].tolist() == [3.5, 3.55] and out["cell_v_002"].tolist() == [3.5, 3.55]
    assert out["item"].tolist() == [0, 0] and "source__time(s)" in out and out["data_tier"].iloc[0] == "per-cell"
    with pytest.raises(UnsupportedStandard, match="not a field unit"):
        from_raw("cell_to_pack", "ESSH1/Cell#31", raw)


def test_cell_to_pack_inventory_blocks_laboratory_units_only(monkeypatch):
    loader = fielddata._loader("cell_to_pack")
    monkeypatch.setattr(loader, "systems", lambda: pd.DataFrame({"unit": ["Pack_field#1", "ESSH1/Cell#31"],
                                                                  "kind": ["field pack", "laboratory cell"]}))
    table = fielddata.standard_systems("cell_to_pack").set_index("unit")
    assert table.loc["Pack_field#1", "standard_status"] == "supported"
    assert table.loc["Pack_field#1", "data_tier"] == "per-cell"
    assert table.loc["ESSH1/Cell#31", "standard_status"] == "blocked"


def test_rise_conbat_module_view_parses_utc_hour_and_text_temperature():
    raw = pd.DataFrame({"hour": ["2024-02-10T00:00:00+00:00", "2024-02-10T01:00:00+00:00"],
                        "module_uuid": ["H400788-1"] * 2, "voltage": [44.1, 44.2], "voltage_is_filler": ["f", "f"],
                        "temperature": ["21.5", "22.0"], "temperature_is_filler": ["f", "t"]})
    out = from_raw("rise_conbat", "H400788-1", raw)
    assert str(out["time"].dt.tz) == "UTC" and out["time"].iloc[1] == pd.Timestamp("2024-02-10 01:00", tz="UTC")
    assert out["pack_voltage"].tolist() == [44.1, 44.2]
    assert out["temperature"].tolist() == [21.5, 22.0]
    assert out["source__temperature_is_filler"].tolist() == ["f", "t"]
    bad = raw.assign(temperature=["21.5", "warm"])
    with pytest.raises(ValueError):
        from_raw("rise_conbat", "H400788-1", bad)


def test_rise_conbat_inventory_blocks_modules_without_module_uuid_rows(monkeypatch):
    loader = fielddata._loader("rise_conbat")
    installs = pd.DataFrame({"id": ["A-1", "B-1", "C-1"],
                             "end_date": [pd.NaT, pd.Timestamp("2023-06-01", tz="UTC"),
                                          pd.Timestamp("2024-01-05", tz="UTC")]})
    monkeypatch.setattr(loader, "installations", lambda: installs)
    monkeypatch.setattr(loader, "systems", lambda: pd.DataFrame({"unit": ["A-1", "B-1", "C-1"]}))
    table = fielddata.standard_systems("rise_conbat").set_index("unit")
    assert table["standard_status"].to_dict() == {"A-1": "supported", "B-1": "blocked", "C-1": "supported"}
    assert "module_uuid" in table.loc["B-1", "standard_reason"]


def test_cao_gis_stays_blocked():
    with pytest.raises(UnsupportedStandard, match="GIS"):
        from_raw("cao", "GIS:0", pd.DataFrame({"col_00": [1.0]}))
