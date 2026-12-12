"""Loader for the Changan 300-vehicle raw telemetry (split archive RAW_DATA.z01 + RAW_DATA.zip).

The archive is served as a two-volume split zip whose members are one RAR per vehicle, each holding one CSV.
This loader streams a vehicle straight out of the split archive (inflate, then un-RAR, then CSV) without
unpacking 72 GB to disk. Needs libarchive (``libarchive-c``) for the RAR layer.
"""
from __future__ import annotations

import io
import os
import re
import struct
import zlib

import pandas as pd

from fielddata.loaders._base import check_unit, directory, finish, mask_values

_PACKAGE = "changan"
_PARTS = ("raw/RAW_DATA.z01", "raw/RAW_DATA.zip")
# A pack or cell voltage of exactly 0 V cannot be a measurement of a live pack. Two kinds of row carry it
# (raw data, vin1 to vin3 in full, source audit 2026-10-04): chargestatus 0 with the whole BMS block at zero
# (169 rows in vin2, 421 in vin3) and chargestatus 255 with totalcurrent exactly -1000 A, soc 4 and maximum
# temperature -40 C (51, 55 and 22 rows). A current of exactly -1000 A occurs only in those 0 V rows, so it is a
# fill value, not a measurement, and is masked too. Neither code is documented by the publisher.
_ZERO_RULES = {c: (lambda s: s == 0) for c in ("totalvoltage", "minvoltagebattery", "maxvoltagebattery")}
_ZERO_RULES["totalcurrent"] = lambda s: s == -1000


def _parts():
    return [directory(_PACKAGE) / p for p in _PARTS]


def _members():
    """Central directory of the split zip: {vehicle: (member, method, disk, offset)}."""
    zmain = _parts()[1]
    size = os.path.getsize(zmain)
    with open(zmain, "rb") as handle:
        handle.seek(max(0, size - 70000))
        tail = handle.read()
        k = tail.rfind(b"PK\x06\x06")
        cd_size, cd_off = struct.unpack("<IQHHIIQQQQ", tail[k:k + 56])[-2:]
        handle.seek(cd_off)
        cd = handle.read(cd_size)
    out, p = {}, 0
    while cd[p:p + 4] == b"PK\x01\x02":
        (_, _, _, _, meth, _, _, _, csz, usz, nl, el, cl, disk, _, _, off) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        name = cd[p + 46:p + 46 + nl].decode()
        extra, q = cd[p + 46 + nl:p + 46 + nl + el], 0
        while q < len(extra):
            hid, hs = struct.unpack("<HH", extra[q:q + 4])
            data, r = extra[q + 4:q + 4 + hs], 0
            if hid == 1:  # zip64 extended information
                r += 8 if usz == 0xFFFFFFFF else 0
                r += 8 if csz == 0xFFFFFFFF else 0
                if off == 0xFFFFFFFF:
                    off = struct.unpack("<Q", data[r:r + 8])[0]
                    r += 8
                if disk == 0xFFFF:
                    disk = struct.unpack("<I", data[r:r + 4])[0]
            q += 4 + hs
        if name.lower().endswith(".rar"):
            match = re.search(r"(vin\d+)", name)
            out[match.group(1) if match else os.path.basename(name)] = (name, meth, disk, off)
        p += 46 + nl + el + cl
    return out


