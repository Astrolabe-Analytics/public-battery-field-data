"""Loader for the bilfinger2025 mediaTUM release (low-power AC charges of 12 vehicles for a standard state-of-health
measurement procedure, plus four C/50 laboratory reference curves of the VW cell).

Raw by default. `clean=True` changes nothing: no placeholder or out-of-range codes have been documented for this
release (see bilfinger2025_SCHEMA.md). Feather files only, read straight from the unextracted data.zip.
"""
from __future__ import annotations

from fielddata.loaders import _bilfinger

_PACKAGE = "bilfinger2025"


def systems():
    """One row per released recording file, with its kind (vehicle or laboratory cell) and vehicle."""
    return _bilfinger.systems(_PACKAGE)


def load(unit, clean=False):
    """Load one recording by file stem, as released."""
    return _bilfinger.load(_PACKAGE, unit, clean=clean)

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
NATIVE_CURRENT_SIGN = "charge positive in observed charging records; mixed signs in one balancing file"
STANDARD_MAPPING = {"I": ("pack_current", 1), "U": ("pack_voltage", 1), "SOC": ("soc", 1),
                    "time_ms": ("elapsed_time_s", 0.001), "time_s": ("elapsed_time_s", 1),
                    "time_min": ("elapsed_time_s", 60), "time_h": ("elapsed_time_s", 3600)}

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"unit": "Tesla_Model_Y_JB_8A_CEE7_MI_2025"}
QUICKSTART_PLOT = ("U", None)

# from fielddata/fetch.py
FETCH_MANUAL_NOTES = ["data.zip is the \"Download all\" zip of the mediaTUM data-server share linked from the record (https://dataserv.ub.tum.de/index.php/s/m1765567, about 306 MB).",
                      "From a script the share's download needs its session cookie; without it the server returns a small stub, so check the size."]

# from fielddata/counting.py
# Vehicles already counted under bilfinger2024 or bilfinger2026 (names from fielddata.loaders._bilfinger.vehicle):
# the ID.3 and Model 3 recordings of 2021 to 2024 are identical to bilfinger2024's, and the Cupra Born carry the same
# licence-plate numbers as bilfinger2026's (scripts/checks/bilfinger2025_screen.py).
BILFINGER_HELD = {"VW ID.3", "Tesla Model 3 SR+", "Cupra 204", "Cupra 213", "Cupra 288", "Cupra 349", "Cupra 397"}
UNIT_RULE = (lambda s: len(set(s["vehicle"].dropna()) - BILFINGER_HELD), "distinct vehicles among vehicle files, less the VW ID.3, the Tesla Model 3 and the five Cupra Born already counted under bilfinger2024 and bilfinger2026 (maintainer, 2026-10-15)")
UNIT_GROSS_RULE = (lambda s: s["vehicle"].dropna().nunique(), "all 12 distinct vehicles, including the VW ID.3 and Tesla Model 3 of bilfinger2024 and the five Cupra Born of bilfinger2026")
UNIT_SHARED_NOTE = "7 of its 12 vehicles are bilfinger2024 and bilfinger2026 vehicles."

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
from fielddata.loaders._bilfinger import standard_column, standard_mapping_adjust, standard_tier  # noqa: E402


def standard_systems_status(table):
    _bilfinger.standard_systems_status(table, pack_only=r"Taycan.*AMS")
