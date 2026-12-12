"""Pb1:bsc: are voltage_bat_V_bsc and voltage_inv_V_bsc measured at the same point?

What it does: streams voltage_bat_V_bsc, voltage_inv_V_bsc and current_A_bsc (raw, publisher sign: discharge
positive) from the Parquet copy of m5bat-pbacid Pb1:bsc, computes d = voltage_bat - voltage_inv for every row with
all three finite and both voltages above 400 V (rows where only the inverter side is low are counted apart), and summarises d at rest (|I| < 1 A) and under load by current bin (count, mean, median from a
5 mV histogram (range +-20 V)). It fits d against current by least squares over all such rows and, as a robust check, through the
bin medians. If d grows with current, the two voltages are at different points with a cable between them.
The copy's marker was fully verified against the original on 2026-12-05, but its loader fingerprint has changed
since (code moves, no value change expected), so the script also compares one year (2025) of the three columns with
the original archive read through the package loader (row count, sums and sums of squares must be equal).
Reads: the Pb1:bsc Parquet copy through fielddata.processed.iter_load (time and three columns) and the original archive's BSC 2025 member.
Writes: reports/checks/pb1_bsc_voltage_point.json and .md.
Rerun: python ../battery-field-analysis/scripts/raw_read_lock.py run <task> -- python scripts/checks/pb1_bsc_voltage_point.py
"""
import json
from pathlib import Path

import numpy as np

from fielddata import processed
from fielddata.loaders import m5bat_pbacid

ROOT = Path(__file__).resolve().parents[2]
COLS = ["source__voltage_bat_V_bsc", "source__voltage_inv_V_bsc", "source__current_A_bsc"]
RAW = ["voltage_bat_V_bsc", "voltage_inv_V_bsc", "current_A_bsc"]
EDGES = [-np.inf, -400, -200, -100, -50, -10, -1, 1, 10, 50, 100, 200, 400, np.inf]
STEP = 0.005
H = np.arange(-20.0, 20.0 + STEP / 2, STEP)  # 5 mV bins for d, with under/overflow counted separately
LEVEL = 400.0  # V: a 300-cell lead-acid string reads far above this; below it a channel is not reading the battery
VBINS = np.arange(0.0, 401.0, 1.0)


def year_stats(frame_cols):
    out = {}
    for name, v in frame_cols.items():
        v = np.asarray(v, dtype="float64")
        f = np.isfinite(v)
        out[name] = [int(f.sum()), float(v[f].sum()), float((v[f] ** 2).sum())]
    return out


def add_stats(total, new):
    for k, (n, s, q) in new.items():
        t = total.setdefault(k, [0, 0.0, 0.0])
        t[0] += n; t[1] += s; t[2] += q


def ols(n, si, sd, sii, sid):
    slope = (n * sid - si * sd) / (n * sii - si * si)
    return slope, (sd - slope * si) / n


