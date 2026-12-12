"""Loader for the bilfinger2024 mediaTUM release (vehicle-level charging recordings, three VW logs and laboratory reference cells).

Raw by default. `clean` has no effect: no out-of-range or code values were found in this release
(audit 2026-10-04, see bilfinger2024_SCHEMA.md).
"""
from __future__ import annotations

from fielddata.loaders import _bilfinger

_PACKAGE = "bilfinger2024"


def systems():
    """One row per released recording file, with its kind (vehicle, vehicle raw log, laboratory cell or half-cell) and vehicle."""
    return _bilfinger.systems(_PACKAGE)


def load(unit, clean=False):
    """Load one recording by file stem, as released. clean has no effect."""
    return _bilfinger.load(_PACKAGE, unit, clean=clean)

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
NATIVE_CURRENT_SIGN = "charge positive (observed on charge records)"
STANDARD_MAPPING = {"I": ("pack_current", 1), "U": ("pack_voltage", 1), "SOC": ("soc", 1),
                    "time_ms": ("elapsed_time_s", 0.001), "time_s": ("elapsed_time_s", 1),
                    "time_min": ("elapsed_time_s", 60), "time_h": ("elapsed_time_s", 3600)}

# from fielddata/quickstart.py
# filled from systems(): first vehicle-kind unit
QUICKSTART_ARGS = {"unit": None}


def quickstart_args(args):
    """Fill the quickstart unit from systems(): the first vehicle-kind unit."""
    import fielddata
    units = fielddata.systems(_PACKAGE)
    args["unit"] = units.loc[units["kind"] == "vehicle", "unit"].iloc[0]
    return args


QUICKSTART_PLOT = ("U", None)

# from fielddata/fetch.py
FETCH_DOCUMENTED_MANUAL = True
FETCH_MANUAL_NOTES = ["data.zip is the \"Download all\" zip of the mediaTUM data-server share linked from the record."]

# from fielddata/counting.py
UNIT_RULE = (lambda s: s["vehicle"].dropna().nunique(), "distinct vehicles among vehicle files")

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
from fielddata.loaders._bilfinger import standard_column, standard_mapping_adjust, standard_tier  # noqa: E402


def standard_systems_status(table):
    _bilfinger.standard_systems_status(table)