class _Inflated(io.RawIOBase):
    """Read-only stream of one member's decompressed bytes, continuing across the volume boundary."""

    def __init__(self, parts, disk, offset, method):
        self._files = [open(p, "rb") for p in parts[disk:]]
        self._i = 0
        f = self._files[0]
        f.seek(offset)
        nl, el = struct.unpack("<HH", f.read(30)[26:30])
        f.seek(offset + 30 + nl + el)
        self._z = zlib.decompressobj(-15) if method == 8 else None
        self._buf = b""

    def readable(self):
        return True

    def _raw(self, n):
        while self._i < len(self._files):
            data = self._files[self._i].read(n)
            if data:
                return data
            self._i += 1
        return b""

    def readinto(self, b):
        while not self._buf:
            raw = self._raw(1 << 20)
            if not raw:
                if self._z is not None:
                    self._buf = self._z.flush()
                    self._z = None
                    if self._buf:
                        break
                return 0
            self._buf = self._z.decompress(raw) if self._z is not None else raw
            if self._z is not None and self._z.eof:
                self._i = len(self._files)
        n = min(len(b), len(self._buf))
        b[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n

    def close(self):
        for f in self._files:
            f.close()
        super().close()


class _Blocks(io.RawIOBase):
    def __init__(self, blocks):
        self._it, self._buf = iter(blocks), b""

    def readable(self):
        return True

    def readinto(self, b):
        while not self._buf:
            try:
                self._buf = bytes(next(self._it))
            except StopIteration:
                return 0
        n = min(len(b), len(self._buf))
        b[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n


class ArrowParseUnsupported(ValueError):
    """The text holds a construct the pyarrow path cannot reproduce exactly; reread with pandas."""


def _pandas_typed(table, start):
    """Convert all-string columns with the type pandas read_csv infers for the same chunk."""
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc

    columns = {}
    for name, column in zip(table.column_names, table.columns):
        nulls = column.null_count
        if nulls == len(column):
            columns[name] = np.full(len(column), np.nan)
            continue
        try:
            integers = pc.cast(column, pa.int64())
        except pa.ArrowInvalid:
            integers = None
        if integers is not None:
            columns[name] = (integers.to_numpy(zero_copy_only=False) if not nulls
                             else pc.cast(integers, pa.float64()).to_numpy(zero_copy_only=False))
            continue
        try:
            floats = pc.cast(column, pa.float64())
        except pa.ArrowInvalid:
            floats = None
        if floats is not None:
            columns[name] = floats.to_numpy(zero_copy_only=False)
            continue
        if name not in _STRING_COLUMNS:
            raise ArrowParseUnsupported(f"changan {name}: text outside the known string columns")
        # pandas can return mixed float and str objects when some cells hold one plain number.
        if not pc.all(pc.match_substring(pc.drop_null(column), "~")).as_py():
            raise ArrowParseUnsupported(f"changan {name}: per-cell string without a separator")
        text = np.asarray(column.to_numpy(zero_copy_only=False), dtype=object)
        if nulls:
            text[pc.is_null(column).to_numpy(zero_copy_only=False)] = np.nan
        columns[name] = text
    return pd.DataFrame(columns, index=pd.RangeIndex(start, start + table.num_rows))


_STRING_COLUMNS = {"batteryvoltage", "probetemperatures"}


def _quoted_block(block, names):
    """Tokenize a block holding quotes with pandas itself, as text, for the shared type inference."""
    import pyarrow as pa

    if any(line.count(b'"') % 2 for line in block.split(b"\n")):
        raise ArrowParseUnsupported("changan: quoted field spans lines")
    frame = pd.read_csv(io.BytesIO(block), header=None, names=names, dtype=str)
    if len(frame.columns) != len(names):
        raise ArrowParseUnsupported("changan: quoted block has a different column count")
    return pa.Table.from_pandas(frame, preserve_index=False,
                                schema=pa.schema([(n, pa.string()) for n in names]))


def _arrow_chunks(text, chunksize, block_size=64 << 20):
    """Multithreaded pyarrow parse, re-cut to the same chunks and types as pd.read_csv(chunksize=...).

    Whole lines are read here and parsed from memory, so pyarrow's threads never call back into Python.
    Blocks holding quotes, which pyarrow and pandas unquote differently, are tokenized by pandas as text.
    """
    import csv
    import pyarrow as pa
    import pyarrow.csv as pacsv
    from pandas._libs.parsers import STR_NA_VALUES

    header = text.readline().decode("utf-8-sig")
    names = next(csv.reader([header]))
    if len(set(names)) != len(names) or any(not n for n in names):
        raise ArrowParseUnsupported("changan: duplicate or empty header names")
    options = dict(
        read_options=pacsv.ReadOptions(column_names=names, use_threads=True, block_size=8 << 20),
        parse_options=pacsv.ParseOptions(quote_char=False, newlines_in_values=False),
        convert_options=pacsv.ConvertOptions(column_types={n: pa.string() for n in names},
                                             null_values=sorted(STR_NA_VALUES), strings_can_be_null=True))
    carry, pending, rows, start = b"", [], 0, 0
    while True:
        data = text.read(block_size)
        if data:
            buffer = carry + data
            cut = buffer.rfind(b"\n") + 1
            if not cut:
                carry = buffer
                continue
            block, carry = buffer[:cut], buffer[cut:]
        else:
            block, carry = carry, b""
        if block.strip():
            try:
                if b'"' in block:
                    table = _quoted_block(block, names)
                else:
                    table = pacsv.read_csv(pa.BufferReader(block), **options)
            except pa.ArrowInvalid as error:
                raise ArrowParseUnsupported(f"changan: pyarrow could not parse a row ({error})") from error
            pending.append(table)
            rows += table.num_rows
            while rows >= chunksize:
                table = pa.concat_tables(pending)
                yield _pandas_typed(table.slice(0, chunksize), start)
                start += chunksize
                rest = table.slice(chunksize)
                pending, rows = [rest], rest.num_rows
        if not data:
            break
    if rows:
        yield _pandas_typed(pa.concat_tables(pending), start)


def fleet():
    """The committed per-vehicle summary fleet_meta.csv (derived by the collection from the raw files)."""
    return pd.read_csv(directory(_PACKAGE) / "fleet_meta.csv")


def systems():
    """One row per vehicle RAR in the split archive (300), keyed vin1 to vin300."""
    rows = [{"unit": k, "member": v[0], "volume": _PARTS[v[2]], "offset": v[3]} for k, v in _members().items()]
    return pd.DataFrame(rows).sort_values("unit", key=lambda s: s.str[3:].astype(int)).reset_index(drop=True)


def load(unit, nrows=None, chunksize=None, clean=False, engine="pandas"):
    """Stream one vehicle's raw 0.1 Hz CSV out of the split archive.

    Columns as released (SI Table 2 of the paper): terminaltime (relative seconds, adjusted by the publisher for
    privacy, no calendar date; rows are randomly ordered, so sort by terminaltime), soc (BMS estimate), speed,
    totalodometer, chargestatus (1 = charging, 3 = discharging; other codes undocumented), totalvoltage,
    totalcurrent (positive = discharging, negative = charging), min/maxvoltagebattery, min/maxtemperaturevalue,
    and the ``~``-separated per-cell strings batteryvoltage and probetemperatures (see ``expand``). A whole vehicle is
    up to about 3 GB of text: pass ``nrows`` or ``chunksize`` (returns an iterator). ``clean=True`` masks
    exact-zero pack and cell-extreme voltages and a totalcurrent of exactly -1000 A (the fill value that appears
    only in 0 V rows with chargestatus 255), one value at a time. ``engine="arrow"`` (chunked reads only) parses
    with pyarrow's multithreaded reader and returns the same chunks, values and types as pandas, or raises
    ``ArrowParseUnsupported`` when the text holds anything that path cannot reproduce exactly.
    """
    import libarchive
    if engine not in {"pandas", "arrow"} or (engine == "arrow" and (chunksize is None or nrows is not None)):
        raise ValueError("engine must be 'pandas', or 'arrow' with chunksize and without nrows")
    members = _members()
    name = check_unit(unit, list(members), _PACKAGE)
    member, method, disk, offset = members[name]
    raw = io.BufferedReader(_Inflated(_parts(), disk, offset, method), buffer_size=1 << 20)

    def frames():
        with libarchive.stream_reader(raw) as archive:
            for entry in archive:
                if entry.pathname.lower().endswith(".csv"):
                    text = io.BufferedReader(_Blocks(entry.get_blocks()), buffer_size=1 << 20)
                    if engine == "arrow":
                        reader = _arrow_chunks(text, chunksize)
                    else:
                        reader = pd.read_csv(text, nrows=nrows, chunksize=chunksize)
                    for chunk in ([reader] if chunksize is None else reader):
                        masked = mask_values(chunk, _ZERO_RULES) if clean else 0
                        yield finish(chunk, _PACKAGE, clean, masked, unit=name, member=member)
                    return

    if chunksize is not None:
        return frames()
    return next(frames())


def expand(frame: pd.DataFrame, column: str = "batteryvoltage") -> pd.DataFrame:
    """Split a ``~``-separated per-cell string column into one numeric column per cell."""
    parts = frame[column].astype(str).str.split("~", expand=True)
    parts.columns = [f"{column}_{i + 1}" for i in range(parts.shape[1])]
    return parts.apply(pd.to_numeric, errors="coerce")

# Values and hooks that shared fielddata code reads for this release (docs/DESIGN_RULES.md rule 1).
# Moved here from the shared modules in row 38, 2026-12-09; behaviour unchanged.

# from fielddata/_standard.py
STANDARD_TIER = "per-cell"
NATIVE_CURRENT_SIGN = "discharge positive (SI Table 2)"
STANDARD_MAPPING = {"totalcurrent": ("pack_current", -1), "totalvoltage": ("pack_voltage", 1),
                    "terminaltime": ("elapsed_time_s", 1), "soc": ("soc", 1),
                    "maxvoltagebattery": ("cell_v_max", 1),
                    "minvoltagebattery": ("cell_v_min", 1), "maxtemperaturevalue": ("temp_max", 1),
                    "mintemperaturevalue": ("temp_min", 1)}

# from fielddata/quickstart.py
QUICKSTART_ARGS = {"unit": "vin1", "nrows": 200_000, "clean": True}
QUICKSTART_PLOT = ("totalvoltage", "terminaltime")

# from fielddata/fetch.py
FETCH_MANUAL_NOTES = ["the two files are one split zip of about 74 GB (RAW_DATA.z01 51.5 GB, RAW_DATA.zip 22.8 GB); check you have the space first.",
                      "save both in a subfolder named raw inside the folder in step 3 (create it), and do not unzip them."]

# from fielddata/doctor.py
REQUIRED_FILES = ["raw/RAW_DATA.z01", "raw/RAW_DATA.zip"]
NEEDS_RAR = True

# from fielddata/counting.py
UNIT_RULE = (len, "one RAR per vehicle")

# Standard-view hooks (fielddata/_standard.py reads these; moved from shared code in row 38).
def standard_expand(raw, name, result):
    from fielddata._standard import _plain_decimal_cells
    expanded = set()
    for source, prefix, count in (("batteryvoltage", "cell_v", 96), ("probetemperatures", "temp", 32)):
        if source not in raw:
            continue
        values = raw[source].astype("string")
        fast = _plain_decimal_cells(values, count)
        if fast is not None:
            for index, column in enumerate(fast):
                result[f"{prefix}_{index + 1:03d}"] = pd.Series(column, index=raw.index)
            result[f"source__{source}"] = values.where(pd.Series(False, index=raw.index))
            expanded.add(source)
            continue
        present = values.dropna()
        if not present.empty and not present.str.count("~").eq(count - 1).all():
            raise ValueError(f"changan {name}: unexpected sensor count in {source}")
        parts = values.str.split("~", expand=True).reindex(columns=range(count)).astype("string")
        normalized = parts.apply(lambda column: column.str.replace(r'^[\\"]+|[\\"]+$', "", regex=True))
        changed_rows = (parts.notna() & parts.ne(normalized)).any(axis=1)
        for index in range(count):
            converted = pd.to_numeric(normalized[index], errors="coerce")
            changed_rows |= parts[index].notna() & converted.isna()
            result[f"{prefix}_{index + 1:03d}"] = converted
        result[f"source__{source}"] = values.where(changed_rows)
        expanded.add(source)
    return expanded

# Verified-copy hooks (fielddata/processed.py reads these; moved from shared code in row 38).
def copy_raw_frames(package, unit, chunksize, engine):
    from fielddata._standard import canonical_unit
    # Per-chunk type inference must match the 25k chunks that the build and the existing copies use.
    return load(canonical_unit(package, unit), chunksize=min(chunksize, 25_000), engine=engine)


def copy_build_frames(package, unit, chunksize):
    import fielddata
    return fielddata.load(package, unit=unit, chunksize=min(chunksize, 25_000)), False
