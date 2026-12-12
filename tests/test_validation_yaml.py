"""Every validation YAML has the required items in order and renders as a table."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("data_cards", ROOT / "scripts" / "facts" / "data_cards.py")
data_cards = importlib.util.module_from_spec(spec)
spec.loader.exec_module(data_cards)

FILES = sorted(path for path in (ROOT / "fielddata" / "loaders" / "validation").glob("*.yaml")
               if not path.name.startswith("_"))


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.name)
def test_validation_yaml_renders(path):
    package, _, sub = path.stem.partition("_")
    lines = data_cards.validation_lines(package, sub)
    assert lines[0] == "### Validation"
    assert len(lines) == 4 + len(data_cards.VALIDATION_ITEMS) + 1
