"""Check Xie raw current signs and rest-to-load voltage transitions per device.

Reads released devices through the Xie loader without cleaning. Writes incremental
per-device results to reports/checks/xie_current_sign.csv and a summary beside it.
Run: python scripts/checks/xie_current_sign.py
On Windows, set LIBARCHIVE to the libarchive DLL used by the loader.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from fielddata.loaders import xie  # noqa: E402

CSV = ROOT / "reports" / "checks" / "xie_current_sign.csv"
REPORT = ROOT / "reports" / "checks" / "xie_current_sign.md"
FIELDS = ["unit", "time_unit", "current_values", "negative_values", "negative_pct", "nonzero_values",
          "negative_nonzero_pct", "legacy_candidates", "zero_time_candidates", "insufficient_cells",
          "audit_positive", "audit_positive_rise", "audit_negative", "audit_negative_fall",
          "positive_agree", "negative_agree", "ties", "classification"]


def measure(unit: str, frame: pd.DataFrame) -> dict:
    current = pd.to_numeric(frame["totalCurrent"], errors="coerce").to_numpy(dtype=float)
    finite = np.isfinite(current)
    negative = int((finite & (current < 0)).sum())
    nonzero = int((finite & (current != 0)).sum())
    cells = [c for c in frame.columns if c.startswith("batCoreVoltage")]
    voltage = frame[cells].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    time = frame.index
    agree = disagree = ties = legacy = zero_time = insufficient = 0
    audit_pos = audit_rise = audit_neg = audit_fall = 0
    audit_time = time.asi8 / 1e9
    for j in range(1, len(frame)):
        elapsed = (time[j] - time[j - 1]).total_seconds()
        if audit_time[j] - audit_time[j - 1] <= 120 and abs(current[j - 1]) <= 0.1:
            before = voltage[j - 1][voltage[j - 1] > 0]
            after = voltage[j][voltage[j] > 0]
            diff = np.median(after) - np.median(before) if len(before) and len(after) else np.nan
            if 2 < current[j] <= 50:
                audit_pos += 1
                audit_rise += int(diff > 0)
            elif -50 < current[j] <= -2:
                audit_neg += 1
                audit_fall += int(diff < 0)
        if not (elapsed <= 120 and abs(current[j - 1]) <= 0.1 and 2 < abs(current[j]) <= 50):
            continue
        legacy += 1
        if elapsed <= 0:
            zero_time += 1
            continue
        prior, later = voltage[j - 1], voltage[j]
        valid = np.isfinite(prior) & np.isfinite(later) & (prior > 0) & (later > 0)
        if valid.sum() < 8:
            insufficient += 1
            continue
        change = float(np.median(later[valid] - prior[valid]))
        if change == 0:
            ties += 1
        elif np.sign(change) == np.sign(current[j]):
            agree += 1
        else:
            disagree += 1
    decisive = agree + disagree
    classification = "indeterminate"
    if decisive >= 3:
        if agree / decisive >= 0.75:
            classification = "charge positive"
        elif disagree / decisive >= 0.75:
            classification = "discharge positive"
    return {"unit": unit, "time_unit": time.unit, "current_values": int(finite.sum()), "negative_values": negative,
            "negative_pct": round(100 * negative / finite.sum(), 4) if finite.sum() else "",
            "nonzero_values": nonzero, "negative_nonzero_pct": round(100 * negative / nonzero, 4) if nonzero else "",
            "legacy_candidates": legacy, "zero_time_candidates": zero_time, "insufficient_cells": insufficient,
            "audit_positive": audit_pos, "audit_positive_rise": audit_rise, "audit_negative": audit_neg,
            "audit_negative_fall": audit_fall,
            "positive_agree": agree, "negative_agree": disagree, "ties": ties, "classification": classification}


def write_report(rows: list[dict]) -> None:
    total = len(rows)
    counts = {c: sum(row["classification"] == c for row in rows)
              for c in ("charge positive", "discharge positive", "indeterminate")}
    assessed = total - counts["indeterminate"]
    signed_units = sum(int(row["negative_values"]) > 0 for row in rows)
    samples = sum(int(row["current_values"]) for row in rows)
    negatives = sum(int(row["negative_values"]) for row in rows)
    nonzero = sum(int(row["nonzero_values"]) for row in rows)
    legacy = sum(int(row["legacy_candidates"]) for row in rows)
    zero_time = sum(int(row["zero_time_candidates"]) for row in rows)
    insufficient = sum(int(row["insufficient_cells"]) for row in rows)
    audit_pos = sum(int(row["audit_positive"]) for row in rows)
    audit_rise = sum(int(row["audit_positive_rise"]) for row in rows)
    audit_neg = sum(int(row["audit_negative"]) for row in rows)
    audit_fall = sum(int(row["audit_negative_fall"]) for row in rows)
    units = {row["time_unit"] for row in rows}
    if len(units) != 1:
        raise ValueError(f"Mixed timestamp resolutions: {sorted(units)}")
    time_unit = units.pop()
    error_factor = {"s": 1_000_000_000, "ms": 1_000_000, "us": 1_000, "ns": 1}[time_unit]
    audit_time_note = (f"Here the loader produces an index in {time_unit}, so the expression makes elapsed "
                       f"times {error_factor:,} times too small and does not enforce its claimed 120-second limit."
                       if error_factor != 1 else
                       "Here the loader produces a nanosecond index, so the expression measures seconds correctly.")
    text = [
        "# Xie current sign check",
        "Reproduce: `python scripts/checks/xie_current_sign.py` with the Xie data available and LIBARCHIVE set on Windows.",
        "The CSV records every device using raw loader values (no cleaning). Negative shares use all finite current values, "
        "and also nonzero values separately.",
        "The release does not provide an independent pack-voltage channel or SOC. Instead, consecutive rest-to-load "
        "transitions compare the median change of the same positive cell-voltage channels, excluding zero-filled "
        "or missing slots from each pair. The previous current is at most 0.1 in magnitude, the next is above 2 "
        "and at most 50, and the interval is greater than zero and at most 120 seconds. At least eight common "
        "positive channels are required. Current and time limits follow the existing source-audit check, but "
        "this check requires a positive interval and compares changes on the same channels.",
        f"Raw candidates before these safeguards: {legacy}. Of these, {zero_time} have a nonpositive interval "
        f"and {insufficient} further pairs have fewer than eight common positive channels.",
        f"The earlier source-audit calculation, reproduced with its `DatetimeIndex.asi8 / 1e9` expression, "
        f"counts {audit_pos} positive-current steps ({audit_rise} rises) and {audit_neg} negative-current steps "
        f"({audit_fall} falls). This expression assumes nanosecond index storage. {audit_time_note} "
        "The current check uses timedeltas in seconds instead.",
        "A unit is classified only with at least three nonzero voltage changes and at least 75% agreeing with "
        "one convention. This is a descriptive heuristic, not proof of each unit's wiring. Ties do not vote. "
        "Units without enough or consistent evidence are indeterminate.",
        f"Raw results: {counts['charge positive']} of {total} devices ({100 * counts['charge positive'] / total:.1f}%) "
        f"are consistent with charge positive, {counts['discharge positive']} ({100 * counts['discharge positive'] / total:.1f}%) "
        f"with discharge positive, and {counts['indeterminate']} ({100 * counts['indeterminate'] / total:.1f}%) "
        "are indeterminate.",
        f"Negative current occurs in {signed_units} of {total} devices ({100 * signed_units / total:.1f}%); "
        f"{negatives} of {samples} finite current values ({100 * negatives / samples:.1f}%) are negative, "
        f"including {negatives} of {nonzero} nonzero values ({100 * negatives / nonzero:.1f}%).",
        f"Among the {assessed} assessable devices, {counts['charge positive']} are charge positive and "
        f"{counts['discharge positive']} are discharge positive.",
        "The check cannot establish a release-wide convention for indeterminate devices, even when the assessable "
        "devices agree. Sparse and selective uploads can bias which transitions are visible.",
    ]
    REPORT.write_text("\n\n".join(text) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    units = xie.systems()["unit"].astype(str).tolist()
    existing = {}
    has_header = CSV.exists() and CSV.stat().st_size > 0
    if has_header:
        with CSV.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != FIELDS:
                raise ValueError("Existing Xie results have a different schema; move them before re-running.")
            for row in reader:
                if row["unit"] in existing:
                    raise ValueError(f"Duplicate device in existing Xie results: {row['unit']}")
                existing[row["unit"]] = row
    if not set(existing).issubset(units):
        raise ValueError("Existing output contains devices absent from the current release.")
    pending = [unit for unit in units if unit not in existing]
    with CSV.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        if not has_header:
            writer.writeheader()
        for start in range(0, len(pending), 20):
            batch = pending[start:start + 20]
            frames = xie.load(batch, clean=False)
            for unit in batch:
                row = measure(unit, frames[frames["unit"] == unit])
                writer.writerow(row)
                handle.flush()
                existing[unit] = row
            print(f"done {len(existing)} of {len(units)} devices", flush=True)
    write_report([existing[unit] for unit in units])


if __name__ == "__main__":
    main()
