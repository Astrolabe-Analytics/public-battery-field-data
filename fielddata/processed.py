"""Rebuildable layer 2 storage, with content-verified inputs and per-unit manifests.

Run ``python -m fielddata.processed [release ...]``. All data stays on the configured SSD.
"""
from __future__ import annotations

import argparse
import ast
import csv
import copy
import hashlib
import json
from numbers import Integral
import os
import runpy
import subprocess
import sys
import uuid
import logging
import time
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pyarrow.compute as pc

import fielddata
from fielddata._standard import PACKAGES, canonical_unit, from_raw, raw_frame
from fielddata.config import data_root, _load as local_config
from fielddata import _release
from fielddata.registry import metadata

ROOT = Path(__file__).resolve().parents[1]
FORMAT_VERSION = 1
CONVERTER_VERSION = 2
PART_TARGET_ROWS = 500_000
PART_TARGET_BYTES = 256 * 1024 ** 2
ROW_GROUP_ROWS = 100_000
MAX_UNIT_PARTS = 2_000
MIN_AVERAGE_PART_ROWS = 100_000
LOG = logging.getLogger(__name__)
_WARNED_ORIGINALS: set[str] = set()


def copy_policy(package: str) -> str:
    """Return the documented typical-unit original-read policy, not the copy state."""
    with Path(__file__).with_name("copy_policy.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            if row["release"] == package:
                if row["policy"] not in {"small", "large"}:
                    raise ValueError(f"{package}: invalid copy policy {row['policy']!r}")
                return row["policy"]
    raise ValueError(f"{package}: no copy policy recorded")


def loader_hash(package: str, root: Path = ROOT) -> str:
    """Fingerprint only the code and registry entries this release's loading reaches.

    The release's loader module is hashed whole, with its schema note and side CSVs. Shared fielddata code
    contributes only the top-level definitions reached from that loader and from the standard mapping entry points,
    its own registry entry, and its own row of package-keyed tables. Adding or editing another release's loader,
    registry entry or table row therefore leaves this fingerprint unchanged. processed.py itself is versioned by
    CONVERTER_VERSION, as before.
    """
    root = Path(root)
    key = (str(root.resolve()), package, _tree_signature(root / "fielddata"))
    if key not in _FINGERPRINTS:
        _FINGERPRINTS[key] = _Fingerprint(root, package).digest()
    return _FINGERPRINTS[key]


def _tree_signature(directory: Path) -> tuple:
    """Cheap change detection for the fingerprint cache, using stats Windows returns with each listing."""
    found, pending = [], [str(directory)]
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name != "__pycache__":
                        pending.append(entry.path)
                elif entry.name.endswith((".py", ".md", ".csv")):
                    stat = entry.stat()
                    found.append((entry.path, stat.st_mtime_ns, stat.st_size))
    return tuple(sorted(found))


_FINGERPRINTS: dict = {}
_FINGERPRINT_ROOTS = (("fielddata._standard", ("raw_frame", "from_raw", "canonical_unit")),
                      ("fielddata", ("_loader",)))
_FINGERPRINT_SKIP = frozenset({"fielddata.processed"})
_REGISTRY = "fielddata.registry"
_PACKAGE_NAMES = frozenset({"package", "package_id"})


class _PackageCode(ast.NodeTransformer):
    """Prune only statically known package choices, retaining all runtime-dependent code."""

    def __init__(self, package):
        self.package = package

    def visit_Compare(self, node):
        if len(node.ops) != 1 or len(node.comparators) != 1:
            return self.generic_visit(node)
        left, right = node.left, node.comparators[0]
        if not (isinstance(left, ast.Name) and left.id in _PACKAGE_NAMES):
            return self.generic_visit(node)
        try:
            value = ast.literal_eval(right)
        except (ValueError, TypeError):
            return self.generic_visit(node)
        operation = node.ops[0]
        if isinstance(operation, ast.Eq):
            known = self.package == value
        elif isinstance(operation, ast.NotEq):
            known = self.package != value
        elif isinstance(operation, (ast.In, ast.NotIn)) and isinstance(value, (tuple, list, set, dict)):
            known = self.package in value
            if isinstance(operation, ast.NotIn):
                known = not known
        else:
            return self.generic_visit(node)
        return ast.copy_location(ast.Constant(known), node)

    def visit_BoolOp(self, node):
        values = []
        is_and = isinstance(node.op, ast.And)
        for value in node.values:
            value = self.visit(value)
            if isinstance(value, ast.Constant) and isinstance(value.value, bool):
                if value.value == is_and:
                    continue
                values.append(value)
                break
            values.append(value)
        if not values:
            return ast.copy_location(ast.Constant(is_and), node)
        if len(values) == 1:
            return values[0]
        node.values = values
        return node

    def visit_UnaryOp(self, node):
        node = self.generic_visit(node)
        if isinstance(node.op, ast.Not) and isinstance(node.operand, ast.Constant) \
                and isinstance(node.operand.value, bool):
            return ast.copy_location(ast.Constant(not node.operand.value), node)
        return node

    def visit_If(self, node):
        node.test = self.visit(node.test)
        if isinstance(node.test, ast.Constant) and isinstance(node.test.value, bool):
            chosen = node.body if node.test.value else node.orelse
            result = []
            for statement in chosen:
                visited = self.visit(statement)
                result.extend(visited if isinstance(visited, list) else [visited])
            return result
        return self.generic_visit(node)

    def visit_IfExp(self, node):
        node.test = self.visit(node.test)
        if isinstance(node.test, ast.Constant) and isinstance(node.test.value, bool):
            return self.visit(node.body if node.test.value else node.orelse)
        return self.generic_visit(node)


def _retained_source(node):
    """Retained code tokens and structure, independent of removed branch scaffolding."""
    if isinstance(node, ast.AST):
        if isinstance(node, (ast.Name, ast.Constant, ast.alias)) \
                and getattr(node, "_original_source", None) is not None:
            return [type(node).__name__, node._original_source]
        return [type(node).__name__, [[name, _retained_source(value)] for name, value in ast.iter_fields(node)]]
    if isinstance(node, list):
        return [_retained_source(value) for value in node]
    return node


class _Module:
    def __init__(self, name: str, path: Path, root: Path):
        self.name, self.path = name, path
        self.relative = path.relative_to(root).as_posix()
        self.package = path.name == "__init__.py"
        self.source = path.read_text(encoding="utf-8")
        self.lines = self.source.splitlines(keepends=True)
        self.byte_lines = [line.encode("utf-8") for line in self.lines]
        self.body = ast.parse(self.source).body
        self.specialized = {}
        for statement in self.body:
            for node in ast.walk(statement):
                if isinstance(node, (ast.Name, ast.Constant, ast.alias)):
                    node._original_source = self.source_segment(node)
        self.defines, self.mentions = {}, {}
        for index, statement in enumerate(self.body):
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defines.setdefault(statement.name, []).append(index)
                continue
            names = set()
            for node in ast.walk(statement):
                if isinstance(node, ast.Name):
                    names.add(node.id)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(node.name)
                elif isinstance(node, ast.alias):
                    names.add((node.asname or node.name).split(".")[0])
            for name in names:
                self.mentions.setdefault(name, []).append(index)

    def text(self, index: int) -> str:
        statement = self.body[index]
        start = min([statement.lineno, *(d.lineno for d in getattr(statement, "decorator_list", []))])
        return "".join(self.lines[start - 1:statement.end_lineno])

    def package_statement(self, index, package):
        key = (index, package)
        if key not in self.specialized:
            statement = copy.deepcopy(self.body[index])
            self.specialized[key] = _PackageCode(package).visit(statement)
        return self.specialized[key]

    def source_segment(self, node):
        if not hasattr(node, "end_lineno") or node.end_lineno is None:
            return None
        start, end = node.lineno - 1, node.end_lineno - 1
        if start == end:
            return self.byte_lines[start][node.col_offset:node.end_col_offset].decode("utf-8")
        return (self.byte_lines[start][node.col_offset:] + b"".join(self.byte_lines[start + 1:end]) +
                self.byte_lines[end][:node.end_col_offset]).decode("utf-8")


class _Fingerprint:
    """Static dependency closure over top-level statements of fielddata modules."""

    def __init__(self, root: Path, package: str):
        self.root, self.package = root, package
        self.loader_name = f"fielddata.loaders.{package.replace('-', '_')}"
        self.modules, self.statements, self.slices = {}, set(), set()
        self.used_symbols, self.used_modules, self.literals = set(), set(), set()
        self.registry_used = False

    def module(self, name: str):
        if not name.startswith("fielddata") or name in _FINGERPRINT_SKIP:
            return None
        if name not in self.modules:
            base = self.root.joinpath(*name.split("."))
            path = base.with_suffix(".py") if base.with_suffix(".py").is_file() else base / "__init__.py"
            self.modules[name] = _Module(name, path, self.root) if path.is_file() else None
        return self.modules[name]

    def is_module(self, name: str) -> bool:
        if name in _FINGERPRINT_SKIP or name == _REGISTRY:
            return True
        base = self.root.joinpath(*name.split("."))
        return name.startswith("fielddata") and (base.with_suffix(".py").is_file() or (base / "__init__.py").is_file())

    def aliases(self, module: _Module, nodes) -> tuple[dict, list]:
        """Names bound by imports, and every module those imports execute, without visiting anything yet."""
        found, imported = {}, []
        for node in nodes:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    head = alias.name.split(".")[0]
                    found[alias.asname or head] = ("module", alias.name if alias.asname else head)
                    parts = alias.name.split(".")
                    imported += [".".join(parts[:end]) for end in range(1, len(parts) + 1)]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = module.name.split(".")[:None if module.package else -1]
                    parts = parts[:len(parts) - (node.level - 1)]
                    base = ".".join(parts + ([node.module] if node.module else []))
                parts = base.split(".")
                imported += [".".join(parts[:end]) for end in range(1, len(parts) + 1)]
                for alias in node.names:
                    target = f"{base}.{alias.name}"
                    found[alias.asname or alias.name] = (("module", target) if self.is_module(target)
                                                         else ("symbol", base, alias.name))
        return found, imported

    def module_aliases(self, module: _Module) -> dict:
        if not hasattr(module, "aliases"):
            module.aliases, imported = self.aliases(module, [s for s in module.body
                                                             if isinstance(s, (ast.Import, ast.ImportFrom))])
            for name in imported:
                self.use_module(name)
        return module.aliases

    def use_module(self, name: str):
        if name in self.used_modules:
            return
        self.used_modules.add(name)
        if name == _REGISTRY:
            self.registry_used = True
            return
        module = self.module(name)
        if module is None:
            return
        for index, statement in enumerate(module.body):
            # Code run on import, not definitions or bindings, which are reached by name.
            if isinstance(statement, (ast.If, ast.For, ast.While, ast.Try, ast.With)) or (
                    isinstance(statement, ast.Expr) and not isinstance(statement.value, ast.Constant)):
                self.visit(module, index)

    def use_symbol(self, name: str, symbol: str):
        if (name, symbol) in self.used_symbols:
            return
        self.used_symbols.add((name, symbol))
        if name == _REGISTRY:
            # Registry data is hashed per release entry in digest(); only reached functions are hashed as code.
            self.registry_used = True
            module = self.module(name)
            for index in module.defines.get(symbol, []):
                self.visit(module, index)
            return
        module = self.module(name)
        if module is None:
            return
        aliases = self.module_aliases(module)
        if symbol in aliases:
            self.follow(aliases[symbol])
        table = self.package_table(module, symbol)
        if table is not None:
            for key in sorted(table["keys"]):
                value = table["values"].get(key)
                text = ast.get_source_segment(module.source, value) if value is not None else "<absent>"
                self.slices.add((module.relative, symbol, key, text))
                if value is not None:
                    self.references(module, aliases, value)
            return
        for index in sorted(set(module.defines.get(symbol, []) + module.mentions.get(symbol, []))):
            self.visit(module, index)

    def follow(self, target):
        if target[0] == "module":
            self.use_module(target[1])
        else:
            self.use_module(target[1])
            self.use_symbol(target[1], target[2])

    def package_table(self, module: _Module, symbol: str):
        """A dict literal read only by this release's key can be hashed by that key's entry alone."""
        indices = set(module.defines.get(symbol, []) + module.mentions.get(symbol, []))
        if len(indices) != 1:
            return None
        statement = module.body[indices.pop()]
        if not (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name) and statement.targets[0].id == symbol
                and isinstance(statement.value, ast.Dict) and statement.value.keys
                and all(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in statement.value.keys)):
            return None
        keys = {self.package}

        def key_of(node):
            if isinstance(node, ast.Name) and node.id in _PACKAGE_NAMES:
                return self.package
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                return node.value
            return None

        for other in module.body:
            if other is statement:
                continue
            parents = {child: node for node in ast.walk(other) for child in ast.iter_child_nodes(node)}
            for node in ast.walk(other):
                if not (isinstance(node, ast.Name) and node.id == symbol):
                    continue
                parent = parents.get(node)
                grand = parents.get(parent)
                if isinstance(parent, ast.Subscript) and parent.value is node and isinstance(node.ctx, ast.Load) \
                        and isinstance(parent.ctx, ast.Load) and key_of(parent.slice) is not None:
                    keys.add(key_of(parent.slice))
                elif isinstance(parent, ast.Attribute) and parent.attr == "get" and isinstance(grand, ast.Call) \
                        and grand.func is parent and grand.args and key_of(grand.args[0]) is not None:
                    keys.add(key_of(grand.args[0]))
                elif isinstance(parent, ast.Compare) and parent.comparators == [node] \
                        and len(parent.ops) == 1 and isinstance(parent.ops[0], (ast.In, ast.NotIn)) \
                        and key_of(parent.left) is not None:
                    keys.add(key_of(parent.left))
                else:
                    return None
        for path in (self.root / "fielddata").rglob("*.py"):
            if "__pycache__" in path.parts or path == module.path:
                continue
            text = path.read_text(encoding="utf-8")
            if symbol in text and module.name.rsplit(".", 1)[-1] in text:
                return None
        values = {k.value: v for k, v in zip(statement.value.keys, statement.value.values)}
        return {"keys": keys, "values": values}

    def references(self, module: _Module, aliases: dict, node):
        parents = {child: parent for parent in ast.walk(node) for child in ast.iter_child_nodes(parent)}
        loader_code = module.name.startswith("fielddata.loaders.")
        for item in ast.walk(node):
            if loader_code and isinstance(item, ast.Constant) and isinstance(item.value, str):
                self.literals.add(item.value)
            if not isinstance(item, ast.Name):
                continue
            chain, current = [item.id], item
            while isinstance(parents.get(current), ast.Attribute) and parents[current].value is current:
                current = parents[current]
                chain.append(current.attr)
            if chain[0] in aliases:
                target = aliases[chain[0]]
            elif chain[0] in module.defines or chain[0] in module.mentions:
                target = ("symbol", module.name, chain[0])
            else:
                continue
            for attribute in chain[1:]:
                if target[0] != "module":
                    break
                self.use_module(target[1])
                nested = f"{target[1]}.{attribute}"
                target = ("module", nested) if self.is_module(nested) else ("symbol", target[1], attribute)
            self.follow(target)

    def visit(self, module: _Module, index: int):
        if (module.name, index) in self.statements:
            return
        self.statements.add((module.name, index))
        statement = module.package_statement(index, self.package)
        if isinstance(statement, list):
            statement = ast.Module(body=statement, type_ignores=[])
        nested, imported = self.aliases(module, [n for n in ast.walk(statement)
                                                 if isinstance(n, (ast.Import, ast.ImportFrom))])
        aliases = {**self.module_aliases(module), **nested}
        for name in imported:
            self.use_module(name)
        self.references(module, aliases, statement)

    def digest(self) -> str:
        loader = self.module(self.loader_name)
        if loader is None:
            raise KeyError(f"no loader module for {self.package!r}")
        self.used_modules.add(self.loader_name)
        for index in range(len(loader.body)):
            self.visit(loader, index)
        for name, symbols in _FINGERPRINT_ROOTS:
            self.use_module(name)
            for symbol in symbols:
                self.use_symbol(name, symbol)
        digest = hashlib.sha256(b"loader fingerprint v3 package branches\n")
        files = [loader.path, loader.path.with_name(loader.path.stem + "_SCHEMA.md"),
                 *sorted(loader.path.parent.glob(loader.path.stem + "*.csv"))]
        for path in files:
            if path.is_file():
                digest.update(path.relative_to(self.root).as_posix().encode() + b"\0" + path.read_bytes())
        for name, index in sorted(self.statements, key=lambda item: (self.modules[item[0]].relative, item[1])):
            if name == self.loader_name:
                continue
            module = self.modules[name]
            statement = module.package_statement(index, self.package)
            if statement == []:
                continue
            digest.update(f"\0statement {module.relative}\0".encode() +
                          json.dumps(_retained_source(statement), ensure_ascii=True).encode())
        for relative, symbol, key, text in sorted(self.slices):
            digest.update(f"\0table {relative} {symbol}[{key!r}]\0{text}".encode())
        if self.registry_used:
            registry = runpy.run_path(str(self.root / "fielddata" / "registry.py"))
            admitted, candidates = registry["PACKAGES"], registry["CANDIDATES"]
            for key in sorted({self.package} | (self.literals & (set(admitted) | set(candidates)))):
                entry = admitted.get(key, candidates.get(key))
                digest.update(b"\0registry\0" + json.dumps({"key": key, "admitted": key in admitted, "entry": entry},
                                                           sort_keys=True, default=repr).encode())
        return digest.hexdigest()


