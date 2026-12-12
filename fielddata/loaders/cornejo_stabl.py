"""Original Cornejo/STABL field, validation and reference measurements.

The archive is read in place. Auxiliary recordings are selected explicitly.
See cornejo_stabl_SCHEMA.md for the source-defined channel meanings.
"""
from __future__ import annotations

import io
from pathlib import PurePosixPath
import re
import zipfile

import pandas as pd

from fielddata.loaders._base import directory, finish

PACKAGE = "cornejo_stabl"
ARCHIVE = "martincornejo/BatteryRecursiveGPs.jl-v0.1.0.zip"
FIELD_RECORDINGS = (
    "cycles/cell_voltages", "cycles/cell_soc", "cycles/module_voltage",
    "cycles/module_current_average", "cycles/module_current_rms",
    "cycles/battery_temperature", "cycles/derating_currents",
)
AUXILIARY_RECORDINGS = (
    "cycles/oscilloscope_p1_m9",
    "validation/combined_log_20260131_200948",
    "validation/combined_log_20260201_181000",
    "validation/reference_ocv",
)
CELL_PATTERN = re.compile(r"cell_voltage_(\d+)_(\d+)_(\d+)_(\d+)")


def _zip() -> zipfile.ZipFile:
    return zipfile.ZipFile(directory(PACKAGE) / ARCHIVE)


def _relative(archive: zipfile.ZipFile) -> dict[str, str]:
    roots = {name.split("/")[0] for name in archive.namelist() if "/" in name}
    if len(roots) != 1:
        raise ValueError(f"{PACKAGE}: expected one publisher archive root, got {sorted(roots)}")
    root = roots.pop() + "/"
    return {name.removeprefix(root): name for name in archive.namelist() if not name.endswith("/")}


def release_files() -> list[str]:
    with _zip() as archive:
        return sorted(_relative(archive))


def source(name: str) -> str:
    """Read an author README, licence or code file, not a measurement table."""
    if name.startswith("yuasa/data/"):
        raise ValueError("Use load() for measurement tables.")
    with _zip() as archive:
        return archive.read(_relative(archive)[name]).decode("utf-8-sig")


def load(recording="cycles/cell_voltages", clean: bool = False) -> pd.DataFrame:
    """Read one publisher table without resampling, joining or changing values."""
    name = "yuasa/data/" + recording
    with _zip() as archive:
        members = _relative(archive)
        matches = [key for key in members if key == name or key in (name + ".csv", name + ".parquet")]
        if len(matches) != 1:
            raise ValueError(f"{PACKAGE}: unknown or ambiguous recording {recording!r}")
        name = matches[0]
        content = io.BytesIO(archive.read(members[name]))
    suffix = PurePosixPath(name).suffix
    if suffix == ".csv":
        frame = pd.read_csv(content)
    elif suffix == ".parquet":
        frame = pd.read_parquet(content)
    else:
        raise ValueError(f"{PACKAGE}: unsupported measurement table {name!r}")
    for column in ("_time", "timestamp_utc"):
        if column in frame:
            frame[column] = pd.to_datetime(frame[column], utc=True)
    return finish(frame, PACKAGE, clean, 0, recording=recording)


def cells() -> pd.DataFrame:
    """Map measured logical-cell channels to phase/module/board/cell indices."""
    columns = load().columns
    rows = []
    for column in columns:
        if column == "_time":
            continue
        match = CELL_PATTERN.fullmatch(column)
        if match is None:
            raise ValueError(f"{PACKAGE}: unrecognized cell-voltage channel {column!r}")
        phase, module, board, cell = map(int, match.groups())
        if phase not in range(1, 4) or module not in range(1, 10) or board != 1 or cell not in range(1, 13):
            raise ValueError(f"{PACKAGE}: unexpected cell indices in {column!r}")
        rows.append({"channel": column, "phase": phase, "module": module, "board": board,
                     "cell": cell, "module_id": f"P{phase}M{module}", "physical_cells": 2})
    if not rows:
        raise ValueError(f"{PACKAGE}: no logical-cell voltage channels")
    return pd.DataFrame(rows).sort_values(["phase", "module", "board", "cell"]).reset_index(drop=True)


def systems() -> pd.DataFrame:
    """One MMC battery system, not one unit per module or reference recording."""
    channels = cells()
    return pd.DataFrame([{"unit": "system", "modules": channels["module_id"].nunique(),
                          "logical_cells": len(channels),
                          "physical_cells": int(channels["physical_cells"].sum())}])


def standard(unit="system", *, module="P1M1", clean: bool = False) -> pd.DataFrame:
    """One module's asynchronous field signals, charge positive, without interpolation.

    The MMC has no common battery current or fixed series pack voltage. Module
    quantities therefore retain module names, rather than masquerading as pack signals.
    """
    if unit not in (None, "system"):
        raise ValueError(f"{PACKAGE}: the only system unit is 'system'")
    match = re.fullmatch(r"P([1-3])M([1-9])", module)
    if match is None:
        raise ValueError(f"{PACKAGE}: invalid module {module!r}")
    phase, position = map(int, match.groups())
    frames = []
    for recording, prefix, target, factor in [
        ("module_current_average", "module_average_current", "module_current", -1),
        ("module_voltage", "module_voltage", "module_voltage", 1),
        ("battery_temperature", "battery_sensor_temperature", "temperature", 1),
    ]:
        raw = load("cycles/" + recording, clean=clean)
        native = f"{prefix}_{phase}_{position}" + ("_1" if target == "temperature" else "")
        frame = raw.set_index("_time")[[native]].rename(columns={native: target}) * factor
        if not frame.index.is_unique:
            raise ValueError(f"{PACKAGE}: duplicate timestamps in {recording}")
        frames.append(frame)
    raw = load(clean=clean).set_index("_time")
    columns = [f"cell_voltage_{phase}_{position}_1_{cell}" for cell in range(1, 13)]
    if not raw.index.is_unique:
        raise ValueError(f"{PACKAGE}: duplicate cell-voltage timestamps")
    frames.append(raw[columns].rename(columns={column: f"cell_v_{n:03d}" for n, column in enumerate(columns, 1)}))
    frame = pd.concat(frames, axis=1).sort_index()
    frame.index.name = "timestamp"
    return finish(frame, PACKAGE, clean, 0, unit="system", module=module, current_sign="charge positive",
                  native_current_sign="discharge positive", interpolation="none")

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"recording": "cycles/cell_voltages"}
QUICKSTART_PLOT = ("cell_voltage_1_1_1_1", "_time")

# from fielddata/counting.py
UNIT_RULE = (len, "one MMC battery system; its 27 modules, oscilloscope and later reference measurements are not additional systems (paper p. 3 and p. 9)")
