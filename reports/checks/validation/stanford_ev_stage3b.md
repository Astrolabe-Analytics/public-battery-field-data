# stanford_ev stage 3b: data-card fields measured one session at a time

Made by `scripts/checks/validation/stanford_ev_stage3b.py`, reading every field session once, raw values (no cleaning). Replaces the `MemoryError` rows in `fielddata/package_facts.csv` (data_card_* fields, basis "open") for this release's one unit (EV1).

Sessions: 5413 (1092 charging, 4321 driving).
Pack-signal rows (V_pack_bms, the session's own row count): 1,317,923,759.
Pack current: 1,317,923,759 rows filled (100.0%), 96.2% nonzero.
Pack voltage: 1,317,923,759 rows filled (100.0%).
SOC: 1,318,097,933 rows filled (100.0%), 0 rows outside 0-100%, median per-session minimum 56.6%, maximum 66.1%.
Cell-voltage channels: 108 in nearly every session (range 108 to 108), 132,129,854 rows with at least one channel filled.
Module-temperature channels: 72, 13,211,295 rows with at least one channel filled; pack-temperature rows 26,368,465.
Current-sign check (against the SOC or, where SOC is unusable, the pack-voltage step, as in scripts/facts/data_cards.py Unit.add): 773 of 1,052,183 steps agree with charge positive (0.001).
Sampling interval, session-median seconds: pack current/voltage/SOC 0.01 (p10 0.01, p90 0.01), cell voltages 0.1, module temperatures 1.0, pack temperature 0.5.
Record length per session: 72855 rows median (80 to 20079727), 0.203 h median (0.0 to 55.777 h); 3,682.8 h summed over all sessions.
Timestamps: absolute, built from the session file name (start) plus each signal's own `t` (seconds from that start); no single released column carries a per-row calendar timestamp (fielddata/loaders/stanford_ev_SCHEMA.md).
Sessions that raised an error while loading (excluded from the totals above, recorded in stanford_ev_stage3b_errors.csv): 3 of 5416.
