"""Windows temporary roots stay short even when the quick runner supplies a local path."""

from pathlib import Path
from types import SimpleNamespace

import conftest
import pytest


@pytest.mark.skipif(conftest.os.name != "nt", reason="Windows path-length regression")
@pytest.mark.parametrize("requested", [None, str(Path(__file__).resolve().parents[1] / ".pytest-work" / "checks")])
def test_windows_base_temp_is_short(requested):
    config = SimpleNamespace(option=SimpleNamespace(basetemp=requested))
    conftest.pytest_configure(config)
    path = Path(config.option.basetemp)
    assert path.parent == Path(r"C:\pt\pbfd")
    assert path.parent.is_dir()


def test_explicit_external_base_temp_is_preserved(tmp_path):
    path = tmp_path / "parent" / "child"
    config = SimpleNamespace(option=SimpleNamespace(basetemp=str(path)))
    conftest.pytest_configure(config)
    assert config.option.basetemp == str(path)
    assert path.parent.is_dir()
