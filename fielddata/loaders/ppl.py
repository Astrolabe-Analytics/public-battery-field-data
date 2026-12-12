"""Loader for the PPL E.W. Brown BESS annual ESS telemetry CSVs."""
from __future__ import annotations

import io
import re
import zipfile

import pandas as pd

from fielddata.config import data_root
from fielddata.registry import PACKAGES

_PACKAGE = "ppl"
_UNIT = "E_W_Brown_BESS"
_ESS_PATTERN = re.compile(r"ESS_(\d{4})\.csv$")


# Outage placeholders: while the battery system is offline the files carry 0 in SOH and the cell voltages,
# and in the same rows 0 in AvgSOC and the module temperatures (runs of up to 61 days that line up with the
# outages in the paper, Section IV; the publisher's live feed shows the same zeros when the system is not
# running). A cell voltage or SOH of 0 cannot be a measurement of this battery, so those zeros are masked
# everywhere; AvgSOC and module-temperature zeros only in rows whose CellVoltAvg is 0.
_ZERO_ALWAYS = ("SOH", "CellVoltAvg", "CellVoltMax", "CellVoltMin")
_ZERO_WITH_CELLS = ("AvgSOC", "ModuleTempMax", "ModuleTempMin")


def _clean_impossible_values(frame):
    numeric = frame.select_dtypes(include="number")
    mask = numeric.abs() > 1_000_000
    for column in numeric.columns:
        if mask[column].any():
            frame[column] = numeric[column].astype(float).mask(mask[column])
    count = int(mask.to_numpy().sum())
    offline = frame["CellVoltAvg"] == 0 if "CellVoltAvg" in frame else pd.Series(False, index=frame.index)
    for column in _ZERO_ALWAYS + _ZERO_WITH_CELLS:
        if column not in frame:
            continue
        hit = frame[column] == 0
        if column in _ZERO_WITH_CELLS:
            hit &= offline
        if hit.any():
            frame[column] = frame[column].astype(float).mask(hit)
            count += int(hit.sum())
    return count


def _directory():
    return data_root() / PACKAGES[_PACKAGE]["data_directory"] / "BESS-Analysis"


def _ess_files():
    files = []
    for path in _directory().glob("ESS_*.csv"):
        match = _ESS_PATTERN.match(path.name)
        if match:
            files.append((int(match.group(1)), path))
    return sorted(files)


def systems():
    """Return one monitored system row for the E.W. Brown BESS."""
    files = [{"file": path.name, "bytes": path.stat().st_size} for _, path in _ess_files()]
    years = [year for year, _ in _ess_files()]
    return pd.DataFrame([{
        "unit": _UNIT,
        "site": "E.W. Brown Generating Station",
        "system_rating": "1 MW / 2 MWh",
        "chemistry": "lithium ion",
        "years": years,
        "files": files,
    }])


def load_raw(year, clean=False):
    """Load one released annual ESS CSV without cleaning, conversion, or resampling."""
    path = dict(_ess_files()).get(int(year))
    if path is None:
        raise ValueError(f"year not present for ppl: {year}")
    frame = pd.read_csv(path)
    masked_value_count = _clean_impossible_values(frame) if clean else 0
    frame.attrs = {"clean": clean, "masked_value_count": masked_value_count}
    return frame