class ColumnStats:
    """Exact scalar column counts and envelopes, with absent columns counted as null."""

    def __init__(self):
        self.rows = 0
        self.columns = {}

    def add(self, frame):
        if isinstance(frame, (pa.Table, pa.RecordBatch)):
            table = frame
        else:
            table = pa.Table.from_pandas(frame, preserve_index=False)
        n = table.num_rows
        for name in set(self.columns) - set(table.column_names):
            self.columns[name]["nulls"] += n
        for name in table.column_names:
            column = table[name]
            valid = pc.drop_null(column)
            if pa.types.is_floating(column.type):
                valid = pc.filter(valid, pc.invert(pc.is_nan(valid)))
            count = len(valid)
            if count:
                bounds = pc.min_max(valid).as_py()
                lo, hi = bounds["min"], bounds["max"]
                if isinstance(lo, (pd.Timestamp,)) or hasattr(lo, "isoformat"):
                    lo, hi = lo.isoformat(), hi.isoformat()
            else:
                lo = hi = None
            old = self.columns.setdefault(name, {"count": 0, "nulls": self.rows, "min": None, "max": None})
            old["count"] += count
            old["nulls"] += n - count
            if lo is not None:
                old["min"] = lo if old["min"] is None else min(old["min"], lo)
                old["max"] = hi if old["max"] is None else max(old["max"], hi)
        self.rows += n


