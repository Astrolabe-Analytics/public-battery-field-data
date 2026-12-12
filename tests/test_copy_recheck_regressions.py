"""Regression tests for two faults found while re-checking and repacking the verified copies (checklist row 38).

1. The memory guard reads a process's lifetime peak, so a worker process reused after one large unit tripped the guard
   on every later unit. Every check script that guards on that peak must run each unit in a fresh process.
2. Some units' parts alternate between two schemas. Writing all parts into one file failed; the repack must start a new
   file at each schema change, as the copy writer does, and keep rows and column statistics equal.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from fielddata import processed
from scripts.checks import row38_recheck as recheck

CHECKS = Path(__file__).resolve().parents[1] / "scripts" / "checks"


def test_lifetime_peak_guard_runs_each_unit_in_a_fresh_process():
    users = []
    for path in sorted(CHECKS.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "peak_gib" not in text or "ProcessPoolExecutor(" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "ProcessPoolExecutor":
                users.append(path.name)
                fresh = [k for k in node.keywords if k.arg == "max_tasks_per_child"]
                assert fresh and ast.literal_eval(fresh[0].value) == 1, (
                    f"{path.name}: a reused worker carries its lifetime peak memory into the next unit's guard")
    assert "row38_recheck.py" in users


def _unit(tmp_path, monkeypatch, tables):
    monkeypatch.setattr(processed, "unit_directory", lambda package, unit: tmp_path)
    parts, stats = [], processed.ColumnStats()
    for number, table in enumerate(tables):
        name = f"part-{number:06d}.parquet"
        pq.write_table(table, tmp_path / name)
        stats.add(table)
        parts.append({"file": name, "rows": table.num_rows, "month": "2020-01", "columns": table.column_names,
                      "attrs": {}, "invalid_time_rows": 0, "bytes": (tmp_path / name).stat().st_size,
                      "sha256": processed._hashes(tmp_path / name)["sha256"]})
    return {"parts": parts, "rows": stats.rows, "column_stats": stats.columns}


def test_repack_starts_a_new_file_at_each_schema_change(tmp_path, monkeypatch):
    whole = pa.table({"t": pa.array([1, 2], pa.int64()), "v": pa.array([3.5, 3.6])})
    other = pa.table({"t": pa.array([3], pa.int64()), "v": pa.array([4], pa.int64())})
    manifest = _unit(tmp_path, monkeypatch, [whole, whole, other, whole])
    staged = recheck.repack("evbattery", "u1", manifest, guard=lambda: None)
    assert [p["rows"] for p in staged["parts"]] == [4, 1, 2]
    assert staged["repacked_parts_before"] == 4
    back = [pq.read_table(tmp_path / p["file"]) for p in staged["parts"]]
    assert back[0].column("v").to_pylist() == [3.5, 3.6, 3.5, 3.6]
    assert back[1].schema.field("v").type == pa.int64()
