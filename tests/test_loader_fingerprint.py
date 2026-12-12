"""Loader fingerprints cover only the code and registry entries a release's loading reaches."""
from pathlib import Path
import shutil

import pytest

from fielddata import processed

ROOT = Path(processed.__file__).resolve().parents[1]
RELEASES = ("cao", "xie", "evbattery", "zhang2023", "schaeffer", "bilfinger2025", "li2026_evfault")


@pytest.fixture
def tree(tmp_path):
    shutil.copytree(ROOT / "fielddata", tmp_path / "fielddata",
                    ignore=shutil.ignore_patterns("__pycache__", "*.yaml", "*.json"))
    return tmp_path


def hashes(root):
    return {release: processed.loader_hash(release, root) for release in RELEASES}


def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_copy_matches_repository(tree):
    assert hashes(tree) == hashes(ROOT)


def test_unrelated_release_leaves_other_fingerprints_unchanged(tree):
    before = hashes(tree)
    package = tree / "fielddata"
    # A new release brings its own mapping, tier and unit rule in its own loader (docs/DESIGN_RULES.md rule 1).
    (package / "loaders" / "newrelease.py").write_text(
        "from fielddata.loaders._base import directory\n\n\ndef load(unit):\n    return directory('newrelease')\n\n\n"
        "STANDARD_MAPPING = {\"V\": (\"voltage_V\", 1.0)}\nSTANDARD_TIER = \"per-cell\"\n"
        "UNIT_RULE = (len, \"one row per unit\")\n", encoding="utf-8")
    edit(package / "registry.py", "\ndef metadata(", "\nPACKAGES['newrelease'] = {'data_directory': 'new/data'}\n\n\n"
                                                    "def metadata(")
    with (package / "loaders" / "cornejo_stabl.py").open("a", encoding="utf-8") as stream:
        stream.write("\n\ndef extra():\n    return 1\n")
    assert hashes(tree) == before


def test_used_shared_function_invalidates_only_its_users(tree):
    before = hashes(tree)
    edit(tree / "fielddata" / "loaders" / "_snippets.py", "\ndef load(", "\ndef load(*_changed, ")
    after = hashes(tree)
    assert after["evbattery"] != before["evbattery"] and after["zhang2023"] != before["zhang2023"]
    assert {k: after[k] for k in ("xie", "schaeffer", "bilfinger2025")} == \
        {k: before[k] for k in ("xie", "schaeffer", "bilfinger2025")}


def test_own_registry_entry_and_table_row_invalidate(tree):
    before = hashes(tree)
    edit(tree / "fielddata" / "loaders" / "cao.py", 'STANDARD_TIER = "per-cell"', 'STANDARD_TIER = "pack-only"')
    after = hashes(tree)
    assert after["cao"] != before["cao"] and after["xie"] == before["xie"]
    registry = tree / "fielddata" / "registry.py"
    edit(registry, "\ndef metadata(", "\nPACKAGES['xie']['data_files'] = ['changed.rar']\n\n\ndef metadata(")
    assert processed.loader_hash("xie", tree) != after["xie"]
    assert processed.loader_hash("cao", tree) == after["cao"]


def test_directory_helper_change_invalidates_its_users(tree):
    before = hashes(tree)
    edit(tree / "fielddata" / "loaders" / "_base.py", "def directory(", "def directory(*_changed, ")
    after = hashes(tree)
    assert after["xie"] != before["xie"] and after["li2026_evfault"] != before["li2026_evfault"]


def test_one_package_branch_invalidates_only_that_package(tree):
    before = hashes(tree)
    edit(tree / "fielddata" / "loaders" / "schaeffer.py", 'return {"time": raw["Timestamp"]}',
         'return {"time": raw["Timestamp"].copy()}')
    after = hashes(tree)
    assert after["schaeffer"] != before["schaeffer"]
    assert {key: value for key, value in after.items() if key != "schaeffer"} == \
        {key: value for key, value in before.items() if key != "schaeffer"}


def test_shared_conversion_core_invalidates_every_package(tree):
    before = hashes(tree)
    edit(tree / "fielddata" / "_standard.py", 'result["unit"] = name', 'result["unit"] = str(name)')
    after = hashes(tree)
    assert all(after[key] != before[key] for key in RELEASES)


def test_other_package_function_dependency_is_not_reached(tree):
    before = hashes(tree)
    edit(tree / "fielddata" / "loaders" / "schaeffer.py", 'return {"time": raw["Timestamp"]}',
         'from fielddata._standard import unrelated_clock\n    return {"time": unrelated_clock(raw["Timestamp"])}')
    with (tree / "fielddata" / "_standard.py").open("a", encoding="utf-8") as stream:
        stream.write("\n\ndef unrelated_clock(values):\n    return values\n")
    after = hashes(tree)
    assert after["schaeffer"] != before["schaeffer"]
    assert after["cao"] == before["cao"] and after["xie"] == before["xie"]
