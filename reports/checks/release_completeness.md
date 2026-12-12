# Release completeness

Reproduce: `python scripts/checks/release_completeness.py`.

Public repository files only. Mapping presence and schema documentation are checked here.
Loader/standard regression tests establish behavior separately. Originals are not opened.
Copy readiness is the saved manifest-only snapshot, not a live check or fresh certification.
Marked copies are not necessarily ready. All recorded gaps remain listed below.

| Release | Loader | Schema note | Standard view | Validated cards | Policy | Verified copy |
|---|---|---|---|---|---|---|
| cao | present | present | GAP: mapping has recorded limitations | 3 validated | small | not required (small) |
| bilfinger2024 | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| bilfinger2026 | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| changan | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 300 marked, 300 copies |
| cloverleaf | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| deng | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| evbattery | present | present | mapped, schema-documented | 3 validated | large | 464 ready (saved manifest check) |
| fei_bus | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| flashbattery-agv | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| ku_leuven_bev | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 0 marked, 2 copies |
| li2026 | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| m5bat-2023-04 | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| m5bat-pbacid | present | present | mapped, schema-documented | 1 validated | large | 2 ready (saved manifest check) |
| ppl | present | present | mapped, schema-documented | 1 validated | large | 1 ready (saved manifest check) |
| rwth-android | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| rwth-home | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 21 marked, 21 copies |
| schaeffer | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| tsukuba | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 0 marked, 1 copies |
| tumftm | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| xie | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| zhang2023 | present | present | mapped, schema-documented | 3 validated | large | 347 ready (saved manifest check) |
| zhou2026 | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 3 marked, 3 copies |
| aitio | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| pnnl_epri | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| beijing_ev | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| brazil_star | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| birds_cubesat | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| ved | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 0 marked, 28 copies |
| shenzhen_charging | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 0 marked, 31449 copies |
| tongji_rest | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 0 marked, 4 copies |
| rise_conbat | present | present | GAP: mapping has recorded limitations | 1 validated | small | not required (small) |
| tum_id3_2022 | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 0 marked, 1 copies |
| cell_to_pack | present | present | GAP: mapping has recorded limitations | 1 validated | large | GAP: 0 ready, 0 marked, 0 copies |
| stanford_ev | present | present | mapped, schema-documented | 1 validated | large | GAP: 0 ready, 1 marked, 1 copies |
| li2026_evfault | present | present | GAP: mapping has recorded limitations | 1 validated | small | not required (small) |
| giu_ebike | present | present | mapped, schema-documented | 1 validated | small | not required (small) |
| cornejo_stabl | present | present | own standard view, schema-documented | 1 validated | small | not required (small) |
| bilfinger2025 | present | present | mapped, schema-documented | 6 validated | small | not required (small) |

## Gaps

- cao: standard: mapping has recorded limitations. Recorded reason: DTI and QAS are mapped. GIS stays blocked: its 85 columns in the cell-voltage position lie between 0 and 0.075, no column has a current-like range, and the author code describes no width-90 layout (measured 2026-12-10). (fielddata/loaders/cao_SCHEMA.md).
- changan: copy: 0 ready, 300 marked, 300 copies. Recorded reason: The existing 300 full markers have unmatched older producer hashes. Recover provenance or recertify before accepting them. (reports/checks/design_rules_state.json).
- ku_leuven_bev: copy: 0 ready, 0 marked, 2 copies. Recorded reason: Both existing copies lack full verification markers. Full certification is still required. (reports/checks/design_rules_state.json).
- rwth-home: copy: 0 ready, 21 marked, 21 copies. Recorded reason: The existing 21 full markers have unmatched older producer hashes. Recover provenance or recertify before accepting them. (reports/checks/design_rules_state.json).
- tsukuba: copy: 0 ready, 0 marked, 1 copies. Recorded reason: The existing copy lacks a full verification marker. Full certification is still required. (reports/checks/design_rules_state.json).
- zhou2026: copy: 0 ready, 3 marked, 3 copies. Recorded reason: The existing three full markers have unmatched older producer hashes. Recover provenance or recertify before accepting them. (reports/checks/design_rules_state.json).
- ved: copy: 0 ready, 0 marked, 28 copies. Recorded reason: The existing 28 copies lack full verification markers. Full certification is still required. (reports/checks/design_rules_state.json).
- shenzhen_charging: copy: 0 ready, 0 marked, 31449 copies. Recorded reason: The existing session copies lack full verification markers. Full certification is still required. (reports/checks/design_rules_state.json).
- tongji_rest: copy: 0 ready, 0 marked, 4 copies. Recorded reason: The existing four copies lack full verification markers. Full certification is still required. (reports/checks/design_rules_state.json).
- rise_conbat: standard: mapping has recorded limitations. Recorded reason: The 29 modules with module_uuid rows (windows 8 to 11 and BESS) are mapped. The other 59 modules have telemetry only in windows 1 to 7, whose rows carry no module_uuid while positions rotate; selecting them by position and installation dates is not established. (fielddata/loaders/rise_conbat_SCHEMA.md).
- tum_id3_2022: copy: 0 ready, 0 marked, 1 copies. Recorded reason: The existing copy lacks a full verification marker. Full certification is still required. (reports/checks/design_rules_state.json).
- cell_to_pack: standard: mapping has recorded limitations. Recorded reason: The 16 field packs are mapped. Laboratory cells and packs stay blocked because they are held but are not field units (maintainer decision 2026-10-13). (fielddata/loaders/cell_to_pack_SCHEMA.md).
- cell_to_pack: copy: 0 ready, 0 marked, 0 copies. Recorded reason: No verified standard copy exists yet. The field-pack mapping is established (2026-12-10); building the copies is a separate step. Large policy is the approved original-pickle safety exception. (fielddata/loaders/cell_to_pack_SCHEMA.md).
- stanford_ev: copy: 0 ready, 1 marked, 1 copies. Recorded reason: The existing full marker has an unmatched older producer hash. Recover provenance or recertify before accepting it. (reports/checks/design_rules_state.json).
- li2026_evfault: standard: mapping has recorded limitations. Recorded reason: The public standard view is explicitly blocked for voltage snapshots without time, current or vehicle identifiers. Native snapshot and label loaders remain available. (fielddata/loaders/li2026_evfault_SCHEMA.md).

Admitted releases: 38. Recorded gaps: 15. Unrecorded gaps: 0.
