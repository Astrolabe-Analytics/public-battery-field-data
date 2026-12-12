import os
from pathlib import Path

import pytest

from fielddata.registry import metadata


def pytest_configure(config):
    local_temp = Path(__file__).resolve().parents[1] / ".pytest-work"
    requested = config.option.basetemp
    if os.name == "nt" and (requested is None or Path(requested).resolve().is_relative_to(local_temp)):
        root = Path(r"C:\pt\pbfd")
        root.mkdir(parents=True, exist_ok=True)
        config.option.basetemp = str(root / str(os.getpid()))
    if config.option.basetemp is not None:
        Path(config.option.basetemp).resolve().parent.mkdir(parents=True, exist_ok=True)
    # A checkout with no configured data root (public CI, a fresh clone) gets an empty temporary one, so tests that
    # only need a root to exist run instead of failing; tests that need holdings skip because nothing is held there.
    from fielddata.config import data_root
    try:
        data_root()
    except ValueError:
        import tempfile
        os.environ["FIELDDATA_DATA_ROOT"] = tempfile.mkdtemp(prefix="pbfd-empty-data-root-")


@pytest.fixture
def tmp_path(tmp_path, tmp_path_factory):
    if os.name == "nt":
        return tmp_path_factory.mktemp("t")
    return tmp_path


HOLDINGS_TESTS = {
    "test_ppl_empty_year_selection_is_explicit": "ppl",
    "test_cao_gis_error_names_unit_and_reason": "cao",
    "test_cao_model_outputs_are_not_mapped_as_telemetry": "cao",
    "test_xie_bulk_invalid_selection_is_error": "xie",
}


@pytest.fixture(autouse=True)
def require_holdings(request):
    if request.node.path.name != "test_standard.py":
        return
    package = HOLDINGS_TESTS.get(request.node.originalname)
    if package is not None:
        from fielddata.config import data_root

        if not (data_root() / metadata(package)["data_directory"]).is_dir():
            pytest.skip("holdings not present")


@pytest.fixture
def fixture_dir():
    return Path(__file__).parent / "fixtures"


@pytest.fixture
def package_directory(tmp_path):
    def create(package_id):
        path = tmp_path / metadata(package_id)["data_directory"]
        path.mkdir(parents=True, exist_ok=True)
        return path

    return create
