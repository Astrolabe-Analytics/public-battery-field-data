"""Loader for the Zhou et al. vehicle data release (Vehicle data.zip, 60 parquet partitions)."""
from __future__ import annotations

import io
import zipfile
import tempfile
import shutil
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from fielddata.loaders._base import as_list, check_unit, concat, directory, finish
from fielddata.config import data_root

_PACKAGE = "zhou2026"
_ARCHIVE = "Vehicle data.zip"
# Which vin appears in which partition, with row counts. Generated from the release by build_index()
# because reading it needs a pass over all 2.2 GB; committed so systems() is instant.
INDEX = Path(__file__).with_name("zhou2026_partitions.csv")


def build_index() -> pd.DataFrame:
    rows = []
    with zipfile.ZipFile(directory(_PACKAGE) / _ARCHIVE) as z:
        for name in sorted(n for n in z.namelist() if n.endswith(".parquet")):
            table = pq.read_table(io.BytesIO(z.read(name)), columns=["vin", "Timestamp"]).to_pandas()
            for vin, group in table.groupby("vin"):
                rows.append({"partition": name, "vin": vin, "rows": len(group),
                             "first": int(group["Timestamp"].min()), "last": int(group["Timestamp"].max())})
    frame = pd.DataFrame(rows)
    frame.to_csv(INDEX, index=False, lineterminator="\n")
    return frame


def _index():
    return pd.read_csv(INDEX)


def systems():
    """One row per released vehicle identifier (vin) with its partitions, rows and first and last timestamps."""
    idx = _index()
    g = idx.groupby("vin")
    out = pd.DataFrame({"unit": list(g.groups), "partitions": g.size().to_numpy(), "rows": g["rows"].sum().to_numpy(),
                        "first": g["first"].min().to_numpy(), "last": g["last"].max().to_numpy()})
    for c in ("first", "last"):
        out[c] = pd.to_datetime(out[c].astype(str), format="%Y%m%d%H%M%S")
    return out


def expand_cells(frame: pd.DataFrame, column: str = "CellVoltages") -> pd.DataFrame:
    """Split the released per-cell string into one numeric column per cell.

    Strings are released as ``<pack>:<v1>_<v2>_...``; a leading ``<pack>:`` prefix is dropped. Values are not
    rescaled. CellVoltages holds one value per cell in mV. CellTemperatures holds one value per temperature
    probe, not per cell; in the two cars the values are degrees C plus 40 (from the data: the largest minus 40
    equals MaxTemp), in LFP01 they carry no offset and include 255, which no source defines.
    """
    body = frame[column].astype(str).str.replace(r"^\d+:", "", regex=True)
    parts = body.str.split("_", expand=True)
    parts.columns = [f"{column}_{i + 1}" for i in range(parts.shape[1])]
    parts.index = frame.index
    return parts.apply(pd.to_numeric, errors="coerce")


def load(unit, columns=None, part=None, clean=False):
    """Load one or more vins, indexed by ``Timestamp`` (released as YYYYMMDDhhmmss integers, parsed; time zone not stated).

    LFP01 is an LFP bus (156 cells); vehicle45 and vehicle69 are NMC passenger cars (95 cells), per SI Table 1.
    TotalCurrent is negative while charging (SI Figs. 23-24); SOC is the BMS estimate. The released rows are
    the input to the authors' preprocessing, not its output: they still hold duplicates, SOC <= 0 and
    TotalVoltage <= 0 rows that the authors' code drops.

    ``columns`` limits the columns read (the per-cell strings CellVoltages and CellTemperatures are large).
    ``part`` picks some of the vin's partitions by position (0 to 19); a whole vin with the cell strings needs
    well over 4 GB of memory.
    Values are as released; ``clean`` has no effect.
    """
    idx = _index()
    frames = []
    with zipfile.ZipFile(directory(_PACKAGE) / _ARCHIVE) as z:
        for item in as_list(unit, []):
            vin = check_unit(item, idx["vin"].unique(), _PACKAGE)
            parts = []
            names = list(idx.loc[idx["vin"] == vin, "partition"])
            names = names if part is None else [names[i] for i in as_list(part, [])]
            for name in names:
                read = None if columns is None else sorted(set(columns) | {"vin", "Timestamp"})
                table = pq.read_table(io.BytesIO(z.read(name)), columns=read)
                parts.append(table.filter(pc.equal(table["vin"], vin)).to_pandas())
            frame = pd.concat(parts, ignore_index=True)
            frame["Timestamp"] = pd.to_datetime(frame["Timestamp"].astype("int64").astype(str), format="%Y%m%d%H%M%S", errors="coerce")
            frames.append(finish(frame.set_index("Timestamp").sort_index(kind="stable"), _PACKAGE, clean, 0, unit=vin))
    return concat(frames, _PACKAGE, clean)


