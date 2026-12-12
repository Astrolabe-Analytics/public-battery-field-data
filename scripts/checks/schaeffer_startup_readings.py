"""Schaeffer start-up readings: are cells about 3 V low at log starts, restarts or charge starts?

What it does: for each of the 28 Schaeffer systems (one released log file each, field_data/data_sys_<n>.csv),
reads time, pack_current and cell_v_001 to cell_v_008 from the verified Parquet copy (raw values, no cleaning),
sorts stably by time and checks three kinds of start-up window, using the fault engine's F5 start-up definition
(battery-field-analysis engine/rules/full_cell.py startup_keep, written out here):
  1. the first 3 samples of the log;
  2. the first 3 samples after each restart, a time gap over 1 h;
  3. the first 5 minutes of each charge (charge = current at or above 2 A, Schaeffer current is charge positive;
     a charge starts at a charge sample whose previous sample is not charge).
A cell reading in a window counts as low when it is more than 1 V below the median of the eight cells at that
sample. Exact zero readings are counted separately (the loader's clean=True masks them as invalid).
Reads: the verified Schaeffer copies through fielddata.processed.iter_load (10 columns).
Writes: reports/checks/schaeffer_startup_readings.json and .csv (one row per system).
Rerun: python ../battery-field-analysis/scripts/raw_read_lock.py run <task> -- python scripts/checks/schaeffer_startup_readings.py
"""
import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd

from fielddata import processed

ROOT = Path(__file__).resolve().parents[2]
CELLS = [f"cell_v_{k:03d}" for k in range(1, 9)]
LOG_SAMPLES, GAP_S, CHARGE_S, CHARGE_A, LOW_V = 3, 3600.0, 300.0, 2.0, 1.0


def read(system):
    frame = pd.concat(processed.iter_load("schaeffer", str(system), columns=["time", "pack_current"] + CELLS,
                                          chunksize=2_000_000), ignore_index=True)
    t = frame["time"].to_numpy().astype("datetime64[ns]").astype("int64") / 1e9
    i = frame["pack_current"].to_numpy(dtype="float64")
    v = frame[CELLS].to_numpy(dtype="float32")
    o = np.argsort(t, kind="stable")
    return t[o], i[o], v[o]


def main():
    rows, totals = [], {"systems": 0, "logs": 0, "restarts": 0, "charges": 0}
    hits = {"log_start": [], "restart": [], "charge_start": []}
    for system in range(1, 29):
        t, cur, v = read(system)
        n = len(t)
        gaps = np.flatnonzero(np.diff(t) > GAP_S) + 1
        charge = cur >= CHARGE_A
        starts = np.flatnonzero(charge & ~np.r_[False, charge[:-1]])
        windows = {"log_start": [np.arange(min(LOG_SAMPLES, n))],
                   "restart": [np.arange(g, min(g + LOG_SAMPLES, n)) for g in gaps], "charge_start": []}
        for a in starts:
            b = a
            while b < n and charge[b] and t[b] - t[a] < CHARGE_S:
                b += 1
            windows["charge_start"].append(np.arange(a, b))
        row = {"system": system, "rows": n, "restarts": len(gaps), "charges": len(starts)}
        for kind, idx_list in windows.items():
            idx = np.concatenate(idx_list) if idx_list else np.array([], int)
            if len(idx):
                block = v[idx]
                med = np.nanmedian(block, axis=1)
                low = block < (med[:, None] - LOW_V)
                zero = low & (block == 0)
            else:
                low = zero = np.zeros((0, 8), bool)
            row[f"{kind}_low_readings"] = int(low.sum())
            row[f"{kind}_low_zero_readings"] = int(zero.sum())
            row[f"{kind}_low_cells"] = ";".join(str(k + 1) for k in range(8) if low[:, k].any())
            n_win = sum(1 for w in idx_list if len(w) and (v[w] < (np.nanmedian(v[w], axis=1)[:, None] - LOW_V)).any())
            row[f"{kind}_windows_with_low"] = n_win
            if low.any():
                drops = (med[:, None] - block)[low]
                hits[kind].append({"system": system, "windows": n_win, "readings": int(low.sum()),
                                   "zero_readings": int(zero.sum()), "cells": row[f"{kind}_low_cells"],
                                   "drop_V_min_max": [round(float(drops.min()), 3), round(float(drops.max()), 3)]})
        totals["systems"] += 1; totals["logs"] += 1
        totals["restarts"] += len(gaps); totals["charges"] += len(starts)
        rows.append(row)
        print(f"system {system}: {n:,} rows, {len(gaps)} restarts, {len(starts)} charges, low "
              f"{row['log_start_low_readings']}/{row['restart_low_readings']}/{row['charge_start_low_readings']}")
    result = {"basis": "raw values from the verified copies, stably sorted by time",
              "definition": "F5 start-up windows (first 3 samples of the log, first 3 samples after each gap over 1 h, "
                            "first 5 minutes of each charge at or above 2 A); low = more than 1 V below the median of "
                            "the eight cells at that sample",
              "totals": totals, "hits": hits}
    out = ROOT / "reports" / "checks" / "schaeffer_startup_readings"
    out.with_suffix(".json").write_text(json.dumps(result, indent=1) + "\n", newline="\n")
    with open(out.with_suffix(".csv"), "w", newline="\n") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader(); writer.writerows(rows)
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
