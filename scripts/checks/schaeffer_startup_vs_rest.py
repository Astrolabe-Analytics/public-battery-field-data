"""Schaeffer: are low cell readings concentrated in start-up windows, or just as common elsewhere?

What it does: for each of the 28 Schaeffer systems, reads the verified copy (same reader and windows as
schaeffer_startup_readings.py: first 3 samples of the log, first 3 samples after each gap over 1 h, first 5 minutes
of each charge at 2 A or more) and, per cell, counts readings more than 1 V below the median of the eight cells,
inside the start-up windows and outside them. If a cell's low readings are much more frequent inside the windows
than outside, they look like start-up artefacts. If the cell is low as often (or more) outside, it is real
behaviour of that cell or channel. Raw values, no cleaning.
Reads: the verified Schaeffer copies through fielddata.processed.iter_load.
Writes: reports/checks/schaeffer_startup_vs_rest.csv (one row per system and cell with any low reading) and .json.
Rerun: python ../battery-field-analysis/scripts/raw_read_lock.py run <task> -- python scripts/checks/schaeffer_startup_vs_rest.py
"""
import csv
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from schaeffer_startup_readings import CHARGE_A, CHARGE_S, GAP_S, LOG_SAMPLES, LOW_V, read  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def startup_mask(t, cur):
    n = len(t)
    mask = np.zeros(n, bool)
    mask[:LOG_SAMPLES] = True
    for g in np.flatnonzero(np.diff(t) > GAP_S) + 1:
        mask[g:g + LOG_SAMPLES] = True
    charge = cur >= CHARGE_A
    for a in np.flatnonzero(charge & ~np.r_[False, charge[:-1]]):
        b = a
        while b < n and charge[b] and t[b] - t[a] < CHARGE_S:
            b += 1
        mask[a:b] = True
    return mask


def main():
    rows = []
    for system in range(1, 29):
        t, cur, v = read(system)
        inside = startup_mask(t, cur)
        med = np.nanmedian(v, axis=1)
        low = v < (med[:, None] - LOW_V)
        n_in, n_out = int(inside.sum()), int((~inside).sum())
        for k in range(8):
            li, lo = int((low[:, k] & inside).sum()), int((low[:, k] & ~inside).sum())
            if li + lo == 0:
                continue
            rate_in, rate_out = li / n_in if n_in else 0.0, lo / n_out if n_out else 0.0
            rows.append({"system": system, "cell": k + 1, "samples_inside": n_in, "samples_outside": n_out,
                         "low_inside": li, "low_outside": lo, "zero_outside": int((low[:, k] & ~inside & (v[:, k] == 0)).sum()),
                         "rate_inside": f"{rate_in:.3g}", "rate_outside": f"{rate_out:.3g}",
                         "ratio_inside_to_outside": "inf" if rate_out == 0 else f"{rate_in / rate_out:.3g}",
                         "share_of_low_inside": f"{li / (li + lo):.3g}"})
        print(f"system {system}: {len(t):,} rows, {n_in:,} start-up samples, cells with low readings "
              f"{[r['cell'] for r in rows if r['system'] == system]}")
    out = ROOT / "reports" / "checks" / "schaeffer_startup_vs_rest"
    with open(out.with_suffix(".csv"), "w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader(); writer.writerows(rows)
    inside_cells = [r for r in rows if r["low_inside"] > 0]
    out.with_suffix(".json").write_text(json.dumps({
        "basis": "raw values from the verified copies; low = more than 1 V below the median of the eight cells",
        "cells_with_any_low": len(rows), "cells_low_inside_windows": len(inside_cells),
        "cells_low_inside_only": [f"{r['system']}:{r['cell']}" for r in inside_cells if r["low_outside"] == 0],
        "rows": rows}, indent=1) + "\n", newline="\n")
    for r in inside_cells:
        print({k: r[k] for k in ("system", "cell", "low_inside", "low_outside", "zero_outside", "ratio_inside_to_outside", "share_of_low_inside")})


if __name__ == "__main__":
    main()