def iter_load(unit, columns=None, part=None, clean=False, chunksize=25_000):
    """Yield bounded released-order Parquet batches, using scratch space on the data disk."""
    if chunksize < 1:
        raise ValueError("chunksize must be positive")
    idx = _index()
    vin = check_unit(unit, idx["vin"].unique(), _PACKAGE)
    names = list(idx.loc[idx["vin"] == vin, "partition"])
    names = names if part is None else [names[i] for i in as_list(part, [])]
    scratch_root = data_root() / "_processed" / ".zhou2026-tmp"
    scratch_root.mkdir(parents=True, exist_ok=True)
    read = None if columns is None else sorted(set(columns) | {"vin", "Timestamp"})
    with zipfile.ZipFile(directory(_PACKAGE) / _ARCHIVE) as archive:
        for name in names:
            with tempfile.TemporaryDirectory(dir=scratch_root) as scratch:
                # A basename avoids trusting paths stored inside the released archive.
                path = Path(scratch) / Path(name).name
                with archive.open(name) as source, path.open("wb") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)
                with pq.ParquetFile(path) as parquet:
                    for batch in parquet.iter_batches(batch_size=chunksize, columns=read):
                        table = pa.Table.from_batches([batch])
                        frame = table.filter(pc.equal(table["vin"], vin)).to_pandas()
                        if frame.empty:
                            continue
                        frame["Timestamp"] = pd.to_datetime(
                            frame["Timestamp"].astype("int64").astype(str),
                            format="%Y%m%d%H%M%S", errors="coerce")
                        yield finish(frame.set_index("Timestamp"), _PACKAGE, clean, 0, unit=vin)

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
STANDARD_TIER = "per-cell"
NATIVE_CURRENT_SIGN = "discharge positive (paper)"
STANDARD_MAPPING = {"TotalCurrent": ("pack_current", -1), "TotalVoltage": ("pack_voltage", 1),
                    "SOC": ("soc", 1), "MaxCellVoltage": ("cell_v_max", 0.001),
                    "MinCellVoltage": ("cell_v_min", 0.001), "MaxTemp": ("temp_max", 1),
                    "MinTemp": ("temp_min", 1)}

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"unit": "LFP01", "part": 0,
                   "columns": ["Timestamp", "TotalVoltage", "TotalCurrent", "SOC", "MaxCellVoltage", "MinCellVoltage"]}
QUICKSTART_PLOT = ("TotalVoltage", None)

# from fielddata/counting.py
UNIT_RULE = (len, "one row per vin")

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
def standard_column(column, unit):
    import re
    if match := re.fullmatch(r"CellVoltages_(\d+)", column):
        return (f"cell_v_{int(match[1]):03d}", 0.001)
    if match := re.fullmatch(r"CellTemperatures_(\d+)", column):
        return (f"temp_{int(match[1]):03d}", 1)
    return None


def standard_expand(raw, name, result):
    expanded = set()
    for source, prefix in (("CellVoltages", "cell_v"), ("CellTemperatures", "temp")):
        if source not in raw:
            continue
        for column, values in expand_cells(raw, source).items():
            index = int(column.rsplit("_", 1)[1])
            converted = values * 0.001 if source == "CellVoltages" else values
            if source == "CellTemperatures" and name != "LFP01":
                converted = converted - 40
            result[f"{prefix}_{index:03d}"] = converted
        expanded.add(source)
    return expanded

# Verified-copy hooks (fielddata/processed.py reads these; moved from shared code in row 38).
def copy_raw_frames(package, unit, chunksize, engine):
    return iter_load(unit, chunksize=min(chunksize, 25_000))


def copy_build_frames(package, unit, chunksize):
    return iter_load(unit, chunksize=min(chunksize, 25_000)), False
