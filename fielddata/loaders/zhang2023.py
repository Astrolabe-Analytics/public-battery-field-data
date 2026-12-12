"""Loader for the zhang2023 charging-snippet release (tar.gz archives of torch pickles).

Processed release: the authors removed abnormal data at or near battery failures (paper p. 3), scaled and
shifted the total voltage by a random float, and masked or encoded the metadata (SI Note 2). Values are
returned as released: `volt` is not a physical voltage, current is negative while charging, SOC is the BMS
value and `label` is the metadata string "10" or "00". See zhang2023_SCHEMA.md.
"""
from __future__ import annotations

from fielddata.loaders import _snippets

_PACKAGE = "zhang2023"
COLUMNS = _snippets.COLUMNS


def systems():
    """One row per released vehicle: archive, car id, label and snippet count (from the committed index)."""
    return _snippets.systems(_PACKAGE)


def iter_snippets(archive):
    """Yield (member, array, metadata) for every snippet in one archive; the fast way to use the whole release."""
    return _snippets.iter_snippets(_PACKAGE, archive)


def load(unit, clean=False):
    """Load all snippets of one vehicle ("<archive stem>:<car>"); streams its archive. ``clean`` has no effect."""
    return _snippets.load(_PACKAGE, unit, clean=clean)


def standard(unit, **kwargs):
    """Common view of charging snippets; encoded volt is never called pack_voltage."""
    from fielddata._standard import standard as view
    return view(_PACKAGE, unit, **kwargs)

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
STANDARD_TIER = "session"
NATIVE_CURRENT_SIGN = "charge negative (observed)"
STANDARD_MAPPING = {"current": ("pack_current", -1), "soc": ("soc", 1),
                    "max_single_volt": ("cell_v_max", 1), "min_single_volt": ("cell_v_min", 1),
                    "max_temp": ("temp_max", 1), "min_temp": ("temp_min", 1)}

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"unit": "battery_brand1:1"}
QUICKSTART_PLOT = ("max_single_volt", "timestamp")

# from fielddata/counting.py
UNIT_RULE = (lambda s: int((s["snippets"] > 0).sum()), "labeled vehicles with at least one snippet")

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
from fielddata.loaders._snippets import standard_stream, standard_time  # noqa: E402

# Verified-copy hooks (fielddata/processed.py reads these; moved from shared code in row 38).
from fielddata.loaders._snippets import copy_build  # noqa: E402

COPY_ONE_FILE_PER_UNIT = True  # one Parquet file per unit (row 38 repack); 128-row snippets made tiny parts
