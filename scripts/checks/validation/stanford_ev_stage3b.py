"""stanford_ev data-card validation (stage 3b): what `scripts/facts/data_cards.py` could not measure.

Why: `fielddata.standard("stanford_ev", "EV1")` tries to outer-join every signal of every one of the 5,416 field
sessions (each at its own sampling rate) into one frame before returning, which raised
``MemoryError: Unable to allocate 9.84 GiB for an array with shape (1320549781,) and data type int64`` (recorded in
`fielddata/package_facts.csv`, data_card_* rows, basis "open"). This script instead reads the raw loader
(`fielddata.loaders.stanford_ev.load`) one session's `.mat` file at a time -- six named signals in a single
`scipy.io.loadmat` call per file, the session's arrays discarded before the next file opens -- and keeps only
running totals (SHIP.md "Long computations: write results incrementally ... Memory: one unit at a time for very
large releases (stanford_ev ...)"), never holding more than one session's data in memory.

What it does, on raw values (no cleaning) read through the loader:
  1. one row per session: rows and non-null counts per signal (I_pack_bms, V_pack_bms, SOC_pack_bms, V_cell_bms,
     T_module_bms, T_pack_bms), cell-voltage and module-temperature channel counts actually populated, SOC
     min/max and out-of-range count, current sign agreement against the SOC (or pack-voltage) step, and the
     session's own median/p10/p90 time step per signal (seconds, from each signal's own `t`).
  2. appends each session's row to reports/checks/validation/stanford_ev_stage3b_sessions.csv as it finishes
     (skips sessions already in that file, so the run can be stopped and resumed).
  3. once every session is in the cache, aggregates across all sessions into
     reports/checks/validation/stanford_ev_stage3b.csv (one summary row) and .md (plain-language summary).

Reads: the release's field-session .mat files through fielddata.loaders.stanford_ev (local files, no re-download).
Writes: reports/checks/validation/stanford_ev_stage3b_sessions.csv, stanford_ev_stage3b.csv, stanford_ev_stage3b.md.

Run (resumable; re-running skips sessions already in the per-session cache):
    python scripts/checks/validation/stanford_ev_stage3b.py
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fielddata.loaders import stanford_ev as se  # noqa: E402
from fielddata.loaders._base import directory  # noqa: E402

OUT = ROOT / "reports" / "checks" / "validation"
SESSIONS_CSV = OUT / "stanford_ev_stage3b_sessions.csv"
SIGNALS = ["I_pack_bms", "V_pack_bms", "SOC_pack_bms", "V_cell_bms", "T_module_bms", "T_pack_bms"]
FIELDS = ["session", "kind", "start", "rows_pack_ref", "current_rows", "current_nonzero", "voltage_rows",
          "soc_rows", "soc_out_of_range", "soc_min", "soc_max", "cell_channels", "cell_rows_any", "module_temp_channels",
          "module_temp_rows_any", "pack_temp_rows", "sign_pairs", "sign_agree", "dt_pack_median_s", "dt_cell_median_s",
          "dt_module_temp_median_s", "dt_pack_temp_median_s", "duration_s", "error"]


def _one_session(name: str, path) -> dict:
    content = se._loadmat(path, SIGNALS)
    frames = {}
    for sig in SIGNALS:
        struct = content.get(sig)
        frames[sig] = se._signal_frame(struct, sig) if struct is not None else pd.DataFrame(columns=["t", sig])

    row = {"session": name}
    I = frames["I_pack_bms"].get("I_pack_bms")
    V = frames["V_pack_bms"].get("V_pack_bms")
    soc = frames["SOC_pack_bms"].get("SOC_pack_bms")
    row["rows_pack_ref"] = int(len(frames["V_pack_bms"]))
    row["current_rows"] = int(I.notna().sum()) if I is not None else 0
    row["current_nonzero"] = int((I.notna() & I.ne(0)).sum()) if I is not None else 0
    row["voltage_rows"] = int(V.notna().sum()) if V is not None else 0
    if soc is not None:
        bad = soc.notna() & ((soc < 0) | (soc > 100))
        ok = soc.where(~bad)
        row["soc_rows"] = int(soc.notna().sum())
        row["soc_out_of_range"] = int(bad.sum())
        row["soc_min"] = float(ok.min()) if ok.notna().any() else np.nan
        row["soc_max"] = float(ok.max()) if ok.notna().any() else np.nan
    else:
        row["soc_rows"] = row["soc_out_of_range"] = 0
        row["soc_min"] = row["soc_max"] = np.nan

    cell_cols = [c for c in frames["V_cell_bms"].columns if c.startswith("V_cell_bms")]
    cell = frames["V_cell_bms"][cell_cols] if cell_cols else pd.DataFrame()
    row["cell_channels"] = int((cell.notna().any(axis=0)).sum()) if len(cell_cols) else 0
    row["cell_rows_any"] = int(cell.notna().any(axis=1).sum()) if len(cell_cols) else 0

    temp_cols = [c for c in frames["T_module_bms"].columns if c.startswith("T_module_bms")]
    temp = frames["T_module_bms"][temp_cols] if temp_cols else pd.DataFrame()
    row["module_temp_channels"] = int((temp.notna().any(axis=0)).sum()) if len(temp_cols) else 0
    row["module_temp_rows_any"] = int(temp.notna().any(axis=1).sum()) if len(temp_cols) else 0
    ptemp = frames["T_pack_bms"].get("T_pack_bms")
    row["pack_temp_rows"] = int(ptemp.notna().sum()) if ptemp is not None else 0

    # sign check: current against the step in SOC, else pack voltage (mirrors scripts/facts/data_cards.py::Unit.add)
    pairs = agree = 0
    if I is not None and I.notna().any():
        a = I.abs()
        thr = max(0.5, 0.01 * float(np.nanpercentile(a.dropna(), 99))) if a.notna().any() else 0.5
        ref = soc if (soc is not None and soc.notna().sum() > 2) else V
        if ref is not None and len(ref) == len(I):
            dr = ref.ffill().diff().shift(-1)
            m = (a > thr) & dr.notna() & dr.ne(0)
            pairs = int(m.sum())
            agree = int((np.sign(I[m]) == np.sign(dr[m])).sum())
    row["sign_pairs"], row["sign_agree"] = pairs, agree

    def med_dt(sig):
        t = frames[sig]["t"].to_numpy(dtype=float) if "t" in frames[sig] else np.array([])
        d = np.diff(t)
        d = d[np.isfinite(d) & (d > 0)]
        return float(np.median(d)) if len(d) else np.nan

    row["dt_pack_median_s"] = med_dt("V_pack_bms")
    row["dt_cell_median_s"] = med_dt("V_cell_bms")
    row["dt_module_temp_median_s"] = med_dt("T_module_bms")
    row["dt_pack_temp_median_s"] = med_dt("T_pack_bms")
    t_pack = frames["V_pack_bms"]["t"].to_numpy(dtype=float) if "t" in frames["V_pack_bms"] else np.array([])
    row["duration_s"] = float(np.nanmax(t_pack) - np.nanmin(t_pack)) if len(t_pack) else np.nan
    return row


def measure_sessions() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    done = set()
    if SESSIONS_CSV.exists():
        done = set(pd.read_csv(SESSIONS_CSV)["session"].astype(str))
    s = se.sessions()
    new = 0
    with SESSIONS_CSV.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        if handle.tell() == 0:
            writer.writeheader()
        for i, r in s.iterrows():
            name = r["session"]
            if name in done:
                continue
            path = directory("stanford_ev") / r["file"]
            try:
                row = _one_session(name, path)
                row["error"] = ""
            except Exception as err:  # noqa: BLE001  (recorded, not hidden; one odd session must not stop the run)
                row = {"session": name, "error": f"{type(err).__name__}: {str(err)[:200]}"}
            row["kind"] = r["kind"]
            row["start"] = r["start"]
            writer.writerow({k: row.get(k, "") for k in FIELDS})
            handle.flush()
            new += 1
            if new % 250 == 0:
                print(f"stanford_ev stage3b: {new} new sessions measured ({i + 1} of {len(s)})", flush=True)
    print(f"stanford_ev stage3b: done, {new} new sessions measured, {len(done) + new} of {len(s)} in the cache", flush=True)


def summarize() -> None:
    m = pd.read_csv(SESSIONS_CSV, keep_default_na=True)
    errors = m[m["error"].fillna("").astype(str).ne("")]
    m = m[m["error"].fillna("").astype(str).eq("")].copy()
    rows_pack = int(m["rows_pack_ref"].sum())
    cur_rows, cur_nz = int(m["current_rows"].sum()), int(m["current_nonzero"].sum())
    volt_rows = int(m["voltage_rows"].sum())
    soc_rows, soc_bad = int(m["soc_rows"].sum()), int(m["soc_out_of_range"].sum())
    cell_ch = int(m["cell_channels"].mode().iloc[0])
    cell_rows = int(m["cell_rows_any"].sum())
    mod_ch = int(m["module_temp_channels"].mode().iloc[0])
    mod_rows = int(m["module_temp_rows_any"].sum())
    pack_temp_rows = int(m["pack_temp_rows"].sum())
    pairs, agree = int(m["sign_pairs"].sum()), int(m["sign_agree"].sum())
    share = agree / pairs if pairs else float("nan")

    def q(col, p):
        v = m[col].dropna()
        return round(float(np.percentile(v, p)), 4) if len(v) else ""

    summary = {
        "sessions": len(m), "charging_sessions": int((m["kind"] == "Charging").sum()), "driving_sessions": int((m["kind"] == "Driving").sum()),
        "rows_pack_signal_total": rows_pack, "current_rows": cur_rows, "current_filled_pct": round(100 * cur_rows / rows_pack, 1) if rows_pack else "",
        "current_nonzero_pct": round(100 * cur_nz / rows_pack, 1) if rows_pack else "",
        "voltage_rows": volt_rows, "voltage_filled_pct": round(100 * volt_rows / rows_pack, 1) if rows_pack else "",
        "soc_rows": soc_rows, "soc_filled_pct": round(100 * soc_rows / rows_pack, 1) if rows_pack else "", "soc_out_of_range": soc_bad,
        "soc_min_median": round(float(m["soc_min"].median()), 1), "soc_max_median": round(float(m["soc_max"].median()), 1),
        "cell_voltage_channels_mode": cell_ch, "cell_voltage_channels_min": int(m["cell_channels"].min()), "cell_voltage_channels_max": int(m["cell_channels"].max()),
        "cell_rows_any": cell_rows, "module_temp_channels_mode": mod_ch, "module_temp_rows_any": mod_rows, "pack_temp_rows": pack_temp_rows,
        "sign_pairs": pairs, "sign_agree": agree, "sign_agree_share": round(share, 3) if pairs else "",
        "dt_pack_median_s": round(float(m["dt_pack_median_s"].median()), 4), "dt_pack_p10_s": q("dt_pack_median_s", 10), "dt_pack_p90_s": q("dt_pack_median_s", 90),
        "dt_cell_median_s": round(float(m["dt_cell_median_s"].median()), 4),
        "dt_module_temp_median_s": round(float(m["dt_module_temp_median_s"].median()), 4),
        "dt_pack_temp_median_s": round(float(m["dt_pack_temp_median_s"].median()), 4),
        "session_rows_median": int(m["rows_pack_ref"].median()), "session_rows_min": int(m["rows_pack_ref"].min()), "session_rows_max": int(m["rows_pack_ref"].max()),
        "session_hours_median": round(float((m["duration_s"] / 3600).median()), 3),
        "session_hours_min": round(float((m["duration_s"] / 3600).min()), 3), "session_hours_max": round(float((m["duration_s"] / 3600).max()), 3),
        "total_pack_signal_hours": round(float(m["duration_s"].sum() / 3600), 1),
        "sessions_with_load_errors": len(errors),
    }
    pd.DataFrame([summary]).to_csv(OUT / "stanford_ev_stage3b.csv", index=False, lineterminator="\n")
    if len(errors):
        errors.to_csv(OUT / "stanford_ev_stage3b_errors.csv", index=False, lineterminator="\n")

    lines = ["# stanford_ev stage 3b: data-card fields measured one session at a time", "",
             "Made by `scripts/checks/validation/stanford_ev_stage3b.py`, reading every field session once, raw values "
             "(no cleaning). Replaces the `MemoryError` rows in `fielddata/package_facts.csv` (data_card_* fields, basis "
             "\"open\") for this release's one unit (EV1).", "",
             f"Sessions: {summary['sessions']} ({summary['charging_sessions']} charging, {summary['driving_sessions']} driving).",
             f"Pack-signal rows (V_pack_bms, the session's own row count): {summary['rows_pack_signal_total']:,}.",
             f"Pack current: {summary['current_rows']:,} rows filled ({summary['current_filled_pct']}%), "
             f"{summary['current_nonzero_pct']}% nonzero.",
             f"Pack voltage: {summary['voltage_rows']:,} rows filled ({summary['voltage_filled_pct']}%).",
             f"SOC: {summary['soc_rows']:,} rows filled ({summary['soc_filled_pct']}%), {summary['soc_out_of_range']} rows "
             f"outside 0-100%, median per-session minimum {summary['soc_min_median']}%, maximum {summary['soc_max_median']}%.",
             f"Cell-voltage channels: {summary['cell_voltage_channels_mode']} in nearly every session (range "
             f"{summary['cell_voltage_channels_min']} to {summary['cell_voltage_channels_max']}), {summary['cell_rows_any']:,} "
             "rows with at least one channel filled.",
             f"Module-temperature channels: {summary['module_temp_channels_mode']}, {summary['module_temp_rows_any']:,} rows "
             f"with at least one channel filled; pack-temperature rows {summary['pack_temp_rows']:,}.",
             f"Current-sign check (against the SOC or, where SOC is unusable, the pack-voltage step, as in "
             f"scripts/facts/data_cards.py Unit.add): {summary['sign_agree']:,} of {summary['sign_pairs']:,} steps agree "
             f"with charge positive ({summary['sign_agree_share']}).",
             f"Sampling interval, session-median seconds: pack current/voltage/SOC {summary['dt_pack_median_s']} "
             f"(p10 {summary['dt_pack_p10_s']}, p90 {summary['dt_pack_p90_s']}), cell voltages {summary['dt_cell_median_s']}, "
             f"module temperatures {summary['dt_module_temp_median_s']}, pack temperature {summary['dt_pack_temp_median_s']}.",
             f"Record length per session: {summary['session_rows_median']} rows median ({summary['session_rows_min']} to "
             f"{summary['session_rows_max']}), {summary['session_hours_median']} h median ({summary['session_hours_min']} to "
             f"{summary['session_hours_max']} h); {summary['total_pack_signal_hours']:,} h summed over all sessions.",
             "Timestamps: absolute, built from the session file name (start) plus each signal's own `t` (seconds from "
             "that start); no single released column carries a per-row calendar timestamp (fielddata/loaders/stanford_ev_SCHEMA.md).",
             f"Sessions that raised an error while loading (excluded from the totals above, recorded in "
             f"stanford_ev_stage3b_errors.csv): {summary['sessions_with_load_errors']} of {summary['sessions'] + summary['sessions_with_load_errors']}."]
    (OUT / "stanford_ev_stage3b.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(lines))


if __name__ == "__main__":
    measure_sessions()
    summarize()