def _read_ahead(frames, depth=2):
    """Yield loader frames while a thread reads the next ones; native parsers release the GIL meanwhile."""
    import queue
    import threading

    items = queue.Queue(maxsize=depth)
    stop = threading.Event()
    done = object()

    def produce():
        try:
            for frame in frames:
                while not stop.is_set():
                    try:
                        items.put(frame, timeout=0.5)
                        break
                    except queue.Full:
                        continue
                if stop.is_set():
                    return
            items.put(done)
        except BaseException as error:  # handed to the consumer, which re-raises it
            items.put(error)

    thread = threading.Thread(target=produce, name="raw-read-ahead", daemon=True)
    thread.start()
    try:
        while True:
            item = items.get()
            if item is done:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        stop.set()
        # During interpreter shutdown the producer can no longer take the GIL, so waiting would hang.
        while thread.is_alive() and not sys.is_finalizing():
            try:
                items.get(timeout=0.5)
            except queue.Empty:
                pass
        if hasattr(frames, "close") and not thread.is_alive():
            frames.close()


def raw_frames(package: str, unit, *, chunksize=100_000, engine="pandas"):
    """Use existing parsers and mappings, bounded for the large releases.

    A release whose whole-unit raw frame would be too large defines ``copy_raw_frames(package, unit, chunksize,
    engine)`` in its loader, returning raw-loader frames in source order. ``engine="arrow"`` is passed to releases
    that support pyarrow parsing; where a release's arrow parse can fail part-way (``ArrowParseUnsupported``,
    which can arrive after some frames were yielded), callers restart with pandas.
    """
    hook = _release.value(package, "copy_raw_frames")
    frames = hook(package, unit, chunksize, engine) if hook is not None else [raw_frame(package, unit)]
    for raw in _read_ahead(iter(frames) if isinstance(frames, list) else frames):
        yield from_raw(package, unit, raw)


