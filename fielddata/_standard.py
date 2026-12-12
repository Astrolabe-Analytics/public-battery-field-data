"""Layer 1 mappings. No cleaning, event inference, resampling or gap filling.

Shared code here never names a release (docs/DESIGN_RULES.md rule 1). Each release's own values and hooks live in
its loader module, ``fielddata/loaders/<release>.py``, and are read through ``fielddata._release``:

  STANDARD_TIER            data tier of every unit (default: inferred from the converted columns)
  NATIVE_CURRENT_SIGN      the release's own current sign, recorded in attrs (default "not yet established")
  STANDARD_MAPPING         {source column: (standard name, multiplier)}; unlisted author columns stay namespaced
  STANDARD_DEFAULT_UNIT    the unit used when none is given
  STANDARD_KEEP_COLUMNS    extra source columns kept under their own name rather than source__<name>
  RAW_UNIT_MAY_DIFFER      True when the raw frame's unit column is not the standard unit name
  standard_check_unit(name)                 raises when a unit name is not valid for the standard view
  standard_column(column, unit)             (standard name, multiplier) for a patterned column, or None
  standard_mapping_adjust(mapping)          final edit of the mapping, in place
  standard_tier(converted_columns, raw)     data tier when it depends on the frame
  standard_time(raw, name)                  ({column: values}, source time columns, time basis), or None for the
                                            general rules
  standard_value(raw, source, factor)       converted values of one mapped column, or None for source x factor
  standard_expand(raw, name, result)        adds expanded per-sensor columns to result; returns their source columns
  standard_raw_frame(package, name, **kw)   the raw-loader frame for one unit
  standard_stream(package, unit, **kw)      streaming standard view (iter_standard)
  standard_view(package, unit, **kw)        a special standard() call, or None for the general path
  standard_systems_units(table)             adds the unit column to systems() when it is not there
  standard_systems_status(table)            per-release tier and blocked/empty status of units
"""
from __future__ import annotations

import re
from collections.abc import Iterator

import numpy as np
import pandas as pd
from fielddata import _release
from fielddata.registry import PACKAGES as REGISTRY_PACKAGES

PACKAGES = tuple(REGISTRY_PACKAGES)
_TABLES = {"TIERS": "STANDARD_TIER", "NATIVE_SIGNS": "NATIVE_CURRENT_SIGN", "MAPPINGS": "STANDARD_MAPPING"}


def __getattr__(name):
    """TIERS, NATIVE_SIGNS and MAPPINGS: the per-release values collected from the loaders, keyed by release."""
    if name in _TABLES:
        return _release.table(_TABLES[name], PACKAGES)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class UnsupportedStandard(ValueError):
    """A known unit whose physical mapping is not established."""


def canonical_unit(package: str, unit) -> str:
    if package not in PACKAGES:
        raise ValueError(f"standard view is not implemented for {package}")
    if unit is None:
        default = _release.value(package, "STANDARD_DEFAULT_UNIT")
        if default is not None:
            return default
        import fielddata
        table = standard_systems(package)
        supported = table[table["standard_status"] == "supported"]
        if len(supported) == 1:
            return str(supported["unit"].iloc[0])
        raise ValueError(f"{package}: specify one unit")
    name = str(unit)
    check = _release.value(package, "standard_check_unit")
    if check is not None:
        check(name)
    return name


def mapping(package: str, raw: pd.DataFrame, unit: str) -> dict[str, tuple[str, float]]:
    """The reversible physical-column mapping, including released sensor channels."""
    loader = _release.module(package)
    table = getattr(loader, "STANDARD_MAPPING", {})
    result = {source: item for source, item in table.items() if source in raw}
    column_rule = getattr(loader, "standard_column", None)
    if column_rule is not None:
        for column in raw.columns:
            item = column_rule(column, unit)
            if item is not None:
                result[column] = item
    adjust = getattr(loader, "standard_mapping_adjust", None)
    if adjust is not None:
        adjust(result)
    return result


def _infer_tier(package: str, converted_columns: list[str], raw: pd.DataFrame) -> str:
    loader = _release.module(package)
    hook = getattr(loader, "standard_tier", None)
    if hook is not None:
        return hook(converted_columns, raw)
    tier = getattr(loader, "STANDARD_TIER", None)
    if tier is not None:
        return tier
    if "snippet" in raw.columns:
        return "session"
    if any(column.startswith("cell_v_") for column in converted_columns):
        return "per-cell"
    if any(column.startswith("temp_") for column in converted_columns):
        return "per-cell"
    if any(column in converted_columns for column in {"cell_v_max", "cell_v_min", "cell_v_mean", "temp_max", "temp_min"}):
        return "max-min"
    return "pack-only"


_PLAIN_NUMBER = r"-?[0-9]{1,15}(\.[0-9]+)?"
_CELL_POOL = None


