"""Loader for the evbattery charging-snippet release (tar.gz archives of torch pickles).

The publisher perturbed and interpolated average cell voltage, current and temperature, and randomly shifted
and scaled timestamps and mileage before release (paper arXiv:2201.12358v3, Sec. 3). Values are returned as
released: current is negative while charging, SOC is the BMS estimate, `capacity` is an engineers' label
(0 where unlabeled) and `label` is the metadata string "10" or "00". See evbattery_SCHEMA.md.
"""
from __future__ import annotations

from fielddata.loaders import _snippets

_PACKAGE = "evbattery"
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
    """Common view of charging snippets; volt is average cell voltage, not pack voltage."""
    from fielddata._standard import standard as view
    return view(_PACKAGE, unit, **kwargs)

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
STANDARD_TIER = "session"
NATIVE_CURRENT_SIGN = "charge negative (observed)"
STANDARD_MAPPING = {"volt": ("cell_v_mean", 1), "current": ("pack_current", -1), "soc": ("soc", 1),
                    "max_single_volt": ("cell_v_max", 1), "min_single_volt": ("cell_v_min", 1),
                    "max_temp": ("temp_max", 1), "min_temp": ("temp_min", 1)}

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"unit": "battery_dataset1:0"}
QUICKSTART_PLOT = ("volt", "timestamp")

# from fielddata/counting.py
UNIT_RULE = (lambda s: int((s["snippets"] > 0).sum()) - int(((s["snippets"] > 0) & (s["archive"] == "battery_dataset3.tar.gz")).sum()),
             "labeled vehicles with at least one snippet, less the 49 dataset 3 vehicles, which are zhang2023 brand 2 vehicles and count there (home release, maintainer, 2026-10-16)")
UNIT_GROSS_RULE = (lambda s: int((s["snippets"] > 0).sum()), "all 464 labeled vehicles with at least one snippet, including the 49 of dataset 3, which are zhang2023 brand 2 vehicles")
UNIT_SHARED_NOTE = "Its 49 dataset 3 vehicles are zhang2023 brand 2 vehicles."

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
from fielddata.loaders._snippets import standard_stream, standard_time  # noqa: E402

# Verified-copy hooks (fielddata/processed.py reads these; moved from shared code in row 38).
from fielddata.loaders._snippets import copy_build  # noqa: E402

COPY_ONE_FILE_PER_UNIT = True  # one Parquet file per unit (row 38 repack); 128-row snippets made tiny parts