def ready_manifest(package: str, unit) -> dict:
    """Check verified provenance and file signatures without rescanning raw contents."""
    manifest = _read_manifest(package, unit)
    if manifest.get("package") != package or manifest.get("unit") != str(unit):
        raise StaleProcessed(f"{package} {unit}: manifest identity mismatch")
    if not manifest.get("verified"):
        raise StaleProcessed(f"{package} {unit}: copy lacks full column-stat verification")
    if manifest["code_version"].get("loader_sha256") != loader_hash(package):
        raise StaleProcessed(f"{package} {unit}: loader hash changed")
    if manifest.get("clean") is not False:
        raise StaleProcessed(f"{package} {unit}: copy is not raw-after-conversion")
    _assert_unchanged(package, manifest["sources"])
    directory = unit_directory(package, unit)
    if not manifest["parts"] or sum(p["rows"] for p in manifest["parts"]) != manifest["rows"]:
        raise StaleProcessed(f"{package} {unit}: invalid part row counts")
    for part in manifest["parts"]:
        path = directory / part["file"]
        if not path.resolve().is_relative_to(directory.resolve()):
            raise StaleProcessed(f"{package} {unit}: invalid part path")
        if not path.is_file() or path.stat().st_size != part["bytes"]:
            raise StaleProcessed(f"{package} {unit}: missing or damaged part {part['file']}")
    return manifest


