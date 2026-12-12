# Adding a dataset

How a screened release becomes a package in this repository. The v1.2 admissions (the eleven on-deck releases and bilfinger2025) followed these steps. Counting conventions are in `docs/descriptor/DESCRIPTOR.md` sections 3.4 to 3.7 and in the docstring of `fielddata/counting.py`.

0. Look it up in Battery Data Commons first (https://batterydatacommons.org, registry file `releases/datasets.jsonl`). If it is listed, record its BDC id as `bdc_id` in the registry entry in step 3, and use the BDC record's links and licence as a cross-check. If it is not listed, set `bdc_id` to `None`.
1. Screen it against `SCREENING.md` and the rules in `reports/screening_decisions_2026-10-13.md`.
2. Hold the release as published, in its own folder on the data drive: `data/` (files as downloaded, archives not extracted), plus `paper/`, `record/` and `code/` where available.
3. Add the registry entry (`fielddata/registry.py`), the publisher checksums (`fielddata/reference_checksums.csv`) and a download route (`fielddata/fetch.py`), or a documented manual route.
4. Write the loader, its schema note and a test on synthetic data.
5. Add the unit rule to `fielddata/counting.py`. If some units or cells are already counted under another release, choose one home release and follow the dedup rule in that module's docstring.
6. Measure the facts (`scripts/facts/<package>.py`), then rebuild the facts table, totals, tables, figure and dashboards.
7. Before declaring its card done, create `fielddata/loaders/validation/<release>.yaml` from `fielddata/loaders/validation/_TEMPLATE.yaml`. Complete all 16 items with a value, status and source, plus `release_value` (what the release holds), `paper_value` (what the paper states, `""` if it states nothing) and `claims`, a list of stable IDs of the fault-paper claims the item affects: `Table N` or `Figure N` as `PAPER_MAP.md` names them, or a `numbers.csv` id, never a PAPER_MAP row number. Write a reference that has no stable ID as `unresolved: <text>`, and use `claims: []` when no claim depends on the item. Use only these statuses: `Stated`, `Measured`, `Agree`, `Conflict`, `Inferred`, `Not logged` or `Unknown`. Do not add fields or statuses. `paper_value: unsplit` marks items migrated from combined prose and is not for new items.
8. Write its data card: run `python scripts/facts/data_cards.py <package>`, which measures what the release logs (voltage level, current, SOC, temperature, timestamps, sampling, record length) through the loader and writes `data/data_cards.csv`, `docs/DATA_CARDS.md` and the `data_card_*` rows of `fielddata/package_facts.csv`. The card is not done until `scripts/facts/data_cards.py` renders its validation yaml into `docs/DATA_CARDS.md`; `tests/test_data_cards.py` fails for any registered release without a data card. Facts about what a release logs come from its data card, never from memory or from the paper alone.

For an explicitly deferred shared rebuild, admission may precede steps 6 and 8.
List the admission in `fielddata.registry.V14_REBUILD_PENDING`, retain measured
facts and profiles under `reports/candidates/<package>/`, and complete its
validation YAML and executed basic notebook. Run
`python scripts/facts/validate_data_cards.py --strict <package>` without
rewriting generated outputs. Snapshot tests retain the previous published
scope while separately checking intake evidence. The coordinated rebuild must
measure/render the new card, build its facts and dependent outputs, and remove
the package from `V14_REBUILD_PENDING` in the same change.
Admission does not authorize creation of a processed copy.

## Verification

- Verify held data from local checksums and member lists: `python -m fielddata.verify <package>` compares every held file, and every archive member that has a publisher checksum, against `fielddata/reference_checksums.csv` and any checksum file inside the archive.
- Never re-download a release to verify it. A second download proves nothing about the held copy, and it costs the host bandwidth.
- mediaTUM (TUM data server) records: the "Download all" zip is rebuilt on each request, so its own hash changes every time while its contents do not. Compare the member names and sizes (and the release's own `checksums.sha512`, where it ships one), not the zip hash. Checked 2026-10-16: two downloads of bilfinger2025's data.zip had the same members, sizes and CRCs, and differed only in the top folder's timestamp.
- A new file that is not part of the release, such as a paper or a record page, may be downloaded once. Record its SHA-256 in the package's Drive manifest (`MANIFEST.sha256`).
