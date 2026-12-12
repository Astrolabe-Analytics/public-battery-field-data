"""Dashboard validation grid: collapsed by default, no red legend entry without red cells, and a build that refuses red cells."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _dashboard():
    spec = importlib.util.spec_from_file_location("dashboard_for_grid_test", ROOT / "scripts" / "make_dashboard.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _grid(tmp_path, colours):
    counts = {c: 0 for c in ("green", "grey", "amber", "red")}
    for c in colours:
        counts[c] += 1
    grid = {"items": [f"item{i}" for i in range(len(colours))], "counts": counts,
            "cards": [{"card": "alpha", "link": "docs/DATA_CARDS.md#alpha",
                       "cells": [{"item": f"item{i}", "status": c, "colour": c} for i, c in enumerate(colours)]}]}
    path = tmp_path / "status_grid.json"
    path.write_text(json.dumps(grid), encoding="utf-8")
    return path


def test_grid_is_collapsed_and_has_no_red_legend_without_red_cells(tmp_path, monkeypatch):
    dashboard = _dashboard()
    monkeypatch.setattr(dashboard, "STATUS_GRID", _grid(tmp_path, ["green", "grey", "amber"]))
    html = dashboard.grid_html()
    assert html.startswith('<details class="getstarted validation-section" id="validation"><summary>Validation status</summary>')
    assert html.endswith("</details>")
    assert "<details open" not in html
    assert "Not yet checked, or no recorded reason" not in html
    assert "docs/DATA_CARDS.md#alpha" in html


def test_build_fails_on_a_red_cell(tmp_path, monkeypatch):
    dashboard = _dashboard()
    monkeypatch.setattr(dashboard, "STATUS_GRID", _grid(tmp_path, ["green", "red"]))
    with pytest.raises(SystemExit, match=r"1 red cell.*alpha: item1"):
        dashboard.grid_html()


def test_saved_public_page_has_collapsed_grid_and_no_red():
    html = (ROOT / "docs" / "dashboard" / "index.html").read_text(encoding="utf-8")
    assert '<details class="getstarted validation-section" id="validation"><summary>Validation status</summary>' in html
    assert "<h2>Validation status</h2>" not in html
    assert "Not yet checked, or no recorded reason" not in html
    assert 'class="cell red"' not in html
    start = html.index('id="validation"')
    assert html.index("</details>", start) < html.index("<h2>Release by release</h2>")
    assert "closest('details')" in html