def load(years=None, clean=False):
    """Load annual ESS CSVs indexed by Timestamp, preserving released columns.

    Released ``Timestamp`` values use fixed US Eastern Standard Time (UTC-5), inferred from the
    cross-release clock alignment. Localize without daylight saving, then convert to UTC (see the schema note).
    Positive ``PowerReal`` means discharging and positive ``DCCurrent`` (2022 on) charging; this is measured
    from the data, not stated by the publisher. ``AvgSOC`` and ``SOH`` are BMS estimates (paper Fig. 2, 3).
    ``clean=True`` masks magnitudes above 1,000,000 and the outage zeros described at ``_ZERO_ALWAYS``;
    rows are kept.
    """
    available = dict(_ess_files())
    requested = sorted(available) if years is None else sorted(int(year) for year in years)
    missing = sorted(set(requested) - set(available))
    if missing:
        raise ValueError(f"years not present for ppl: {missing}")
    frames = []
    masked_value_count = 0
    for year in requested:
        frame = pd.read_csv(available[year])
        masked_value_count += _clean_impossible_values(frame) if clean else 0
        frame["Timestamp"] = (pd.to_datetime(frame["Timestamp"], errors="coerce")
                              .dt.tz_localize("Etc/GMT+5").dt.tz_convert("UTC"))
        frame = frame.set_index("Timestamp").sort_index()
        frames.append(frame)
    out = pd.concat(frames, axis=0, sort=False) if len(frames) > 1 else frames[0]
    out.attrs = {
        "package": _PACKAGE,
        "unit": _UNIT,
        "years": requested,
        "n_rows": len(out),
        "source_files": [available[year].name for year in requested],
        "clean": clean,
        "masked_value_count": masked_value_count,
    }
    return out


def time_bounds():
    """First timestamp of the first annual file and last timestamp of the last one, as released."""
    files = _ess_files()
    first = pd.read_csv(files[0][1], usecols=["Timestamp"], nrows=1)["Timestamp"].iloc[0]
    last = pd.read_csv(files[-1][1], usecols=["Timestamp"])["Timestamp"].iloc[-1]
    return pd.Timestamp(first), pd.Timestamp(last)


def standard(unit=None, **kwargs):
    """Common view of the annual ESS telemetry, not the separate cell-level share."""
    from fielddata._standard import standard as view
    return view("ppl", unit, **kwargs)


def preview(year, rows=1000):
    """The first ``rows`` rows of one annual ESS CSV, as released."""
    path = dict(_ess_files()).get(int(year))
    if path is None:
        raise ValueError(f"year not present for ppl: {year}")
    return pd.read_csv(path, nrows=rows)


def _cell_level_directory():
    return data_root() / PACKAGES[_PACKAGE]["data_directory"] / "cell_level"


def cell_level_files():
    """The monthly zips of the publisher's cell-level (BMS log) share, if held: name and bytes.

    These are the "sub-second cell level data" of the paper (Section III), linked from the repository's
    ``Cell_Level_Data`` file. ``load()`` does not read them.
    """
    paths = sorted(_cell_level_directory().glob("*.zip"))
    return pd.DataFrame([{"file": p.name, "bytes": p.stat().st_size} for p in paths], columns=["file", "bytes"])


def cell_level_members(file):
    """Members of one cell-level zip: name and uncompressed size."""
    with zipfile.ZipFile(_cell_level_directory() / file) as z:
        return pd.DataFrame([{"member": i.filename, "bytes": i.file_size} for i in z.infolist() if not i.is_dir()])


def cell_level_preview(file, member, rows=1000):
    """The first ``rows`` rows of one CSV log in a cell-level zip, as released (leading ``#`` lines skipped)."""
    with zipfile.ZipFile(_cell_level_directory() / file) as z:
        with z.open(member) as handle:
            comments = []
            for raw in io.TextIOWrapper(handle, encoding="latin-1"):
                if raw.strip() and not raw.startswith("#"):
                    break
                comments.append(raw.strip())
        with z.open(member) as handle:
            frame = pd.read_csv(io.TextIOWrapper(handle, encoding="latin-1"), skiprows=len(comments), nrows=rows)
    frame.attrs = {"file": file, "member": member, "comments": [c for c in comments if c]}
    return frame

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
STANDARD_TIER = "max-min"
NATIVE_CURRENT_SIGN = "charge positive (DC current), discharge positive (AC power)"
STANDARD_MAPPING = {"DCVoltage": ("pack_voltage", 1), "DCCurrent": ("pack_current", 1),
                    "AvgSOC": ("soc", 1), "SOH": ("soh", 1), "PowerReal": ("ac_power", -1),
                    "CellVoltAvg": ("cell_v_mean", 1), "CellVoltMax": ("cell_v_max", 1),
                    "CellVoltMin": ("cell_v_min", 1), "ModuleTempMax": ("temp_max", 1),
                    "ModuleTempMin": ("temp_min", 1)}

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"years": [2019]}
QUICKSTART_PLOT = ("CellVoltAvg", None)

