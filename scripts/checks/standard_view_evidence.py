"""Measured evidence for the standard-view mappings of six releases (queue row 56).

What it checks, all on raw loader values (no cleaning), read only through the package loaders:
  tum_id3_2022       pack current sign and unit (integrated current against BMS SOC change), pack voltage point
                     (hv_battery_voltage against the sum of the 108 cell voltages), ranges of SOC and min/max temperature.
  tumftm             per vehicle ranges of hv_battery_voltage, hv_soc, hv_temp_min and hv_temp_max (value ids 1200, 900,
                     1208, 1209).
  shenzhen_charging  charginga sign against SOC change per session, chargingv x charginga against out_power, ranges.
  cell_to_pack       per field pack: Vpack against the sum of V1..V416, current sign against SOC change, SOC range.
  rise_conbat        module-level files: columns per window, voltage and temperature ranges, module_uuid against the
                     module-info ids.
  cao                GIS vin_2 (generic names): per column ranges over all 41 vehicles.

Reads released files through fielddata (run under the shared read lock). Writes one JSON per release to
reports/checks/standard_view_evidence/<release>.json. Run, for example:
    python ..\\battery-field-analysis\\scripts\\raw_read_lock.py run <task> -- ^
        python scripts/checks/standard_view_evidence.py tum_id3_2022
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fielddata  # noqa: E402

OUT = ROOT / "reports" / "checks" / "standard_view_evidence"


def q(series: pd.Series) -> dict:
    s = pd.to_numeric(series, errors="coerce").dropna()
    if s.empty:
        return {"n": 0}
    return {"n": int(len(s)), "min": float(s.min()), "p01": float(s.quantile(0.01)), "median": float(s.median()),
            "p99": float(s.quantile(0.99)), "max": float(s.max())}


def sign_summary(rows: list[dict], key: str = "agree") -> dict:
    used = [r for r in rows if r.get(key) is not None]
    agree = sum(1 for r in used if r[key])
    return {"pieces": len(used), "same_sign": agree, "opposite_sign": len(used) - agree}


def tum_id3_2022() -> dict:
    loader = fielddata._loader("tum_id3_2022")
    cells = [f"cell_voltage_{i}" for i in range(1, 109)]
    wanted = ["hv_battery_current", "hv_battery_voltage", "hv_soc", "hv_temp_min", "hv_temp_max", *cells]
    tracks, voltage_diff, ranges = [], [], {c: [] for c in ["hv_battery_current", "hv_battery_voltage", "hv_soc",
                                                             "hv_temp_min", "hv_temp_max"]}
    cell_values = []
    for number in loader.tracks()["track"]:
        frame = loader.load(track=int(number), columns=wanted)
        for column in ranges:
            if column in frame:
                ranges[column].append(frame[column])
        if {"hv_battery_current", "hv_soc"} <= set(frame.columns):
            part = frame[["time", "hv_battery_current", "hv_soc"]].dropna(subset=["time"]).sort_values("time")
            dt = part["time"].diff().div(1000.0)
            current = part["hv_battery_current"].ffill()
            ok = dt.between(0, 2) & current.notna()
            ah = float((current.shift()[ok] * dt[ok]).sum() / 3600.0)
            soc = part["hv_soc"].dropna()
            dsoc = float(soc.iloc[-1] - soc.iloc[0]) if len(soc) > 1 else float("nan")
            row = {"track": int(number), "integrated_current_Ah": round(ah, 3), "soc_change_pct": dsoc,
                   "agree": None, "Ah_per_soc_pct": None}
            if abs(dsoc) >= 2 and abs(ah) > 0.5:
                row["agree"] = bool(np.sign(ah) == np.sign(dsoc))
                row["Ah_per_soc_pct"] = round(ah / dsoc, 3)
            tracks.append(row)
        present = [c for c in cells if c in frame]
        if len(present) == 108 and "hv_battery_voltage" in frame:
            both = frame[["hv_battery_voltage", *present]].dropna()
            if not both.empty:
                total = both[present].sum(axis=1)
                voltage_diff.append(both["hv_battery_voltage"] - total)
                cell_values.append(both[present].stack())
    used = [t for t in tracks if t["agree"] is not None]
    capacity = [t["Ah_per_soc_pct"] * 100 for t in used]
    diff = pd.concat(voltage_diff) if voltage_diff else pd.Series(dtype=float)
    return {
        "current_sign": sign_summary(tracks) | {
            "rule": "per drive with |SOC change| >= 2 % and |integrated current| > 0.5 Ah; same sign means "
                    "positive current raises SOC (charge positive)",
            "apparent_capacity_Ah_median": float(np.median(capacity)) if capacity else None,
            "apparent_capacity_Ah_p10_p90": [float(np.percentile(capacity, 10)), float(np.percentile(capacity, 90))]
            if capacity else None,
            "paper_pack_capacity_Ah": "2 x 78 Ah = 156 Ah (paper Eq. 1, as quoted in tumftm_SCHEMA.md)"},
        "pack_voltage_minus_cell_sum_V": q(diff),
        "cell_voltage_V": q(pd.concat(cell_values)) if cell_values else {"n": 0},
        "ranges": {k: q(pd.concat(v)) if v else {"n": 0} for k, v in ranges.items()},
        "drives": len(tracks),
    }


def tumftm() -> dict:
    loader = fielddata._loader("tumftm")
    out = {}
    for unit in loader.systems()["unit"] if "unit" in loader.systems() else loader.systems().iloc[:, 0]:
        frame = loader.load(unit, value_id=[1200, 900, 1208, 1209])
        out[str(unit)] = {str(name): q(group["value"]) for name, group in frame.groupby("variable_name")}
    return {"vehicles": out}


def shenzhen_charging() -> dict:
    raw = fielddata.load("shenzhen_charging")
    raw = raw.drop_duplicates(subset=["transaction_id", "id"])
    pieces = []
    for unit, part in raw.groupby("transaction_id", sort=False):
        part = part.sort_values("end_time")
        soc = pd.to_numeric(part["current_soc"], errors="coerce").dropna()
        current = pd.to_numeric(part["charginga"], errors="coerce").dropna()
        if len(soc) < 2 or current.empty:
            continue
        dsoc = float(soc.iloc[-1] - soc.iloc[0])
        mean_current = float(current.mean())
        agree = bool(np.sign(mean_current) == np.sign(dsoc)) if abs(dsoc) >= 2 and abs(mean_current) > 0.5 else None
        pieces.append({"agree": agree})
    v = pd.to_numeric(raw["chargingv"], errors="coerce")
    a = pd.to_numeric(raw["charginga"], errors="coerce")
    p = pd.to_numeric(raw["out_power"], errors="coerce")
    both = (v.notna() & a.notna() & p.notna() & (p.abs() > 1))
    ratio = (v[both] * a[both] / 1000.0) / p[both]
    return {
        "current_sign": sign_summary(pieces) | {
            "rule": "per session with |SOC change| >= 2 % and |mean charginga| > 0.5; same sign means positive "
                    "charginga raises SOC"},
        "chargingv_x_charginga_over_1000_div_out_power": q(ratio),
        "ranges": {c: q(raw[c]) for c in ["chargingv", "charginga", "out_power", "current_soc",
                                          "total_charging_kwh"]},
        "rows_distinct": int(len(raw)),
    }


def cell_to_pack() -> dict:
    loader = fielddata._loader("cell_to_pack")
    table = loader.systems()
    packs = table.loc[table["kind"] == "field pack", "unit"].tolist()
    out = {}
    for unit in packs:
        cells = [f"V{i}" for i in range(1, 417)]
        frame = loader.load(unit, columns=["time(s)", "current(A)", "SOC", "Vpack"])
        total, sample = None, None
        for start in range(0, 416, 104):   # cells in four blocks to bound memory
            block = loader.load(unit, columns=cells[start:start + 104]).drop(columns="item")
            part = block.sum(axis=1, min_count=104)
            total = part if total is None else total + part
            if start == 0:
                sample = block.iloc[:, :4].stack()
            del block
        diff = frame["Vpack"] - total
        rows = []
        for item, part in frame.groupby("item", sort=False):
            soc = part["SOC"].dropna()
            current = part["current(A)"]
            t = part["time(s)"]
            if len(soc) < 2:
                continue
            dt = t.diff()
            ok = dt.between(0, 600) & current.notna()
            ah = float((current.shift()[ok] * dt[ok]).sum() / 3600.0)
            dsoc = float(soc.iloc[-1] - soc.iloc[0])
            span = float(soc.max() - soc.min())
            agree = None
            if abs(ah) > 1 and abs(dsoc) > 0.02 * max(span, 1e-9):
                agree = bool(np.sign(ah) == np.sign(dsoc))
            rows.append({"agree": agree})
            # within-cycle: correlation between current and the SOC step
            del part
        steps = frame.groupby("item")["SOC"].diff()
        corr = float(pd.concat([frame["current(A)"], steps], axis=1).dropna().corr().iloc[0, 1])
        out[unit] = {"vpack_minus_cell_sum_V": q(diff), "soc": q(frame["SOC"]), "current_A": q(frame["current(A)"]),
                     "vpack_V": q(frame["Vpack"]), "cell_V_first_four": q(sample),
                     "cycles": int(frame["item"].nunique()), "sign_by_cycle": sign_summary(rows),
                     "corr_current_vs_soc_step": corr}
        del frame
    return {"field_packs": out}


def rise_conbat() -> dict:
    loader = fielddata._loader("rise_conbat")
    windows = loader.windows()
    ids = set(loader.installations()["id"].astype(str))
    out = {}
    for window in windows["window"]:
        try:
            frame = loader.load(window, level="module")
        except ValueError as error:
            out[window] = {"error": str(error)}
            continue
        entry = {"columns": list(frame.columns), "rows": int(len(frame))}
        if "voltage" in frame:
            entry["voltage"] = q(frame["voltage"])
        if "temperature" in frame:
            entry["temperature"] = q(frame["temperature"])
        if "metric" in frame:
            entry["metrics"] = {str(k): q(g["value"]) for k, g in frame.groupby("metric")}
        if "module_uuid" in frame:
            uuids = set(frame["module_uuid"].dropna().astype(str))
            entry["module_uuid_distinct"] = len(uuids)
            entry["module_uuid_in_module_info_ids"] = len(uuids & ids)
        out[window] = entry
    installs = loader.installations()
    first_uuid_window = pd.Timestamp("2023-12-02", tz="UTC")   # window 8 start, the first export with module_uuid
    active = installs[installs["end_date"].isna() | (installs["end_date"] >= first_uuid_window)]
    by_dates = set(active["id"].astype(str))
    observed = set()
    for window in windows["window"]:
        if "module_uuid" in out.get(window, {}).get("columns", []):
            observed |= set(loader.load(window, level="module", columns=["module_uuid"])["module_uuid"].dropna().astype(str))
    return {"windows": out, "module_info_ids": len(ids),
            "modules_with_module_uuid_rows": sorted(observed),
            "modules_installed_on_or_after_2023_12_02": sorted(by_dates),
            "same_sets": observed == by_dates}


def cao() -> dict:
    loader = fielddata._loader("cao")
    table = loader.systems()
    vehicles = table.loc[table["brand"] == "GIS", "vehicle"].tolist()
    units = [f"GIS:{v}" for v in vehicles]
    stats = {}
    for vehicle in vehicles:
        frame = loader.load("GIS", vehicle)
        numeric = frame.select_dtypes("number")
        for column in numeric.columns:
            stats.setdefault(column, []).append(numeric[column])
    return {"gis_vehicles": len(units), "columns": {c: q(pd.concat(v)) for c, v in stats.items()}}


RELEASES = {"tum_id3_2022": tum_id3_2022, "tumftm": tumftm, "shenzhen_charging": shenzhen_charging,
            "cell_to_pack": cell_to_pack, "rise_conbat": rise_conbat, "cao": cao}


def main(argv: list[str]) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for name in argv or list(RELEASES):
        start = time.perf_counter()
        result = RELEASES[name]()
        result["seconds"] = round(time.perf_counter() - start, 1)
        path = OUT / f"{name}.json"
        path.write_text(json.dumps(result, indent=1, default=str) + "\n", encoding="utf-8", newline="\n")
        print(f"{name}: written {path.relative_to(ROOT)} in {result['seconds']} s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