def iter_load(package: str, unit, *, chunksize=100_000, manifest=None, columns=None):
    """Read verified parts in source order, restoring each part's standard metadata."""
    if chunksize < 1:
        raise ValueError("chunksize must be positive")
    manifest = ready_manifest(package, unit) if manifest is None else manifest
    for part in manifest["parts"]:
        with pq.ParquetFile(unit_directory(package, unit) / part["file"]) as parquet:
            selected = None if columns is None else [c for c in columns if c in part["columns"]]
            for batch in parquet.iter_batches(batch_size=chunksize, columns=selected):
                frame = batch.to_pandas()
                frame.attrs = part.get("attrs", {}).copy()
                yield frame


def preferred_frames(package: str, unit, *, chunksize=100_000, fallback=None, allow_original=False):
    """Prefer verified copies, with an optional local large-release guard.

    ``allow_original=True`` explicitly forces one original read and always logs it.
    Selection happens before yielding rows. Output read errors never trigger replay.
    """
    command = f"python -m fielddata.processed {package} --force"
    if allow_original:
        LOG.warning("%s %s: allow_original=True, explicitly reading original files. "
                    "Build a verified Parquet copy with: %s", package, unit, command)
        yield from (fallback() if fallback else raw_frames(package, unit, chunksize=chunksize))
        return
    try:
        manifest = ready_manifest(package, unit)
    except (StaleProcessed, OSError, KeyError, ValueError) as error:
        large = copy_policy(package) == "large"
        strict = local_config().get("require_verified_copy_for_large", False)
        if not isinstance(strict, bool):
            raise ValueError("require_verified_copy_for_large must be true or false") from error
        message = (f"{package} {unit}: no usable verified Parquet copy ({error}). "
                   f"Build or replace the verified copy with: {command}")
        if strict and large:
            raise StaleProcessed(message + ". For a one-off original read, set allow_original=True.") from error
        if (large or (unit_directory(package, unit) / "manifest.json").exists()) and package not in _WARNED_ORIGINALS:
            LOG.warning("%s. Reading original files instead, which may be slow.", message)
            _WARNED_ORIGINALS.add(package)
        yield from (fallback() if fallback else raw_frames(package, unit, chunksize=chunksize))
    else:
        yield from iter_load(package, unit, chunksize=chunksize, manifest=manifest)


def producing_version(package: str) -> dict:
    version = code_version()
    loader = Path(fielddata._loader(package).__file__)
    revision = subprocess.run(["git", "log", "-1", "--format=%H", "--", str(loader)],
                              cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()
    version.update(loader_sha256=loader_hash(package), loader_git_hash=revision,
                   converter_version=CONVERTER_VERSION)
    return version


def certify_existing(package: str, unit, *, sources, version, memory_guard=None, engine="pandas") -> dict:
    """Compare every existing value envelope against a fresh bounded loader pass before reuse."""
    manifest = _read_manifest(package, unit)
    if manifest.get("clean") is not False:
        raise StaleProcessed(f"{package} {unit}: existing copy is cleaned")
    # Check old output integrity without pretending its old producer is the current one.
    validate(package, unit, sources=sources, version=manifest["code_version"])
    expected, actual = ColumnStats(), ColumnStats()
    for frame in raw_frames(package, unit, engine=engine):
        expected.add(frame)
        if memory_guard:
            memory_guard()
    for frame in iter_load(package, unit, manifest=manifest):
        actual.add(frame)
        if memory_guard:
            memory_guard()
    _assert_unchanged(package, sources)
    if expected.rows != actual.rows or expected.columns != actual.columns:
        raise StaleProcessed(f"{package} {unit}: existing copy differs from current loader row count or stats")
    manifest.update(code_version=version, verified=True, column_stats=expected.columns,
                    sources=sources, verification_basis="all rows and column stats against current raw loader")
    path = unit_directory(package, unit) / "manifest.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    temporary.replace(path)
    return manifest


class StaleProcessed(ValueError):
    """A processed copy does not match its source files, code or output checksums."""


def cache_root() -> Path:
    root = data_root()
    if root.drive.lower() == "c:":
        raise ValueError("Processed data and scratch space must not be written to C:")
    return root / "_processed"


def unit_directory(package: str, unit) -> Path:
    canonical_unit(package, unit)
    return cache_root() / package / f"unit={quote(str(unit), safe='')}"


def code_version() -> dict:
    files = sorted((ROOT / "fielddata").rglob("*.py"))
    files += sorted((ROOT / "fielddata" / "loaders").glob("*_SCHEMA.md"))
    files += sorted((ROOT / "fielddata" / "loaders").glob("*.csv"))
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_bytes())
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True,
                              capture_output=True, text=True).stdout.strip()
    return {"revision": revision, "code_sha256": digest.hexdigest(), "format_version": FORMAT_VERSION,
            "pandas": pd.__version__, "pyarrow": pa.__version__}


def _hashes(path: Path, algorithms=("sha256",)) -> dict[str, str]:
    hashes = {name: hashlib.new(name) for name in algorithms}
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            for digest in hashes.values():
                digest.update(block)
    return {name: digest.hexdigest() for name, digest in hashes.items()}


