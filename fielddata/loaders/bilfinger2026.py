"""Loader for the bilfinger2026 mediaTUM release (vehicle-level charging, discharging and rest recordings plus laboratory reference cells).

Raw by default. `clean=True` masks two out-of-range values found only in `VW_ID3_FTM_8A_CEE7_Balancing`:
pack voltage `U` == 1023.5 V (157 rows; the 108s pack tops out near 454 V) and current `I` == 166272.14 A
(65 rows). Both come in runs of one to four rows between normal readings and cannot be measurements. Other
single-row spikes in that file (a cell voltage of 5.094 V, `SOC` 101.6 %, `pack_temp_0` 87.0 or 87.5 C)
are left as released and are described in bilfinger2026_SCHEMA.md.
"""
from __future__ import annotations

from fielddata.loaders import _bilfinger

_PACKAGE = "bilfinger2026"

_CLEAN_RULES = {
    "U": lambda s: s == 1023.5,
    "I": lambda s: s == 166272.14,
}


def systems():
    """One row per released recording file, with its kind (vehicle, laboratory cell or half-cell) and vehicle."""
    return _bilfinger.systems(_PACKAGE)


def load(unit, clean=False):
    """Load one recording by file stem, as released; clean=True masks U == 1023.5 V and I == 166272.14 A (see module docstring)."""
    return _bilfinger.load(_PACKAGE, unit, clean=clean, rules=_CLEAN_RULES)

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
NATIVE_CURRENT_SIGN = "charge positive on charge records; discharge negative"
STANDARD_MAPPING = {"I": ("pack_current", 1), "U": ("pack_voltage", 1), "SOC": ("soc", 1),
                    "time_ms": ("elapsed_time_s", 0.001), "time_s": ("elapsed_time_s", 1),
                    "time_min": ("elapsed_time_s", 60), "time_h": ("elapsed_time_s", 3600)}

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"unit": "Cupra_204_JB_8A_CEE7_C45"}
QUICKSTART_PLOT = ("U", None)

# from fielddata/fetch.py
FETCH_DOCUMENTED_MANUAL = True
FETCH_MANUAL_NOTES = ["data.zip is the \"Download all\" zip of the mediaTUM data-server share linked from the record."]

# from fielddata/counting.py
UNIT_RULE = (lambda s: s["vehicle"].dropna().nunique(), "distinct vehicles among vehicle files")
UNIT_SHARED_NOTE = "Its VW ID.3 and Tesla Model 3 are the bilfinger2024 vehicles."

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
from fielddata.loaders._bilfinger import standard_column, standard_mapping_adjust, standard_tier  # noqa: E402


def standard_systems_status(table):
    _bilfinger.standard_systems_status(table)
