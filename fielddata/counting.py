"""How many released units each package holds, counted from its loader's systems() table.

This is the single definition of a unit. scripts/facts uses it for units_released, so the facts table and
the loaders cannot disagree. A unit is one battery system in service: a vehicle, a stationary system, a
device. Laboratory reference cells, plant connection points and empty label rows are not units.

Shared units and cells (dedup rule, maintainer, 2026-10-16): every battery, and every cell, that is physically the same as one in
another release is counted once in the totals, under one home release. The other release's row either leaves it out
(its RULES count is net, and its gross count is in GROSS for display) or records it in an overlap_* fact that
scripts/totals.py subtracts. Time outside the home release's span still counts. As of 2026-10-16:
  - zhang2023 / evbattery: 49 shared vehicles, home zhang2023 (more snippets for them, 194,245 against 176,327, and the
    home of their fault labels); evbattery counts 415 of its 464. Neither release states cells.
  - bilfinger2024 / bilfinger2026: VW ID.3 and Tesla Model 3, home bilfinger2024; bilfinger2026 subtracts 322 cells,
    214 channels, 0.1105 MWh and their shared time (overlap_* facts).
  - bilfinger2024 and 2026 / bilfinger2025: 7 vehicles, home the earlier releases; bilfinger2025 counts only its 5 new
    vehicles and their 9,840 cells.
  - m5bat-pbacid / m5bat-2023-04: lead-acid string Pb1 (300 cells), home m5bat-pbacid; m5bat-2023-04 leaves Pb1 out of
    its 1,222 lead-acid cells and subtracts the unit.
  - ppl / pnnl_epri: EPRI_NMC2, home ppl; pnnl_epri counts 11 of 12 systems and states no cells.
  - tumftm / tum_id3_2022: ID1, home tumftm; tum_id3_2022 counts 0 units and subtracts its 216 cells (overlap_cells_liion),
    which tumftm's 7 x 216 already hold. Its 108 cell-voltage channels are new signals and stay.
"""
from __future__ import annotations

from functools import cache

import fielddata
from fielddata import _release
from fielddata.registry import V13_ADMITTED

# Each release's rule lives in its own loader (docs/DESIGN_RULES.md rule 1):
#   UNIT_RULE         (how to count from systems(), plain-language rule)
#   UNIT_RULE_GROUP   absent for releases admitted with a rule from the start; "candidate" for the v1.2 on-deck intake
#                     (maintainer, 2026-10-13; scripts/checks/ondeck_deltas.py uses these); "v1.3" for the v1.3 rules
#                     approved 2026-11-20 and admitted 2026-11-24; "proposed" for DRAFT rules awaiting approval, which
#                     no total, table or dashboard uses (their decisions are in reports/candidates/<name>/NOTES.md).
#   UNIT_GROSS_RULE   display only (maintainer, 2026-10-16): tables and dashboards show each release's gross unit count,
#                     marked with a dagger where some of its units also appear in another release. The totals keep
#                     counting each unit once (RULES and scripts/totals.py). GROSS holds the releases whose RULES count
#                     is net of shared units; for the others with a dagger the RULES count is already gross and the
#                     totals subtract the shared units.
#   UNIT_SHARED_NOTE  which of its units also appear in another release (one plain sentence, shown under Table 2).
_TABLES = ("RULES", "GROSS", "SHARED", "CANDIDATE_RULES", "PROPOSED_RULES")


@cache
def _tables() -> dict:
    rules = _release.table("UNIT_RULE")
    group = _release.table("UNIT_RULE_GROUP")
    return {
        # v1.2: the admitted candidates are counted by the same rules as every other release
        "RULES": {name: rule for name, rule in rules.items() if group.get(name) != "proposed"},
        "CANDIDATE_RULES": {name: rule for name, rule in rules.items() if group.get(name) == "candidate"},
        "PROPOSED_RULES": {name: rule for name, rule in rules.items() if group.get(name) == "proposed"},
        "GROSS": _release.table("UNIT_GROSS_RULE"),
        "SHARED": _release.table("UNIT_SHARED_NOTE"),
    }


def __getattr__(name):
    if name in _TABLES:
        return _tables()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def units(package: str) -> int:
    count, _ = _tables()["RULES"][package]
    return int(count(fielddata.systems(package)))


def rule(package: str) -> str:
    return _tables()["RULES"][package][1]


def gross_units(package: str) -> int:
    count, _ = _tables()["GROSS"][package]
    return int(count(fielddata.systems(package)))


def candidate_units(package: str) -> int:
    count, _ = _tables()["CANDIDATE_RULES"][package]
    return int(count(fielddata.systems(package)))


def candidate_rule(package: str) -> str:
    return _tables()["CANDIDATE_RULES"][package][1]


def proposed_units(package: str) -> int:
    count, _ = _tables()["PROPOSED_RULES"][package]
    return int(count(fielddata.systems(package)))


def proposed_rule(package: str) -> str:
    return _tables()["PROPOSED_RULES"][package][1]