# from fielddata/specs.py
SPEC = {
    "systems_word": "battery energy storage system",
    "description": (
        "PPL released one-minute telemetry for the 1 MW / 2 MWh lithium-ion BESS at E.W. Brown "
        "Generating Station. The annual ESS CSV files span 2017-11-01 through 2026-02-01 and contain "
        "4,339,805 rows. The shared columns include average SOC, BMS-reported SOH, real power, mode, "
        "fault status, running status, average cell voltage, and container temperatures. The 2017-2021 "
        "files also carry max/min cell voltage and max/min module temperature, while 2022-2025 add DC "
        "voltage, DC current, charge energy, and discharge energy."
    ),
}

# from fielddata/fetch.py
FETCH_PARTLY_MANUAL = [
                   "The cell-level data (about 66.6 GB, one zip per month from December 2016) is not in the GitHub repository.",
                   "The repository's file BESS-Analysis/Cell_Level_Data links to it on a Box share:",
                   "https://app.box.com/s/s0ns2o1i4q0f7yxcnn96df7e5px5k0s6",
                   "Download the monthly zips in a web browser and save them in a folder named cell_level next to BESS-Analysis.",
                   "The ppl loader reads only the GitHub files, so this step is needed only to use the cell-level data yourself.",
               ]

# from fielddata/counting.py
UNIT_RULE = (len, "one system")

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
STANDARD_DEFAULT_UNIT = "E_W_Brown_BESS"


def standard_check_unit(name):
    if name != "E_W_Brown_BESS":
        raise ValueError(f"ppl: unknown unit {name}")


def standard_tier(converted_columns, raw):
    return "max-min" if "CellVoltMax" in raw else "pack-only"


def standard_time(raw, name):
    if not isinstance(raw.index, pd.DatetimeIndex):
        return None
    return ({"time": raw.index}, set(),
            "UTC, released wall clock interpreted as fixed US Eastern Standard Time (UTC-5), no daylight saving")


def standard_raw_frame(package, name, **kwargs):
    import fielddata
    return fielddata.load(package, **kwargs)


def standard_view(package, unit, **kwargs):
    from fielddata._standard import canonical_unit, from_raw, raw_frame
    name = canonical_unit(package, unit)
    years = kwargs.pop("years", None)
    years = systems()["years"].iloc[0] if years is None else sorted(int(year) for year in years)
    if not years:
        raise ValueError("ppl: no annual ESS files selected or held")
    frames = [from_raw(package, name, raw_frame(package, name, years=[year], **kwargs))
              for year in years]
    result = pd.concat(frames, ignore_index=True, sort=False) if len(frames) > 1 else frames[0]
    result.attrs = frames[0].attrs.copy()
    tiers = list(dict.fromkeys(result["data_tier"]))
    if len(tiers) > 1:
        result.attrs.pop("data_tier")
        result.attrs["data_tiers"] = tiers
    return result


def standard_systems_status(table):
    table["data_tier"] = "max-min (2017-2021), pack-only (2022 onward)"

# Verified-copy hooks (fielddata/processed.py reads these; moved from shared code in row 38).
def copy_raw_frames(package, unit, chunksize, engine):
    import fielddata
    return (fielddata.load(package, years=[year]) for year, _ in _ess_files())


def copy_build_frames(package, unit, chunksize):
    import fielddata
    return (fielddata.load(package, years=[year]) for year, _ in _ess_files()), False


def copy_source_paths():
    return [path for _, path in _ess_files()]