def main():
    unit = "Pb1:bsc"
    manifest = processed._read_manifest("m5bat-pbacid", unit)
    nb = len(EDGES) - 1
    count = np.zeros(nb, np.int64); dsum = np.zeros(nb); isum = np.zeros(nb)
    hist = np.zeros((nb, len(H) + 1), np.int64)
    sums = {"all": np.zeros(5), "load10": np.zeros(5)}
    years = {}
    low_inv = {"rows": 0, "rest_rows": 0, "inv_hist": np.zeros(len(VBINS) + 1, np.int64)}
    rows = nonfinite = other = 0
    copy2025 = {}
    for frame in processed.iter_load("m5bat-pbacid", unit, manifest=manifest, columns=["time"] + COLS,
                                     chunksize=2_000_000):
        vb, vi, cur = (frame[c].to_numpy(dtype="float64", na_value=np.nan) for c in COLS)
        year = frame["time"].dt.year.to_numpy()
        rows += len(vb)
        in2025 = year == 2025
        if in2025.any():
            add_stats(copy2025, year_stats(dict(zip(RAW, (vb[in2025], vi[in2025], cur[in2025])))))
        ok = np.isfinite(vb) & np.isfinite(vi) & np.isfinite(cur)
        nonfinite += int((~ok).sum())
        both = ok & (vb > LEVEL) & (vi > LEVEL)
        low = ok & (vb > LEVEL) & (vi <= LEVEL)
        other += int((ok & ~both & ~low).sum())
        low_inv["rows"] += int(low.sum()); low_inv["rest_rows"] += int((low & (np.abs(cur) < 1)).sum())
        np.add.at(low_inv["inv_hist"], np.clip(np.searchsorted(VBINS, vi[low]), 0, len(VBINS)), 1)
        d, i = vb[both] - vi[both], cur[both]
        acc = np.array([len(d), i.sum(), d.sum(), (i * i).sum(), (i * d).sum()])
        sums["all"] += acc
        m = np.abs(i) >= 10
        sums["load10"] += np.array([m.sum(), i[m].sum(), d[m].sum(), (i[m] ** 2).sum(), (i[m] * d[m]).sum()])
        yb = year[both]
        for y in np.unique(yb):
            s = m & (yb == y)
            years[str(y)] = years.get(str(y), np.zeros(5)) + np.array([s.sum(), i[s].sum(), d[s].sum(), (i[s] ** 2).sum(), (i[s] * d[s]).sum()])
        b = np.searchsorted(EDGES, i, side="right") - 1
        np.add.at(count, b, 1); np.add.at(dsum, b, d); np.add.at(isum, b, i)
        np.add.at(hist, (b, np.clip(np.searchsorted(H, d), 0, len(H))), 1)
    print(f"copy read: {rows:,} rows")
    orig2025 = {}
    for frame in m5bat_pbacid.iter_load(source="bsc", years=[2025], columns=RAW, chunksize=2_000_000):
        add_stats(orig2025, year_stats({c: frame[c].to_numpy() for c in RAW}))
    spot = {c: {"copy": copy2025[c], "original": orig2025[c],
                "equal": copy2025[c][0] == orig2025[c][0]
                and all(abs(a - b) <= 1e-9 * max(1.0, abs(b)) for a, b in zip(copy2025[c][1:], orig2025[c][1:]))}
            for c in RAW}
    bins = []
    for k in range(nb):
        if count[k] == 0:
            continue
        cum = np.cumsum(hist[k]); idx = int(np.searchsorted(cum, (count[k] + 1) / 2))
        median = None if idx in (0, len(H)) else round(float(H[idx - 1] + STEP / 2), 3)
        bins.append({"current_bin_A": f"[{EDGES[k]}, {EDGES[k + 1]})", "rows": int(count[k]),
                     "mean_current_A": round(float(isum[k] / count[k]), 2), "mean_d_V": round(float(dsum[k] / count[k]), 3),
                     "median_d_V": median, "share_beyond_20V": round(float((hist[k][0] + hist[k][-1]) / count[k]), 6)})
    loaded = [b for b in bins if b["median_d_V"] is not None and abs(b["mean_current_A"]) >= 10]
    x = np.array([b["mean_current_A"] for b in loaded]); yv = np.array([b["median_d_V"] for b in loaded])
    med_slope, med_icpt = (float(v) for v in np.polyfit(x, yv, 1))
    s_all, c_all = ols(*sums["all"]); s_load, c_load = ols(*sums["load10"])
    per_year = {y: dict(zip(("slope_mOhm", "intercept_V"), (round(v * f, 3) for v, f in zip(ols(*a), (1000, 1)))))
                | {"rows": int(a[0])} for y, a in sorted(years.items()) if a[0] > 1000}
    cum = np.cumsum(low_inv["inv_hist"]); idx = int(np.searchsorted(cum, (cum[-1] + 1) / 2))
    result = {"unit": "m5bat-pbacid Pb1:bsc", "basis": "raw values from the Parquet copy, publisher sign (discharge positive)",
              "copy_rows": rows, "rows_with_a_nonfinite_value": nonfinite,
              "battery_level_V": LEVEL,
              "rows_both_voltages_above_level": int(sums["all"][0]),
              "rows_bat_above_inv_at_or_below_level": low_inv["rows"],
              "of_which_at_rest": low_inv["rest_rows"],
              "median_inv_V_when_low": None if idx >= len(VBINS) else float(VBINS[max(idx - 1, 0)]),
              "rows_other": other,
              "d_definition": "voltage_bat_V_bsc - voltage_inv_V_bsc (V), rows with both voltages above the level",
              "ols_all_currents": {"slope_mOhm": round(s_all * 1000, 3), "intercept_V": round(c_all, 3)},
              "ols_abs_current_ge_10A": {"slope_mOhm": round(s_load * 1000, 3), "intercept_V": round(c_load, 3)},
              "bin_median_fit_abs_current_ge_10A": {"slope_mOhm": round(med_slope * 1000, 3), "intercept_V": round(med_icpt, 3)},
              "per_year_ols_abs_current_ge_10A": per_year,
              "bins": bins, "spot_check_2025": spot,
              "copy_marker_note": "Copy fully verified against the original on 2026-12-05; loader fingerprint changed since, so 2025 was re-compared."}
    out = ROOT / "reports" / "checks" / "pb1_bsc_voltage_point.json"
    out.write_text(json.dumps(result, indent=1) + "\n", newline="\n")
    print(json.dumps({k: v for k, v in result.items() if k not in ("bins", "spot_check_2025")}, indent=1))
    for b in bins:
        print(b)
    print({c: s["equal"] for c, s in spot.items()})


if __name__ == "__main__":
    main()
