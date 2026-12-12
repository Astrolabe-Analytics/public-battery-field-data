"""Row 38: show that moving release branches out of shared code leaves behaviour unchanged.

Runs once per code tree (``--root``) and saves a pickle of results; ``--compare A B`` reports differences.
Reads no released data: every input is synthetic, ``fielddata.systems`` is replaced by synthetic tables, and
``source_paths`` is the only call that lists (never opens) holding folders.

Tables are compared as mappings: their order now follows the registry. Covers: standard-view tables and hooks (canonical_unit, mapping, from_raw values, dtypes and attrs, tiers,
standard_systems status), counting rules (texts and counts on synthetic tables), quickstart, specs, fetch and
doctor tables, and processed.source_paths.

Reproduce:
    git worktree add <old> <baseline revision>
    python scripts/checks/row38_equivalence.py --root <old> --out old.pkl
    python scripts/checks/row38_equivalence.py --root . --out new.pkl
    python scripts/checks/row38_equivalence.py --compare old.pkl new.pkl
"""
from __future__ import annotations

import argparse
import pickle
import sys
import traceback
from pathlib import Path


def _outcome(function, *args, **kwargs):
    try:
        return ("ok", function(*args, **kwargs))
    except Exception as error:  # the error type and message are part of the behaviour
        return ("error", type(error).__name__, str(error))


def _frame_summary(frame):
    import pandas as pd
    if not isinstance(frame, pd.DataFrame):
        return repr(frame)
    return {"columns": list(frame.columns), "dtypes": [str(t) for t in frame.dtypes],
            "values": frame.astype(object).where(frame.notna(), None).values.tolist(),
            "attrs": repr(frame.attrs)}


def _synthetic_raw(datetime_index=False):
    import numpy as np
    import pandas as pd

    n = 4
    columns = {}
    mapped = set()
    from fielddata.registry import PACKAGES
    import fielddata._standard as standard
    for table in standard.MAPPINGS.values():
        mapped.update(table)
    for name in sorted(mapped):
        columns[name] = np.arange(n, dtype=float) + 1.5
    for name in ("cell_v_1", "cell_v_12", "U_Cell_3", "Temperature_2", "I_CNV_Cell_4", "batCoreVoltage5",
                 "batCoreTemp6", "cell07", "cell_8_V", "cell_9_T", "V_cell_bms_10", "T_module_bms_11",
                 "cell_voltage_12", "cellVoltage_13", "other_col"):
        columns[name] = np.arange(n, dtype=float) * 2
    columns["timestamp"] = [10.0, 20.0, 5.0, 6.0]
    columns["snippet"] = [1, 1, 2, 2]
    columns["Timestamp"] = pd.date_range("2020-01-01", periods=n, freq="min")
    columns["time"] = pd.date_range("2021-01-01", periods=n, freq="min")
    columns["utc_time"] = pd.date_range("2021-01-01", periods=n, freq="min", tz="UTC")
    columns["date"] = pd.date_range("2022-01-01", periods=n, freq="D")
    columns["reqDate"] = ["2020-01-01 00:00:00", "bad", "2020-01-01 00:02:00", None]
    columns["end_time"] = ["2020-01-01 00:00:00"] * n
    columns["session"] = ["20210921_234539"] * n
    columns["t"] = [0.0, 1.0, 2.0, 3.0]
    columns["manufacturer"] = ["OnePlus", "samsung", "Xiaomi", "x"]
    columns["batteryvoltage"] = ["~".join(str(3.0 + i / 100) for i in range(96))] * 3 + [None]
    columns["probetemperatures"] = ['"25"' + "~26" * 31] * 2 + [None, "~".join(["27"] * 32)]
    columns["CellVoltages"] = ["1:" + "_".join(["3300"] * 3)] * n
    columns["CellTemperatures"] = ["_".join(["65"] * 2)] * n
    columns["recording"] = ["r1"] * n
    columns["charge_segment"] = [0, 0, 1, 1]
    columns["time_s"] = [0.0, 1.0, 2.0, 3.0]
    frame = pd.DataFrame(columns)
    if datetime_index:
        frame.index = pd.date_range("2019-06-01", periods=n, freq="min", name="time_index")
        frame = frame.drop(columns=["time", "date"])
    return frame


UNITS = {"cao": ["DTI:1", "QAS:2", "GIS:3", "bad"], "ppl": ["E_W_Brown_BESS", None, "other"],
         "giu_ebike": ["pack", None, "x"], "m5bat-pbacid": ["Pb1:bms", "Pb1:bsc", None, "Pb2:bms"],
         "zhou2026": ["LFP01", "NCM01"], "schaeffer": ["3"], "tongji_rest": ["NMC02"]}