def source_paths(package: str) -> list[Path]:
    """Only actual loader inputs, not other releases, weather or a release's separate side shares.

    Selection order: the release's row in processed_inputs.json, then its loader's ``copy_source_paths()`` (final
    paths) or ``copy_source_names(package, directory)`` (names under the data folder), then the registry's
    data_files patterns.
    """
    directory = data_root() / metadata(package)["data_directory"]
    with Path(__file__).with_name("processed_inputs.json").open(encoding="utf-8") as stream:
        recipe = json.load(stream).get(package, {})
    loader = _release.module(package)
    if "files" in recipe:
        names = recipe["files"]
    elif hasattr(loader, "copy_source_paths"):
        return loader.copy_source_paths()
    elif hasattr(loader, "copy_source_names"):
        names = loader.copy_source_names(package, directory)
    else:
        patterns = metadata(package).get("data_files", [])
        if not patterns:
            raise ValueError(f"{package}: registry does not declare loader input files")
        names = []
        for pattern in patterns:
            if " through " in pattern:
                raise ValueError(f"{package}: unsupported data-file range {pattern!r}")
            for path in directory.glob(pattern):
                if path.is_file() and ".git" not in path.parts:
                    names.append(path.relative_to(directory).as_posix())
    paths = [directory / name for name in names if (directory / name).is_file()]
    if "suffixes" in recipe:
        paths = [path for path in paths if path.suffix.lower() in recipe["suffixes"]]
    if not paths:
        raise FileNotFoundError(f"{package}: no loader input files held")
    return sorted(dict.fromkeys(paths))


def verify_sources(package: str) -> list[dict]:
    """Fresh hashes and sizes compared with publisher references or committed holding snapshots."""
    paths = source_paths(package)
    if not paths:
        raise FileNotFoundError(f"{package}: no loader input files held")
    directory = data_root() / metadata(package)["data_directory"]
    with (ROOT / "fielddata" / "reference_checksums.csv").open(encoding="utf-8", newline="") as handle:
        references = {row["file"]: row for row in csv.DictReader(handle) if row["package"] == package}
    with (ROOT / "reports" / "verify_log.csv").open(encoding="utf-8", newline="") as handle:
        snapshots = {row["file"]: row for row in csv.DictReader(handle) if row["package"] == package}
    result = []
    for path in paths:
        name = "data/" + path.relative_to(directory).as_posix()
        reference = references.get(name, {})
        snapshot = snapshots.get(name, {})
        expected = {}
        algorithm = reference.get("algorithm")
        if algorithm in hashlib.algorithms_available and reference.get("publisher_value"):
            expected[algorithm] = reference["publisher_value"]
        own_sha256 = metadata(package).get("own_sha256", {}).get(path.relative_to(directory).as_posix())
        if not expected and own_sha256:
            expected["sha256"] = own_sha256
        if not expected:
            for item in snapshot.get("measured", "").split():
                if ":" in item:
                    key, value = item.split(":", 1)
                    if key in hashlib.algorithms_available:
                        expected[key] = value
            if not expected and snapshot.get("algorithm") in hashlib.algorithms_available:
                expected[snapshot["algorithm"]] = snapshot["measured"]
        if not expected:
            raise ValueError(f"{package} {name}: no committed checksum to verify against")
        before = path.stat()
        size = reference.get("bytes_when_recorded")
        try:
            expected_size = int(size) if size else None
        except (TypeError, ValueError):
            expected_size = None
        if expected_size is None and snapshot.get("bytes"):
            expected_size = int(snapshot["bytes"])
        if expected_size and before.st_size != expected_size:
            raise ValueError(f"{package} {name}: size mismatch, expected {expected_size}, found {before.st_size}")
        measured = _hashes(path, sorted({"sha256", *expected}))
        if any(measured[key] != value for key, value in expected.items()):
            raise ValueError(f"{package} {name}: checksum mismatch")
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError(f"{package} {name}: source changed while hashing")
        result.append({"file": name, "bytes": after.st_size, "sha256": measured["sha256"],
                       "mtime_ns": after.st_mtime_ns, "reference": "publisher" if reference.get("publisher_value") else "held snapshot"})
    return result


def _source_content(sources: list[dict]) -> list[dict]:
    return [{key: row[key] for key in ("file", "bytes", "sha256")} for row in sources]


def _same_code(left: dict, right: dict) -> bool:
    if "loader_sha256" in left and "loader_sha256" in right:
        return all(left.get(key) == right.get(key)
                   for key in ("loader_sha256", "converter_version", "format_version"))
    return all(left.get(key) == right.get(key) for key in ("code_sha256", "format_version", "pandas", "pyarrow"))


def _read_manifest(package: str, unit) -> dict:
    path = unit_directory(package, unit) / "manifest.json"
    if not path.exists():
        raise StaleProcessed(f"{package} {unit}: no processed manifest, run python -m fielddata.processed {package}")
    return json.loads(path.read_text(encoding="utf-8"))


def validate(package: str, unit, *, sources=None, version=None) -> dict:
    """Validate fresh source content, producing code and every saved output part."""
    manifest = _read_manifest(package, unit)
    sources = verify_sources(package) if sources is None else sources
    version = code_version() if version is None else version
    if manifest["package"] != package or manifest["unit"] != str(unit):
        raise StaleProcessed(f"{package} {unit}: manifest identity mismatch")
    if not _same_code(manifest["code_version"], version):
        raise StaleProcessed(f"{package} {unit}: producing code changed")
    if _source_content(manifest["sources"]) != _source_content(sources):
        raise StaleProcessed(f"{package} {unit}: source content changed")
    directory = unit_directory(package, unit)
    if not manifest["parts"]:
        raise StaleProcessed(f"{package} {unit}: manifest has no output parts")
    for part in manifest["parts"]:
        path = directory / part["file"]
        if not path.resolve().is_relative_to(directory.resolve()):
            raise StaleProcessed(f"{package} {unit}: invalid part path")
        if not path.is_file() or path.stat().st_size != part["bytes"] or _hashes(path)["sha256"] != part["sha256"]:
            raise StaleProcessed(f"{package} {unit}: missing or damaged part {part['file']}")
        parquet = pq.read_metadata(path)
        if parquet.num_rows != part["rows"] or parquet.schema.names != part["columns"]:
            raise StaleProcessed(f"{package} {unit}: part shape disagrees with manifest")
    if sum(part["rows"] for part in manifest["parts"]) != manifest["rows"]:
        raise StaleProcessed(f"{package} {unit}: total rows disagree with manifest")
    return manifest


