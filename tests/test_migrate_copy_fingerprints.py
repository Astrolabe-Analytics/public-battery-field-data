"""The fingerprint migration snapshot reads Git objects without an archive and matches git archive byte for byte."""
import io
import subprocess
import tarfile
import pytest
from pathlib import Path

from scripts.checks import migrate_copy_fingerprints as migrate

ROOT = Path(__file__).resolve().parents[1]


def _archive_files(revision, root):
    data = subprocess.run(["git", "archive", revision, "fielddata"], cwd=ROOT, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as stream:
        stream.extractall(root, filter="data")
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in Path(root).rglob("*") if p.is_file()}


def _has_commit(revision):
    return subprocess.run(["git", "cat-file", "-e", f"{revision}^{{commit}}"], cwd=ROOT, capture_output=True).returncode == 0


@pytest.mark.full_only  # over 5 s in quick mode
@pytest.mark.skipif(not _has_commit(migrate.BASELINE), reason="baseline commit is only in the development history")
def test_snapshot_matches_git_archive(tmp_path):
    revision = migrate.BASELINE
    migrate.snapshot(revision, tmp_path / "new")
    new = {p.relative_to(tmp_path / "new").as_posix(): p.read_bytes()
           for p in (tmp_path / "new").rglob("*") if p.is_file()}
    assert new == _archive_files(revision, tmp_path / "old")
    assert migrate.whole_file_hash("cao", tmp_path / "new") == migrate.whole_file_hash("cao", tmp_path / "old")


def test_script_opens_no_archive():
    text = (ROOT / "scripts" / "checks" / "migrate_copy_fingerprints.py").read_text(encoding="utf-8")
    assert "tarfile" not in text and "zipfile" not in text


# Comment-only mode: synthetic fielddata trees copied from the working tree, and synthetic manifests. No data read.
import json
import shutil


def _tree(tmp_path, name):
    root = tmp_path / name
    shutil.copytree(ROOT / "fielddata", root / "fielddata", ignore=shutil.ignore_patterns("__pycache__"))
    return root


def _append(root, relative, text):
    path = root / relative
    path.write_bytes(path.read_bytes() + text.encode())


LOADER, SCHEMA = "fielddata/loaders/ved.py", "fielddata/loaders/ved_SCHEMA.md"


def test_comment_only_edit_is_accepted(tmp_path):
    old, new = _tree(tmp_path, "old"), _tree(tmp_path, "new")
    path = new / LOADER
    path.write_bytes(path.read_bytes().replace(b"#", b"# reworded", 1))
    _append(new, LOADER, "# a new trailing comment\n")
    before, after, reason = migrate.comment_only_evidence("ved", old, new)
    assert reason == "" and before != after


def test_code_edit_is_refused(tmp_path):
    old, new = _tree(tmp_path, "old"), _tree(tmp_path, "new")
    _append(new, LOADER, "X_SYNTHETIC = 1  # comment\n")
    assert migrate.comment_only_evidence("ved", old, new)[2] == "Loader code tokens differ, not only comments."


def test_other_input_edit_is_refused(tmp_path):
    old, new = _tree(tmp_path, "old"), _tree(tmp_path, "new")
    _append(new, LOADER, "# comment\n")
    _append(new, SCHEMA, "\nA synthetic schema line.\n")
    assert migrate.comment_only_evidence("ved", old, new)[2] == "Fingerprint inputs other than the loader file differ."


def _manifest(tmp_path, stored, **extra):
    unit = tmp_path / "unit=1"
    unit.mkdir()
    path = unit / "manifest.json"
    path.write_text(json.dumps(dict(verified=True, column_stats={"v": {}}, unit="1",
                                    code_version=dict(loader_sha256=stored), **extra)), encoding="utf-8")
    return path


def test_restamp_writes_backup_and_record(tmp_path):
    path = _manifest(tmp_path, "old", fingerprint_migration={"kind": "earlier"})
    before = path.read_bytes()
    seen = []
    assert migrate.restamp_comment_only(path, "old", "new", "HEAD", seen.append) == ("migrated without re-verification", "")
    assert seen == ["old"]
    manifest = json.loads(path.read_text(encoding="utf-8"))
    assert manifest["code_version"]["loader_sha256"] == "new"
    assert manifest["fingerprint_migration"]["previous_loader_sha256"] == "old"
    assert manifest["fingerprint_migration"]["previous_migration"] == {"kind": "earlier"}
    assert (path.parent / "_to_delete" / "manifest-before-comment-only-fingerprint.json").read_bytes() == before
    assert migrate.restamp_comment_only(path, "old", "new", "HEAD", seen.append)[0] == "already current"


def test_restamp_refuses_untied_or_unready(tmp_path):
    path = _manifest(tmp_path, "other")
    assert migrate.restamp_comment_only(path, "old", "new", "HEAD", lambda s: None)[0] == "not migrated"

    def stale(stored):
        raise migrate.processed.StaleProcessed("source signature changed")
    path.write_text(json.dumps(dict(verified=True, column_stats={"v": {}}, unit="1",
                                    code_version=dict(loader_sha256="old"))), encoding="utf-8")
    assert migrate.restamp_comment_only(path, "old", "new", "HEAD", stale) == ("not migrated", "source signature changed")
    assert json.loads(path.read_text(encoding="utf-8"))["code_version"]["loader_sha256"] == "old"