def _systems_table(package):
    import pandas as pd
    return pd.DataFrame({
        "brand": ["DTI", "GIS", "QAS"], "vehicle": [1, 2, 3], "system": [1, 2, 3], "source": ["bms", "bsc", "bms"],
        "unit": ["Taycan AMS 1", "VW ID.3", "Cupra 204"], "kind": ["vehicle", "plant connection point", "field vehicle"],
        "snippets": [0, 3, 5], "battery_signals": [True, False, True], "archive": [
            "battery_dataset3.tar.gz", "battery_dataset1.tar.gz", "battery_dataset3.tar.gz"],
        "household": ["a", "a", "b"], "VehId": [439, 1, 2], "session": ["s1", "s2", "s3"]})


def run(root: Path) -> dict:
    sys.path.insert(0, str(root))
    import pandas as pd
    import fielddata
    import fielddata._standard as standard
    from fielddata import counting, quickstart, specs, fetch, doctor, processed
    from fielddata.registry import PACKAGES, CANDIDATES

    assert Path(fielddata.__file__).resolve().is_relative_to(root.resolve()), fielddata.__file__
    out = {}
    out["TIERS"] = dict(standard.TIERS)
    out["NATIVE_SIGNS"] = dict(standard.NATIVE_SIGNS)
    out["MAPPINGS"] = dict(standard.MAPPINGS)
    raws = {"columns": _synthetic_raw(False), "datetime_index": _synthetic_raw(True)}
    for package in PACKAGES:
        units = UNITS.get(package, ["u1"])
        for unit in units:
            out[("canonical_unit", package, unit)] = _outcome(standard.canonical_unit, package, unit)
        for unit in units:
            if unit is None:
                continue
            for label, raw in raws.items():
                for keep_unit in (False, True):
                    frame = raw.copy()
                    if keep_unit:
                        frame["unit"] = str(unit)
                    key = (package, unit, label, keep_unit)
                    out[("mapping",) + key] = _outcome(standard.mapping, package, frame, str(unit))
                    result = _outcome(standard.from_raw, package, unit, frame)
                    if result[0] == "ok":
                        result = ("ok", _frame_summary(result[1]))
                    out[("from_raw",) + key] = result
                    out[("tier",) + key] = _outcome(standard._infer_tier, package, list(frame.columns), frame)
        original = fielddata.systems
        fielddata.systems = _systems_table
        try:
            result = _outcome(standard.standard_systems, package)
            out[("standard_systems", package)] = ("ok", _frame_summary(result[1])) if result[0] == "ok" else result
        finally:
            fielddata.systems = original
    for name in ("RULES", "GROSS", "SHARED", "CANDIDATE_RULES", "PROPOSED_RULES"):
        table = getattr(counting, name)
        out[("counting", name, "keys")] = sorted(table)
        for key, value in table.items():
            if isinstance(value, tuple):
                out[("counting", name, key, "text")] = value[1]
                out[("counting", name, key, "count")] = _outcome(value[0], _systems_table(key))
            else:
                out[("counting", name, key)] = value
    out["counting.V13_ADMITTED"] = list(counting.V13_ADMITTED)
    out["counting.BILFINGER_HELD"] = sorted(getattr(counting, "BILFINGER_HELD", None) or fielddata._loader("bilfinger2025").BILFINGER_HELD)
    out["quickstart.EXAMPLES"] = dict(quickstart.EXAMPLES)
    out["quickstart.PLOT"] = dict(quickstart.PLOT)
    out["quickstart.PREVIEW"] = sorted(quickstart.PREVIEW)
    out["specs.SPECS"] = dict(specs.SPECS)
    for name in ("CANDIDATE_ONLY_KINDS", "DOCUMENTED_MANUAL", "FETCH_NOTES", "GITHUB_DATA_FILES", "MANUAL_NOTES",
                 "PARTLY_MANUAL"):
        value = getattr(fetch, name)
        out[("fetch", name)] = sorted(value) if isinstance(value, set) else dict(value)
    out["doctor.REQUIRED"] = dict(doctor.REQUIRED)
    out["doctor.NEEDS_RAR"] = sorted(doctor.NEEDS_RAR)
    for package in [*PACKAGES, *CANDIDATES]:
        out[("source_paths", package)] = _outcome(lambda p: [x.as_posix() for x in processed.source_paths(p)], package)
    return out


def compare(left: dict, right: dict) -> list[str]:
    problems = []
    for key in sorted(set(left) | set(right), key=repr):
        if key not in left or key not in right:
            problems.append(f"only in {'new' if key not in left else 'old'}: {key!r}")
        elif left[key] != right[key]:
            problems.append(f"differs: {key!r}\n  old {str(left[key])[:300]}\n  new {str(right[key])[:300]}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--compare", nargs=2, type=Path)
    args = parser.parse_args()
    if args.compare:
        left, right = (pickle.loads(path.read_bytes()) for path in args.compare)
        problems = compare(left, right)
        for line in problems[:40]:
            print(line)
        print(f"Checked {len(set(left) | set(right))} items; differences: {len(problems)}")
        return int(bool(problems))
    try:
        result = run(args.root.resolve())
    except Exception:
        traceback.print_exc()
        return 1
    args.out.write_bytes(pickle.dumps(result))
    print(f"Saved {len(result)} items from {args.root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