def load(package: str, unit, *, month: str | None = None, verify_sources_now=False) -> pd.DataFrame:
    """Read a processed unit, checking code, input stat signatures and output hashes.

    ``verify_sources_now=True`` also rehashes original files. Builds always rehash them.
    """
    manifest = _read_manifest(package, unit)
    if verify_sources_now:
        manifest = validate(package, unit)
    else:
        _assert_unchanged(package, manifest["sources"])
        manifest = validate(package, unit, sources=manifest["sources"])
    directory = unit_directory(package, unit)
    frames = []
    for part in manifest["parts"]:
        if month is not None and month not in part.get("months", [part["month"]]):
            continue
        frame = pd.read_parquet(directory / part["file"])
        if month is not None and part["month"] == "mixed":
            months = frame["time"].dt.strftime("%Y-%m").fillna("undated")
            frame = frame.loc[months.eq(month)]
        if not frame.empty:
            frames.append(frame)
    if not frames:
        raise ValueError(f"{package} {unit}: no processed partition {month}")
    result = pd.concat(frames, ignore_index=True)
    result.attrs = {"package": package, "unit": str(unit), "processed_manifest": manifest}
    return result


class _Writer:
    def __init__(self, package: str, unit: str, sources: list[dict], version: dict):
        self.package, self.unit = package, unit
        self.directory = unit_directory(package, unit)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.sources, self.version = sources, version
        self.parts: list[dict] = []
        self.rows = 0
        self.generation = uuid.uuid4().hex
        self.stats = ColumnStats()
        self.started = time.perf_counter()
        self._pending = []
        self._pending_rows = 0
        self._schema = None
        self._attrs = None
        self._parquet = None
        self._part_rows = 0
        self._part_bytes = 0
        self._months = set()
        self._invalid = 0
        self.generation_directory = self.directory / f"generation={self.generation}"
        # A release whose loader sets COPY_ONE_FILE_PER_UNIT keeps each unit in one Parquet file (one part).
        self.one_file = bool(_release.value(package, "COPY_ONE_FILE_PER_UNIT", False))

    def _check_parts(self, count, rows):
        if count > MAX_UNIT_PARTS:
            raise StaleProcessed(f"{self.package} {self.unit}: part-count guard exceeds {MAX_UNIT_PARTS}")
        if count > 1 and rows / count < MIN_AVERAGE_PART_ROWS:
            raise StaleProcessed(
                f"{self.package} {self.unit}: average part holds fewer than {MIN_AVERAGE_PART_ROWS} rows")

    def _close_part(self):
        if self._parquet is None:
            return
        self._parquet.close()
        self._parquet = None
        path = self._path
        months = sorted(self._months)
        self.parts.append({"file": path.relative_to(self.directory).as_posix(),
                           "month": months[0] if len(months) == 1 else "mixed", "months": months,
                           "rows": self._part_rows, "bytes": path.stat().st_size,
                           "sha256": _hashes(path)["sha256"], "columns": self._schema.names,
                           "attrs": self._attrs, "invalid_time_rows": self._invalid})
        self._part_rows = self._part_bytes = self._invalid = 0
        self._months = set()

    def _flush(self):
        if not self._pending_rows:
            return
        table = pa.concat_tables(self._pending)
        self._pending = []
        self._pending_rows = 0
        if self._parquet is None:
            self._check_parts(len(self.parts) + 1, self.rows)
            self.generation_directory.mkdir(parents=True, exist_ok=True)
            self._path = self.generation_directory / f"part-{len(self.parts):06d}.parquet"
            self._parquet = pq.ParquetWriter(self._path, self._schema, compression="zstd")
        self._parquet.write_table(table, row_group_size=ROW_GROUP_ROWS)
        self._part_rows += table.num_rows
        self._part_bytes += table.nbytes
        if "time" in table.column_names:
            times = table["time"].to_pandas()
            self._months.update(times.dt.strftime("%Y-%m").fillna("undated").unique())
            self._invalid += int(times.isna().sum())
        else:
            self._months.add("undated")
        if self.one_file:
            return
        if self._part_rows >= PART_TARGET_ROWS and self._part_bytes >= PART_TARGET_BYTES:
            self._close_part()
        elif self._part_rows >= 1_000_000:
            self._close_part()

    def abort(self):
        """Close incomplete output without publishing it or deleting any generation."""
        if self._parquet is not None:
            self._parquet.close()
            self._parquet = None
        self._pending = []
        self._pending_rows = 0

    def append(self, frame: pd.DataFrame):
        if frame.empty:
            return
        frame = frame.copy()
        encodings = dict(frame.attrs.get("source_value_encodings", {}))
        for column in frame.select_dtypes(include="object").columns:
            values = frame[column].dropna()
            types = {type(value).__name__ for value in values}
            if len(types) <= 1:
                continue
            if types <= {"int", "str"}:
                def encode(value):
                    if pd.isna(value):
                        return None
                    if isinstance(value, str):
                        return json.dumps({"type": "str", "value": value}, ensure_ascii=False)
                    if isinstance(value, Integral):
                        return json.dumps({"type": "int", "value": int(value)})
                    raise TypeError(f"{column}: unsupported mixed source value {type(value).__name__}")

                frame[column] = frame[column].map(encode).astype("string")
                encodings[column] = "JSON tagged int/string values; decode each non-null string to restore value and type"
        if encodings:
            frame.attrs["source_value_encodings"] = encodings
        self.stats.add(frame)
        table = pa.Table.from_pandas(frame, preserve_index=False)
        if self._schema is not None and (
                not table.schema.equals(self._schema) or frame.attrs != self._attrs):
            self._flush()
            self._close_part()
        self._schema, self._attrs = table.schema, frame.attrs.copy()
        self.rows += len(frame)
        self.invalid_time_rows = getattr(self, "invalid_time_rows", 0) + (
            int(frame["time"].isna().sum()) if "time" in frame else 0)
        for offset in range(0, len(frame), ROW_GROUP_ROWS):
            chunk = table.slice(offset, ROW_GROUP_ROWS)
            self._pending.append(chunk)
            self._pending_rows += chunk.num_rows
            if self._pending_rows >= ROW_GROUP_ROWS:
                self._flush()

    def finish(self, *, memory_guard=None) -> dict:
        self._flush()
        self._close_part()
        if not self.parts:
            raise ValueError(f"{self.package} {self.unit}: no data, processed copy not created")
        self._check_parts(len(self.parts), self.rows)
        actual = ColumnStats()
        for part in self.parts:
            with pq.ParquetFile(self.directory / part["file"]) as parquet:
                for batch in parquet.iter_batches(batch_size=100_000):
                    actual.add(batch)
                    if memory_guard:
                        memory_guard()
        if actual.rows != self.stats.rows or actual.columns != self.stats.columns:
            raise StaleProcessed(f"{self.package} {self.unit}: Parquet row count or column stats differ from input")
        manifest = {"package": self.package, "unit": self.unit, "rows": self.rows, "clean": False,
                    "code_version": self.version, "sources": self.sources, "parts": self.parts,
                    "invalid_time_rows": getattr(self, "invalid_time_rows", 0),
                    "column_stats": self.stats.columns, "verified": True,
                    "conversion_seconds": time.perf_counter() - self.started}
        temporary = self.directory / f"manifest-{self.generation}.tmp"
        temporary.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
        temporary.replace(self.directory / "manifest.json")
        return manifest