def _plain_slice(array, count):
    """Parse one slice of non-null cell strings, or return None when any row is not plain numbers."""
    import pyarrow as pa
    import pyarrow.compute as pc

    row = f"^({_PLAIN_NUMBER}~)*{_PLAIN_NUMBER}$"
    if not (pc.all(pc.equal(pc.count_substring(array, "~"), count - 1)).as_py()
            and pc.all(pc.match_substring_regex(array, row)).as_py()):
        return None
    flat = pc.list_flatten(pc.split_pattern(array, "~"))
    integer = pc.invert(pc.match_substring(flat, ".")).to_numpy(zero_copy_only=False).reshape(-1, count)
    floats = pc.cast(flat, pa.float64()).to_numpy(zero_copy_only=False).reshape(-1, count)
    return floats, integer.all(axis=0)


def _plain_decimal_cells(values: pd.Series, count: int):
    """Split ``~`` cell strings when every field is a plain number, else return None.

    For such fields the general path strips nothing and parses every value, returning Int64 for a column whose
    values are all integers and Float64 otherwise. This vectorized path yields identical values and dtypes.
    Integers of at most 15 digits are exact in float64, so integer columns are taken from the float parse.
    Any other field, or any row without exactly ``count`` fields, falls back to the general path.
    """
    global _CELL_POOL
    import pyarrow as pa
    from concurrent.futures import ThreadPoolExecutor

    array = pa.array(values.to_numpy(dtype=object, na_value=None), type=pa.string())
    valid = array.is_valid().to_numpy(zero_copy_only=False)
    if not valid.any():
        return None
    present = array.drop_null()
    step = 20_000
    slices = [present.slice(start, step) for start in range(0, len(present), step)]
    if len(slices) > 1:
        # Arrow kernels release the GIL, so row slices parse in parallel.
        if _CELL_POOL is None:
            _CELL_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="cell-split")
        parsed = list(_CELL_POOL.map(lambda part: _plain_slice(part, count), slices))
    else:
        parsed = [_plain_slice(slices[0], count)]
    if any(part is None for part in parsed):
        return None
    integer_columns = np.logical_and.reduce([part[1] for part in parsed])
    missing = ~valid
    floats = np.zeros((len(array), count), dtype=np.float64)
    floats[valid] = np.concatenate([part[0] for part in parsed])
    return [pd.arrays.IntegerArray(floats[:, index].astype(np.int64), missing.copy()) if integer_columns[index]
            else pd.arrays.FloatingArray(floats[:, index].copy(), missing.copy()) for index in range(count)]


def from_raw(package: str, unit, raw: pd.DataFrame) -> pd.DataFrame:
    """Convert one raw-loader frame, without dropping rows or changing raw input."""
    name = canonical_unit(package, unit)
    if not isinstance(raw, pd.DataFrame):
        raise TypeError("from_raw requires one DataFrame, not a chunk iterator")
    loader = _release.module(package)
    if ("unit" in raw and not getattr(loader, "RAW_UNIT_MAY_DIFFER", False)
            and not raw["unit"].astype(str).eq(name).all()):
        raise ValueError(f"{package} {name}: raw frame contains another unit")
    result = {}
    conversions = mapping(package, raw, name)
    time_columns = set()
    time_hook = getattr(loader, "standard_time", None)
    handled = time_hook(raw, name) if time_hook is not None else None
    if handled is not None:
        items, time_columns, time_basis = handled
        result.update(items)
    elif isinstance(raw.index, pd.DatetimeIndex):
        time_basis = "raw loader DatetimeIndex"
        result["time"] = raw.index
    elif "time" in raw.columns and pd.api.types.is_datetime64_any_dtype(raw["time"]):
        result["time"] = raw["time"]
        time_columns = {"time"}
        time_basis = "raw loader time column"
    elif "date" in raw.columns and pd.api.types.is_datetime64_any_dtype(raw["date"]):
        result["time"] = raw["date"]
        time_columns = {"date"}
        time_basis = "released calendar time, timezone not stated"
    elif raw.index.name == "sample":
        result["source_sample_index"] = raw.index
        time_basis = "publisher file sample index; sample interval not stated"
    else:
        time_basis = "no standard time column from raw loader"
    value_hook = getattr(loader, "standard_value", None)
    for source, (target, factor) in conversions.items():
        value = value_hook(raw, source, factor) if value_hook is not None else None
        if value is None:
            value = raw[source] if factor == 1 else raw[source] * factor
        result[target] = value
    expand = getattr(loader, "standard_expand", None)
    expanded_columns = expand(raw, name, result) if expand is not None else set()
    keep = {"snippet", "charge_segment", "label", "mileage", "capacity", "session",
            *getattr(loader, "STANDARD_KEEP_COLUMNS", ())}
    for column in raw.columns:
        if (column not in conversions and column not in time_columns and column != "unit"
                and column not in expanded_columns):
            target = column if column in keep else f"source__{column}"
            result[target] = raw[column]
    result["unit"] = name
    tier = _infer_tier(package, list(result), raw)
    result["data_tier"] = tier
    result = pd.DataFrame(result, index=raw.index).reset_index(drop=True)
    result.attrs = {"package": package, "unit": name, "data_tier": tier, "time_basis": time_basis,
                    "current_sign": "charge positive",
                    "native_current_sign": getattr(loader, "NATIVE_CURRENT_SIGN", "not yet established"),
                    "clean": bool(raw.attrs.get("clean", False)), "standard_version": 1,
                    "units": {"pack_current": "A", "pack_voltage": "V", "cell_v_*": "V",
                              "soc": "%", "temp_*": "degC", "temperature": "degC", "pack_power": "kW",
                              "ac_power": "kW", "current_c_rate": "1/h", "power_c_rate": "1/h",
                              "balance_current_*": "A (release units may be undocumented)"}}
    return result


