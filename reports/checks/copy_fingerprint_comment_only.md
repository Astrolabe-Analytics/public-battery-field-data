# Comment-only fingerprint migration (2026-12-11)

What was checked: the loaders of cell_to_pack, rise_conbat, shenzhen_charging, tum_id3_2022 and tumftm changed only in
one comment line since the last commit. A release's own loader file is fingerprinted as raw text, so their verified
copies would otherwise count as stale. For each release the script proved that the loader's Python tokens are identical
apart from comments, and that the new loader placed in the old `fielddata/` tree reproduces the new fingerprint exactly
(every other fingerprint input is byte-equal). Each verified manifest was then re-stamped only if its stored hash was
the old fingerprint and its source and part signatures still passed `fielddata.processed.ready_manifest`. A backup of
each manifest is kept in its unit folder under `_to_delete/`. No data rows were read.

Command (exclusive change lock):

    python ../battery-field-analysis/scripts/raw_read_lock.py --change run <task> -- python scripts/checks/migrate_copy_fingerprints.py --comment-only cell_to_pack rise_conbat shenzhen_charging tum_id3_2022 tumftm

Result (`copy_fingerprint_comment_only.csv`): shenzhen_charging 31,449, tum_id3_2022 1 and tumftm 7 copies migrated
without re-verification, none refused. cell_to_pack and rise_conbat hold no copies. Five sampled copies per release
were accepted by `ready_manifest` under the new fingerprints. `design_rules_state.json` records the five fingerprint
changes under `comment_only_restamp`, with its copy inventory unchanged.
