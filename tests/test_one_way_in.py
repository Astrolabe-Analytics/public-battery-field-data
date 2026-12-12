"""Released files are read only through fielddata (loaders, fetch, verify). Nothing else may open them.

This test scans scripts, the app, the MCP server and every notebook's code cells for direct data access.
Inventory of file names and sizes (scripts/facts/_common.py) and reading papers (check_citations.py) are the
only exceptions. If this test fails, move the reading into the package loader and call it from there.
"""
import json
import re
import io
import tokenize
import pandas as pd
import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECT = re.compile(r"data_root\(|released_directory\(|\bzipfile\b|\btarfile\b|libarchive|torchfree|pyarrow\.parquet|zipfile_deflate64|read_pickle\(|read_feather\(")
ALLOWED = {
    "scripts/facts/_common.py": {"released_directory(", "data_root("},  # file inventory: names and sizes only
    "scripts/facts/check_citations.py": {"data_root("},  # papers and supplementary PDFs, not data
    # on-deck candidates have no loader yet (intake phase 1, 2026-10-13): their quick facts list archives and read
    # headers directly, read-only. Remove this exception once each candidate's loader exists.
    "scripts/checks/ondeck_facts.py": {"zipfile"},
    # screening check of Bilfinger 2025 (on deck, 2026-10-15): reads the screening copy's zip read-only until it has a loader
    "scripts/checks/bilfinger2025_screen.py": {"zipfile", "read_feather("},
    # Maintainer's decision (2026-10-13): pickled releases are converted once in a throwaway environment; this script runs
    # only there (never in the project's .venv) and the loaders read its Parquet copies
    "scripts/checks/convert_pickles/convert.py": {"zipfile", "read_pickle(", "pyarrow.parquet"},  # writes the Parquet copies
    # Layer 2 maintainer build scripts (2026-10-21): they write the SSD processed copies. The Changan script installs a
    # 7-Zip shim under the libarchive name so its loader can run without the native DLL. The repair script resolves
    # the data root only to locate converted Tongji inputs for checksum verification.
    "scripts/checks/layer2_changan_7zip.py": {"libarchive"},
    "scripts/checks/layer2_failed_releases.py": {"data_root("},
    "scripts/checks/parquet_five_releases.py": {"data_root("},  # verified sort-cache location; released rows come through loaders
    "scripts/checks/recertify_stale_copies.py": {"data_root("},
    # Row 38 maintainer script (2026-12-09): repacks EVBattery and Zhang verified copies and checks the repacked Parquet
    # files against the old parts; it reads verified copies, and every released value still comes through the loaders
    "scripts/checks/row38_recheck.py": {"pyarrow.parquet"},  # quarantine/cache locations and integrity checks, not independent parsing
}


def _sources():
    for path in [*ROOT.glob("scripts/**/*.py"), *ROOT.glob("app/**/*.py"), *ROOT.glob("mcp_server/**/*.py")]:
        yield path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")
    for path in ROOT.glob("notebooks/*.ipynb"):
        cells = json.loads(path.read_text(encoding="utf-8"))["cells"]
        yield path.relative_to(ROOT).as_posix(), "\n".join("".join(c["source"]) for c in cells if c["cell_type"] == "code")


def code_without_prose(text):
    """Blank comments and standalone string expressions, preserving executable strings and line numbers."""
    lines = [list(line) for line in text.splitlines()]
    tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    for i, token in enumerate(tokens):
        prose = token.type == tokenize.COMMENT
        if token.type == tokenize.STRING:
            before = tokens[i - 1].type if i else tokenize.NEWLINE
            after = tokens[i + 1].type
            prose = before in (tokenize.NEWLINE, tokenize.NL, tokenize.INDENT, tokenize.DEDENT) and after in (
                tokenize.NEWLINE, tokenize.NL, tokenize.ENDMARKER)
        if prose:
            (r0, c0), (r1, c1) = token.start, token.end
            for row in range(r0, r1 + 1):
                start = c0 if row == r0 else 0
                end = c1 if row == r1 else len(lines[row - 1])
                lines[row - 1][start:end] = " " * (end - start)
    return "\n".join("".join(line) for line in lines)


def test_scan_ignores_docstrings_and_comments_but_not_reads():
    text = ('"""libarchive documentation.\npyarrow.parquet is described here."""\n'
            'def example():\n    """data_root() prose."""\n'
            '    # read_pickle("file") is mentioned, not called.\n'
            '    import pyarrow.parquet as pq\n'
            '    reader = "libarchive"\n'
            '    return pq.ParquetFile("copy.parquet").read()\n')
    code = code_without_prose(text)
    assert code.splitlines()[5].strip() == "import pyarrow.parquet as pq"
    assert [m.group() for m in DIRECT.finditer(code)] == ["pyarrow.parquet", "libarchive"]


def test_cao_validation_uses_verified_reader_without_changing_measurements(monkeypatch):
    from scripts.checks.validation import cao_validation as validation
    frame = pd.DataFrame({"pack_current": [3.] * 60, "soc": list(range(60)),
                          "temperature": [20.] * 60, "cell_v_001": [3.2] * 60})
    manifest = {"parts": [{"columns": list(frame)}]}
    calls = []
    monkeypatch.setattr(validation.processed, "ready_manifest",
                        lambda package, unit: calls.append((package, unit)) or manifest)
    def read(package, unit, **kwargs):
        assert kwargs["manifest"] is manifest
        assert kwargs["columns"] == list(frame)
        yield frame.iloc[:31]
        yield frame.iloc[31:]
    monkeypatch.setattr(validation.processed, "iter_load", read)
    result = validation.unit_row("QAS:1")
    assert calls == [("cao", "QAS:1")]
    assert result == validation.measure("QAS:1", frame, ["cell_v_001"])
    assert (result["rows"], result["blocks_agree"], result["blocks_disagree"]) == (60, 1, 0)
    assert (result["chg_sumI_A_rows"], result["chg_dsoc_pct"]) == (177, 59)
    assert (result["v_min"], result["v_max"], result["cur_ge900"]) == (3.2, 3.2, 0)


def test_cao_validation_rejects_unverified_copy(monkeypatch):
    from fielddata.processed import StaleProcessed
    from scripts.checks.validation import cao_validation as validation
    def reject(package, unit):
        raise StaleProcessed("copy lacks full column-stat verification")
    monkeypatch.setattr(validation.processed, "ready_manifest", reject)
    with pytest.raises(StaleProcessed, match="verification"):
        validation.unit_row("QAS:1")


def test_released_files_are_read_only_through_loaders():
    problems = []
    for name, text in _sources():
        for number, line in enumerate(code_without_prose(text).splitlines(), 1):
            for match in DIRECT.finditer(line):
                if match.group(0) not in ALLOWED.get(name, set()):
                    problems.append(f"{name}:{number}: {line.strip()[:100]}")
    assert not problems, "direct data access outside the loaders:\n" + "\n".join(problems)