def raw_frame(package: str, unit, **kwargs) -> pd.DataFrame:
    import fielddata

    name = canonical_unit(package, unit)
    hook = _release.value(package, "standard_raw_frame")
    if hook is not None:
        return hook(package, name, **kwargs)
    return fielddata.load(package, unit=name, **kwargs)


def standardize(package: str, unit, raw: pd.DataFrame) -> pd.DataFrame:
    """Convert an existing single-unit loader frame without I/O or changing its values."""
    return from_raw(package, unit, raw)


def iter_standard(package: str, unit=None, *, archive=None, chunksize=250_000,
                  clean=False, signal="V_pack_bms") -> Iterator[pd.DataFrame]:
    """Stream source-order chunks of one unit, or complete snippets in one archive, where the release supports it."""
    if not isinstance(chunksize, int) or isinstance(chunksize, bool) or chunksize < 1:
        raise ValueError("chunksize must be a positive integer")
    stream = _release.value(package, "standard_stream")
    if stream is None:
        supported = [name for name in PACKAGES if _release.value(name, "standard_stream") is not None]
        raise ValueError(f"{package}: streaming standard view supports {', '.join(supported[:-1])} "
                         f"and {supported[-1]}")
    yield from stream(package, unit, archive=archive, chunksize=chunksize, clean=clean, signal=signal)


def combine_units(package: str, names: list, raw: pd.DataFrame, subset, what: str) -> pd.DataFrame:
    """Standard view of several units read in one raw call; ``subset(raw, name)`` selects one unit's rows."""
    frames = [standardize(package, name, subset(raw, name)) for name in names]
    if any(frame.empty for frame in frames):
        raise ValueError(f"{package}: bulk raw loader omitted a requested {what}")
    result = pd.concat(frames, ignore_index=True, sort=False)
    result.attrs = frames[0].attrs.copy()
    result.attrs.pop("unit")
    result.attrs["units_selected"] = names
    return result


def standard(package: str, unit=None, **kwargs) -> pd.DataFrame | Iterator[pd.DataFrame]:
    """Load one unit in the common view. Source-specific columns are retained with source__ names."""
    view = _release.value(package, "standard_view") if package in PACKAGES else None
    if view is not None:
        result = view(package, unit, **kwargs)
        if result is not None:
            return result
    name = canonical_unit(package, unit)
    return from_raw(package, name, raw_frame(package, name, **kwargs))


def standard_systems(package: str) -> pd.DataFrame:
    """Tag every released unit, including explicitly blocked and empty units."""
    import fielddata

    if package not in PACKAGES:
        raise ValueError(f"standard view is not implemented for {package}")
    loader = _release.module(package)
    table = fielddata.systems(package).copy()
    units = getattr(loader, "standard_systems_units", None)
    if units is not None:
        units(table)
    elif "unit" not in table.columns and "session" in table.columns:
        table["unit"] = table["session"].astype(str)
    elif "unit" not in table.columns and "system" in table.columns:
        table["unit"] = table["system"].astype(str)
    elif "unit" not in table.columns and "pack" in table.columns:
        table["unit"] = table["pack"].astype(str)
    elif "unit" not in table.columns and "window" in table.columns:  # one voltage snapshot per row
        table["unit"] = table["window"].astype(str)
    if "unit" not in table.columns:
        raise ValueError(f"{package}: systems() does not expose a unit column")
    table["unit"] = table["unit"].astype(str)
    table["data_tier"] = getattr(loader, "STANDARD_TIER", "pack-only")
    table["standard_status"] = "supported"
    table["standard_reason"] = ""
    if "snippets" in table:
        empty = table["snippets"] == 0
        table.loc[empty, "standard_status"] = "empty"
        table.loc[empty, "standard_reason"] = "label only, no released snippets"
    status = getattr(loader, "standard_systems_status", None)
    if status is not None:
        status(table)
    return table
