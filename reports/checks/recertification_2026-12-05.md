# Stale processed-copy recertification

Run date: 2026-12-05. Status: complete.
Basis: raw released values after standard conversion, without cleaning.
Run: `python scripts\checks\recertify_stale_copies.py` under the shared raw-read lease.

Every verified unit was compared value by value with its existing copy.
Legacy Zhou parts are also checked in the former converter's stable timestamp order within each source partition.
Each release had one complete-unit equality gate before the serial unit run.
The CSV records the first differing field and row range for rebuilt units.

| Release | Preflight | Exact verified / total | Card coverage | Rebuilt units |
|---|---|---:|---:|---|
| m5bat-pbacid | Pb1:bms, 249423269 rows equal | 2 / 2 | 2 / 2 | none |
| zhou2026 | vehicle69, 5015309 rows equal | 3 / 3 | 3 / 3 | none |
| beijing_ev | 2018-10-07, 2920 rows equal | 12 / 12 | 12 / 12 | none |
| fei_bus | vin19, 71 rows equal | 4 / 4 | 4 / 4 | none |

The failed writer opened a fresh Parquet file for each consecutive month run, without buffering across appends. Shuffled LFP01 months therefore produced one-row parts.
The fixed writer appends 100,000-row groups to generation-scoped files, targeting 500,000 to 1,000,000 rows per part and a 256 MiB uncompressed-size target. It rejects more than 2,000 parts or an average below 100,000 rows, except for a single part holding a complete small unit. It retains old and incomplete generations.

The first LFP01 source-order difference was row 0, column `time`: `2019-10-22 14:12:08` from raw versus `2019-05-05 12:12:11` in the old copy. The old converter used stable timestamp order within each released partition, whereas the new raw iterator preserves released order. The legacy comparison restores only that ordering, including stable duplicate-time ties, and compares every value exactly. All 5,118,176 raw-after-conversion rows matched. The standard view, cleaning rules, source values and loader fingerprint are unchanged.

Incremental checkpoint and difference details: `recertification_2026-12-05.csv`.

All 82,488 orphan parts were quarantined in one folder rename after staging and hashing the 1,120 referenced parts. The referenced copy still reads and matches its saved column statistics. Its 1,120 parts were retained, with no rebuild. The synthetic alternating-month unit converted 1,200,000 rows into two parts of 1,000,000 and 200,000 rows.

The disk-backed sort cache (40 files, 8,477,155,268 bytes) was quarantined as one folder under the configured data root's `_to_delete/recert_2026-12-05/sort_cache_lfp01`. Nothing in it was deleted.