def _assert_unchanged(package: str, sources: list[dict]):
    directory = data_root() / metadata(package)["data_directory"]
    for source in sources:
        stat = (directory / source["file"].removeprefix("data/")).stat()
        if (stat.st_size, stat.st_mtime_ns) != (source["bytes"], source["mtime_ns"]):
            raise ValueError(f"{package} {source['file']}: source changed during build")


def _append_summary(row: dict):
    path = cache_root() / "build_summary.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=("package", "unit", "status", "rows", "reason"))
        if not exists:
            writer.writeheader()
        writer.writerow(row)


def build(package: str, *, units=None, force=False, chunksize=250_000) -> pd.DataFrame:
    """Build all supported units, skipping content-verified complete units on restart.

    Known blocks and label-only units are reported and skipped. Unexpected errors are reported and raised.
    A release's loader may define ``copy_build(package, table, pending, *, sources, version, record, chunksize)`` to
    build its pending units in one grouped pass, or ``copy_build_frames(package, unit, chunksize)`` returning
    ``(frames, standardized)`` for one unit; otherwise each unit is converted from its whole raw-loader frame.
    """
    table = fielddata.standard_systems(package)
    if units is not None:
        requested = {str(unit) for unit in units}
        missing = requested - set(table["unit"])
        if missing:
            raise ValueError(f"{package}: unknown units {sorted(missing)}")
        table = table[table["unit"].isin(requested)]
    rows, pending = [], []

    def record(unit, status, count=0, reason=""):
        row = {"package": package, "unit": unit, "status": status, "rows": count, "reason": reason}
        rows.append(row)
        _append_summary(row)
        print(f"{package} {unit}: {status} {reason}", flush=True)

    for row in table.itertuples():
        if row.standard_status != "supported":
            record(row.unit, row.standard_status, reason=row.standard_reason)
            continue
        pending.append(row.unit)
    if not pending:
        return pd.DataFrame(rows)
    sources = verify_sources(package)
    version = producing_version(package)
    pending = []
    for row in table.itertuples():
        if row.standard_status != "supported":
            continue
        if not force:
            try:
                manifest = validate(package, row.unit, sources=sources, version=version)
            except StaleProcessed:
                pass
            else:
                record(row.unit, "reused", manifest["rows"])
                continue
        pending.append(row.unit)
    grouped = _release.value(package, "copy_build")
    if grouped is not None:
        grouped(package, table, pending, sources=sources, version=version, record=record, chunksize=chunksize)
    else:
        frames_hook = _release.value(package, "copy_build_frames")
        for unit in pending:
            try:
                writer = _Writer(package, unit, sources, version)
                if frames_hook is not None:
                    frames, standardized = frames_hook(package, unit, chunksize)
                else:
                    frames, standardized = [raw_frame(package, unit)], False
                for raw in frames:
                    writer.append(raw if standardized else from_raw(package, unit, raw))
                _assert_unchanged(package, sources)
                manifest = writer.finish()
                record(unit, "built", manifest["rows"])
            except Exception as error:
                record(unit, "failed", reason=str(error))
                raise
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="*", choices=PACKAGES)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--unit", action="append", help="Limit a single-release build to named units")
    args = parser.parse_args()
    packages = args.packages or PACKAGES
    if args.unit and len(packages) != 1:
        parser.error("--unit requires exactly one release")
    for package in packages:
        build(package, units=args.unit, force=args.force)


if __name__ == "__main__":
    main()
