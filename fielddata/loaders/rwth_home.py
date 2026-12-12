"""Loader for the RWTH home-storage field measurements (Zenodo 10.5281/zenodo.12091223).

Raw conventions (see rwth_home_SCHEMA.md for citations):
- Measured by research loggers at the battery DC poles (BMS self-supply included), not by the BMS.
- ``I_in_A`` and ``P_in_W``: positive = charging, negative = discharging (SI Note 4, SI Fig. 1).
- Before release the authors set outliers outside datasheet-based limits to NaN and linearly interpolated
  gaps up to 5 min (``Interpolated`` = 1) (SI Note 2).
- ``T_Bat_in_C`` is a pack-housing temperature, not comparable across products (SI Notes 2-3).
- ``Time`` has no zone assigned; the sources state none, and the clock has no daylight-saving shifts.
"""
from __future__ import annotations

import io
import re
import zipfile

import pandas as pd

from fielddata.loaders._base import as_list, check_unit, concat, directory, finish

_PACKAGE = "rwth-home"
_MONTH = re.compile(r"(\d{4})_(\d{2})_System_ID_(\d{2})\.csv$")


def _archive(system: str):
    return directory(_PACKAGE) / f"Data_ID_{system}.zip"


def metadata():
    """The released system metadata table (Metadata_Systems.xlsx), as released."""
    with zipfile.ZipFile(directory(_PACKAGE) / "Metadata_and_Code.zip") as z:
        return pd.read_excel(io.BytesIO(z.read("00_Data/00_Metadata/Metadata_Systems.xlsx")))


def _units():
    return sorted(p.stem.removeprefix("Data_ID_") for p in directory(_PACKAGE).glob("Data_ID_*.zip"))


def members(system):
    """Every member name in one system's archive, as stored (for checking that ``months()`` misses none)."""
    name = check_unit(f"{int(system):02d}", _units(), _PACKAGE)
    with zipfile.ZipFile(_archive(name)) as z:
        return z.namelist()


def months(system):
    """The monthly CSV members of one system, oldest first, as (YYYY-MM, member) pairs."""
    name = check_unit(f"{int(system):02d}", _units(), _PACKAGE)
    with zipfile.ZipFile(_archive(name)) as z:
        found = [(f"{m.group(1)}-{m.group(2)}", n) for n in z.namelist() if (m := _MONTH.search(n))]
    return sorted(found)


def systems():
    """One row per home-storage system: archive, bytes and number of monthly files."""
    rows = []
    for u in _units():
        m = months(u)
        rows.append({"unit": u, "archive": _archive(u).name, "bytes": _archive(u).stat().st_size, "months": len(m),
                     "first_month": m[0][0] if m else None, "last_month": m[-1][0] if m else None})
    return pd.DataFrame(rows)


def load(unit, month=None, clean=False):
    """Load one system (1 s rows), all months or the given month(s) "YYYY-MM", indexed by ``Time``.

    Columns as released: P_in_W, V_in_V, I_in_A, T_Bat_in_C, T_Room_in_C, Interpolated. A full system is
    tens of millions of rows; pass ``month`` to read less. ``clean`` has no effect (the authors already set
    outliers to NaN before release).
    """
    name = f"{int(unit):02d}"
    available = months(name)
    wanted = [m for m, _ in available] if month is None else as_list(month, [])
    lookup = dict(available)
    frames = []
    with zipfile.ZipFile(_archive(name)) as z:
        for m in wanted:
            if m not in lookup:
                raise ValueError(f"{_PACKAGE}: system {name} has no month {m}")
            frame = pd.read_csv(z.open(lookup[m]))
            frame["Time"] = pd.to_datetime(frame["Time"], format="%d-%b-%Y %H:%M:%S")
            frames.append(finish(frame, _PACKAGE, clean, 0))
    out = concat(frames, _PACKAGE, clean, unit=name, months=wanted)
    out["unit"] = name
    return out.set_index("Time").sort_index(kind="stable")


def iter_load(unit, month=None, clean=False, chunksize=100_000, engine="pandas"):
    """Yield bounded CSV batches in released member order, without sorting or cleaning."""
    if chunksize < 1:
        raise ValueError("chunksize must be positive")
    if engine not in {"pandas", "arrow"}:
        raise ValueError("engine must be 'pandas' or 'arrow'")
    name = f"{int(unit):02d}"
    lookup = dict(months(name))
    wanted = list(lookup) if month is None else as_list(month, [])
    with zipfile.ZipFile(_archive(name)) as archive:
        for m in wanted:
            if m not in lookup:
                raise ValueError(f"{_PACKAGE}: system {name} has no month {m}")
            with archive.open(lookup[m]) as source:
                if engine == "arrow":
                    import pyarrow as pa
                    import pyarrow.csv as pacsv
                    from pandas._libs.parsers import STR_NA_VALUES

                    columns = ["Time", "P_in_W", "V_in_V", "I_in_A", "T_Bat_in_C",
                               "T_Room_in_C", "Interpolated"]
                    table = pacsv.read_csv(
                        source, read_options=pacsv.ReadOptions(use_threads=True),
                        convert_options=pacsv.ConvertOptions(
                            include_columns=columns,
                            column_types={column: pa.string() for column in columns},
                            null_values=sorted(STR_NA_VALUES), strings_can_be_null=True))
                    reader = (table.slice(start, chunksize).to_pandas()
                              for start in range(0, table.num_rows, chunksize))
                else:
                    reader = pd.read_csv(source, chunksize=chunksize)
                try:
                    for frame in reader:
                        if engine == "arrow":
                            for column in columns[1:]:
                                frame[column] = pd.to_numeric(frame[column], errors="raise")
                        frame["Time"] = pd.to_datetime(frame["Time"], format="%d-%b-%Y %H:%M:%S")
                        frame["unit"] = name
                        yield finish(frame.set_index("Time"), _PACKAGE, clean, 0, unit=name, months=[m])
                finally:
                    reader.close()

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
NATIVE_CURRENT_SIGN = "charge positive (paper and SI)"
STANDARD_MAPPING = {"I_in_A": ("pack_current", 1), "V_in_V": ("pack_voltage", 1),
                    "P_in_W": ("pack_power", 0.001), "T_Bat_in_C": ("temperature", 1),
                    "T_Room_in_C": ("room_temperature", 1)}

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"unit": "01", "month": "2019-06"}
QUICKSTART_PLOT = ("V_in_V", None)

# from fielddata/counting.py
UNIT_RULE = (len, "one archive per system")

# Verified-copy hooks (fielddata/processed.py reads these; moved from shared code in row 38).
def copy_raw_frames(package, unit, chunksize, engine):
    return iter_load(unit, chunksize=chunksize, engine=engine)


def copy_build_frames(package, unit, chunksize):
    return iter_load(unit, chunksize=chunksize), False
