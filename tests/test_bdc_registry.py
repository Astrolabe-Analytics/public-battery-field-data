import re

from fielddata.registry import CANDIDATES, PACKAGES


def test_every_registry_entry_has_bdc_id():
    for slug, entry in {**PACKAGES, **CANDIDATES}.items():
        assert "bdc_id" in entry, slug
        ids = entry["bdc_id"]
        assert ids is None or (
            isinstance(ids, list) and ids
            and len(ids) == len(set(ids))
            and all(isinstance(value, str) and re.fullmatch(r"bdc_\d{6}", value) for value in ids)
        ), slug
