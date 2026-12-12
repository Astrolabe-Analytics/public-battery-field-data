"""Data-card validation measurements for Cao DTI and QAS, from the cached standard-view units.

Reads: verified Cao standard-view copies through fielddata.processed, raw values, clean=False.
Writes: reports/checks/validation/cao_validation_units.csv (one row per unit) and cao_validation_summary.csv (one row per
brand and measure). Nothing is downloaded and no value is cleaned. A unit already in the units file is skipped.

Run: python scripts/checks/validation/cao_validation.py
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path
from urllib.parse import unquote

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from fielddata import processed  # noqa: E402
OUT = ROOT / "reports" / "checks" / "validation"
UNITS = OUT / "cao_validation_units.csv"
SUMMARY = OUT / "cao_validation_summary.csv"
BLOCK = 60  # rows per block for the SOC-versus-current integral
CURRENT_LIMIT = 900.0  # |current| at or above this holds the placeholder stretches (cao_SCHEMA.md, Loader cleaning option)
CODE_CAPACITY_AH = 23.0  # the capacity written into the authors' SOC update, Function_.py line 65


def unit_row(unit: str) -> dict:
    manifest = processed.ready_manifest("cao", unit)
    cells = [n for n in manifest["parts"][0]["columns"] if n.startswith("cell_v_")]
    d = pd.concat(processed.iter_load("cao", unit, manifest=manifest,
                                    columns=["pack_current", "soc", "temperature"] + cells), ignore_index=True)
    return measure(unit, d, cells)


def measure(unit: str, d: pd.DataFrame, cells: list[str]) -> dict:
    cur, soc, temp = (d[c].to_numpy(float) for c in ("pack_current", "soc", "temperature"))
    v = d[cells].to_numpy(float)
    ok = (np.abs(cur) < CURRENT_LIMIT) & (soc >= 0) & (soc <= 100)
    n = len(d)
    row = {"unit": unit, "brand": unit.split(":")[0], "rows": n, "cell_channels": len(cells)}
    row.update(cur_nonzero=int((cur != 0).sum()), cur_min=np.nanmin(cur), cur_max=np.nanmax(cur),
               cur_ge900=int((np.abs(cur) >= CURRENT_LIMIT).sum()), cur_null=int(np.isnan(cur).sum()),
               cur_at_sentinel=int(np.isin(np.abs(cur), [1004.8, 1000.0, 999.0]).sum()),
               soc_min=np.nanmin(soc), soc_max=np.nanmax(soc), soc_out_0_100=int(((soc < 0) | (soc > 100)).sum()),
               soc_null=int(np.isnan(soc).sum()), temp_min=np.nanmin(temp), temp_max=np.nanmax(temp),
               temp_out_m40_150=int(((temp < -40) | (temp > 150)).sum()), temp_null=int(np.isnan(temp).sum()),
               v_min=np.nanmin(v), v_p50=float(np.nanmedian(v[:: max(1, n // 2000)])), v_max=np.nanmax(v),
               v_le0=int((v <= 0).sum()), v_null=int(np.isnan(v).sum()), v_gt5=int((v > 5).sum()))
    ds = np.diff(soc[ok])
    nz = np.abs(ds[ds != 0])
    row["soc_step_min"] = float(nz.min()) if len(nz) else np.nan
    same = (np.diff(cur) == 0) & (np.diff(soc) == 0) & (np.diff(temp) == 0) & (np.diff(v[:, 0]) == 0)
    row["repeat_row_share"] = float(same.mean()) if n > 1 else np.nan
    # SOC change against the charge-positive current summed over blocks of BLOCK valid consecutive rows
    s = {"chg_I": 0.0, "chg_dsoc": 0.0, "dis_I": 0.0, "dis_dsoc": 0.0, "agree": 0, "disagree": 0}
    for b in range(n // BLOCK):
        a, e = b * BLOCK, (b + 1) * BLOCK
        if not ok[a:e].all():
            continue
        dsoc = soc[e - 1] - soc[a]
        si = cur[a:e - 1].sum()
        if dsoc == 0 or si == 0:
            continue
        if np.sign(dsoc) == np.sign(si):
            s["agree"] += 1
            k = "chg" if dsoc > 0 else "dis"
            s[k + "_I"] += abs(si)
            s[k + "_dsoc"] += abs(dsoc)
        else:
            s["disagree"] += 1
    row.update({"blocks_agree": s["agree"], "blocks_disagree": s["disagree"], "chg_sumI_A_rows": s["chg_I"], "chg_dsoc_pct": s["chg_dsoc"],
                "dis_sumI_A_rows": s["dis_I"], "dis_dsoc_pct": s["dis_dsoc"]})
    row["fingerprint"] = hashlib.md5(np.round(np.c_[cur[:100], v[:100, :5]], 3).tobytes()).hexdigest()
    return row


def capacity_ah(u: pd.DataFrame, dt: float) -> pd.Series:
    """Pack capacity that the charging blocks imply if one frame lasts dt seconds (charge-positive current, onboard SOC)."""
    ds = u.chg_dsoc_pct.where(u.chg_dsoc_pct > 0)
    return (u.chg_sumI_A_rows * dt / 3600 / (ds / 100)).dropna()


def fmt(q: pd.Series, d: int = 1) -> str:
    return f"{q.median():.{d}f} (p10 {q.quantile(.1):.{d}f}, p90 {q.quantile(.9):.{d}f}) over {len(q)} units"


def summarize(U: pd.DataFrame) -> pd.DataFrame:
    rows = []

    def put(brand, measure, value):
        rows.append({"brand": brand, "measure": measure, "value": value})
    for brand, u in U.groupby("brand"):
        put(brand, "units", len(u))
        put(brand, "cell_channels_min_max", f"{int(u.cell_channels.min())} to {int(u.cell_channels.max())}")
        put(brand, "rows_total", int(u.rows.sum()))
        put(brand, "rows_per_unit_min_median_max", f"{int(u.rows.min())} / {int(u.rows.median())} / {int(u.rows.max())}")
        put(brand, "current_min_max_A_charge_positive", f"{u.cur_min.min():.1f} to {u.cur_max.max():.1f}")
        put(brand, "rows_abs_current_ge_900A", f"{int(u.cur_ge900.sum())} in {int((u.cur_ge900 > 0).sum())} units")
        put(brand, "rows_current_at_sentinel_value", f"{int(u.cur_at_sentinel.sum())} in {int((u.cur_at_sentinel > 0).sum())} units")
        put(brand, "soc_min_max", f"{u.soc_min.min():.1f} to {u.soc_max.max():.1f}")
        put(brand, "soc_rows_outside_0_100", f"{int(u.soc_out_0_100.sum())} in {int((u.soc_out_0_100 > 0).sum())} units")
        put(brand, "soc_smallest_step_median_pct", f"{u.soc_step_min.median():.3g}")
        put(brand, "temperature_min_max_C", f"{u.temp_min.min():.1f} to {u.temp_max.max():.1f}")
        put(brand, "temperature_rows_outside_m40_150", f"{int(u.temp_out_m40_150.sum())} in {int((u.temp_out_m40_150 > 0).sum())} units")
        put(brand, "cell_voltage_min_median_max_V", f"{u.v_min.min():.3f} / {u.v_p50.median():.3f} / {u.v_max.max():.3f}")
        put(brand, "cell_voltage_values_le_0", f"{int(u.v_le0.sum())} in {int((u.v_le0 > 0).sum())} units")
        put(brand, "cell_voltage_values_gt_5V", f"{int(u.v_gt5.sum())} in {int((u.v_gt5 > 0).sum())} units")
        put(brand, "null_values_current_soc_temp_voltage", f"{int(u.cur_null.sum())}, {int(u.soc_null.sum())}, {int(u.temp_null.sum())}, {int(u.v_null.sum())}")
        a, d = int(u.blocks_agree.sum()), int(u.blocks_disagree.sum())
        put(brand, "soc_current_blocks_agree_with_charge_positive", f"{a} of {a + d} ({100 * a / (a + d):.1f}%), blocks of {BLOCK} rows")
        for dt in (1, 10, 30):
            put(brand, f"implied_pack_capacity_Ah_if_{dt}s_per_frame", fmt(capacity_ah(u, dt)))
        put(brand, f"frame_interval_s_implied_by_{CODE_CAPACITY_AH:.0f}Ah", fmt(CODE_CAPACITY_AH / capacity_ah(u, 1)))
        put(brand, "consecutive_rows_fully_repeated_share_median", f"{u.repeat_row_share.median():.3f}")
    dup = U[U.duplicated("fingerprint", keep=False)]
    put("all", "units_sharing_a_first_100_row_fingerprint", f"{len(dup)} units in {dup.fingerprint.nunique()} groups")
    return pd.DataFrame(rows)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    done = pd.read_csv(UNITS) if UNITS.exists() else pd.DataFrame()
    seen = set(done.unit) if len(done) else set()
    new = []
    directories = sorted((processed.cache_root() / "cao").glob("unit=*"))
    if not directories:
        raise FileNotFoundError("No Cao processed units are available. Build and verify copies first.")
    for directory in directories:
        unit = unquote(directory.name.split("=", 1)[1])
        if unit in seen:
            continue
        new.append(unit_row(unit))
        if len(new) % 50 == 0:
            print(f"{len(new)} units measured", flush=True)
    U = pd.concat([done, pd.DataFrame(new)], ignore_index=True)
    U.to_csv(UNITS, index=False, lineterminator="\n")
    summarize(U).to_csv(SUMMARY, index=False, lineterminator="\n")
    print(f"{len(U)} units in {UNITS.relative_to(ROOT)}; summary in {SUMMARY.relative_to(ROOT)}")


if __name__ == "__main__":
    sys.exit(main())
