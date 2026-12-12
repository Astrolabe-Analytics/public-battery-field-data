"""Loader for the TUM FTM electric-vehicle UDS dataset (seven VW ID.3 and CUPRA Born vehicles)."""
from __future__ import annotations

import pandas as pd
import pyarrow.parquet as pq

from fielddata.loaders._base import as_list, check_unit, concat, directory, finish

_PACKAGE = "tumftm"
_ROOT = "electric-vehicle-uds-dataset/data"


def _files():
    return {p.stem: p for p in sorted((directory(_PACKAGE) / _ROOT / "uds_data").glob("*.parquet"))}


def signals():
    """The released value_overview.csv: value_id, names, variable_name, unit, range and sampling interval."""
    return pd.read_csv(directory(_PACKAGE) / _ROOT / "value_overview.csv")


def systems():
    """One row per vehicle parquet (CUP1 to CUP5, ID1, ID2) with its row count."""
    return pd.DataFrame([{"unit": k, "file": p.name, "bytes": p.stat().st_size, "rows": pq.ParquetFile(p).metadata.num_rows}
                         for k, p in _files().items()])


def load(unit, value_id=None, clean=False):
    """Load one or more vehicles in the released long format: vehicle_id, time, value_id, value.

    ``value_id`` selects signals (see ``signals()``); ``variable_name`` and ``unit`` are joined on. Only 15 of
    the 29 signals in ``value_overview.csv`` have rows; none is a pack current, C-rate or cell voltage. Times
    are naive; no source states the time zone. ``clean=True`` sets timestamps in or after 2030 to NaT and
    keeps the rows: CUP1 has 812 rows dated 2087-03-07, a value we observed in the data and that the authors
    do not describe.
    """
    files = _files()
    names = signals()[["value_id", "variable_name", "unit"]]
    frames = []
    for item in as_list(unit, files):
        name = check_unit(item, list(files), _PACKAGE)
        filters = None if value_id is None else [("value_id", "in", as_list(value_id, []))]
        frame = pq.read_table(files[name], filters=filters).to_pandas()
        masked = 0
        if clean:
            bad = frame["time"].dt.year >= 2030
            masked = int(bad.sum())
            frame.loc[bad, "time"] = pd.NaT
        frame = frame.merge(names, on="value_id", how="left")
        frames.append(finish(frame, _PACKAGE, clean, masked, unit=name))
    return concat(frames, _PACKAGE, clean)


def iter_load(unit, *, chunksize=250_000, clean=False):
    """Yield row-group batches from one vehicle's long-format parquet."""
    if not isinstance(chunksize, int) or isinstance(chunksize, bool) or chunksize < 1:
        raise ValueError("tumftm: chunksize must be a positive integer")
    files = _files()
    names = signals()[["value_id", "variable_name", "unit"]]
    for item in as_list(unit, files):
        name = check_unit(item, list(files), _PACKAGE)
        parquet = pq.ParquetFile(files[name])
        for batch in parquet.iter_batches(batch_size=chunksize,
                                          columns=["vehicle_id", "time", "value_id", "value"]):
            frame = batch.to_pandas().merge(names, on="value_id", how="left")
            masked = 0
            if clean:
                bad = frame["time"].dt.year >= 2030
                masked = int(bad.sum())
                frame.loc[bad, "time"] = pd.NaT
            yield finish(frame, _PACKAGE, clean, masked, unit=name)


def time_bounds(unit, clean=True):
    """First and last timestamp of one vehicle from the parquet row-group statistics.

    With ``clean=True`` timestamps in or after 2030 (the observed 2087 rows in CUP1) are left out: a row group
    whose statistics reach 2030 has its time column read so that its valid timestamps still count.
    """
    name = check_unit(unit, list(_files()), _PACKAGE)
    meta = pq.ParquetFile(_files()[name])
    column = meta.schema.names.index("time")
    cutoff = pd.Timestamp("2030-01-01")
    bounds = []
    for group in range(meta.metadata.num_row_groups):
        stats = meta.metadata.row_group(group).column(column).statistics
        if stats and stats.has_min_max:
            lo, hi = pd.Timestamp(stats.min), pd.Timestamp(stats.max)
            if clean and hi >= cutoff:
                times = meta.read_row_group(group, columns=["time"]).column("time").to_pandas()
                times = times[times < cutoff]
                if times.empty:
                    continue
                lo, hi = times.min(), times.max()
            bounds.append((lo, hi))
    return min(b[0] for b in bounds), max(b[1] for b in bounds)

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
STANDARD_TIER = "session"

# from fielddata/quickstart.py
# pack voltage; the release is in long format
QUICKSTART_ARGS = {"unit": "CUP1", "value_id": 1200, "clean": True}
QUICKSTART_PLOT = ("value", "time")

# from fielddata/doctor.py
REQUIRED_FILES = [f"electric-vehicle-uds-dataset/data/uds_data/{v}.parquet" for v in ("CUP1", "CUP2", "CUP3", "CUP4", "CUP5", "ID1", "ID2")]

# from fielddata/counting.py
UNIT_RULE = (len, "one file per vehicle")

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
RAW_UNIT_MAY_DIFFER = True

# Verified-copy hooks (fielddata/processed.py reads these; moved from shared code in row 38).
def copy_build_frames(package, unit, chunksize):
    return iter_load(unit, chunksize=chunksize), False


def copy_source_names(package, directory):
    root = directory / "electric-vehicle-uds-dataset" / "data"
    names = ["electric-vehicle-uds-dataset/data/value_overview.csv"]
    names.extend(path.relative_to(directory).as_posix() for path in (root / "uds_data").glob("*.parquet"))
    return [name for name in names if name.lower().endswith(".parquet") or name.rsplit("/", 1)[-1] == "value_overview.csv"]

# Standard-view mapping (v1.4, 2026-12-10). The release is in long format (one signal per row), so the
# mapped signals are written to their own columns in the rows of that signal and left empty in other rows; no row is
# added, removed, aligned or filled, and source__value keeps every value. Units from value_overview.csv; the voltage
# point of 1200 is measured on the same vehicle's tum_id3_2022 release (reports/checks/standard_view_evidence/).
NATIVE_CURRENT_SIGN = "not applicable: no pack current is released"
STANDARD_VALUE_IDS = {1200: "pack_voltage", 900: "soc", 1208: "temp_min", 1209: "temp_max"}
STANDARD_MAPPING = {}   # no wide source column maps one to one; standard_expand writes the value ids above


def standard_expand(raw, name, result):
    if "value_id" not in raw or "value" not in raw:
        return set()
    for value_id, target in STANDARD_VALUE_IDS.items():
        result[target] = raw["value"].where(raw["value_id"] == value_id)
    return set()
