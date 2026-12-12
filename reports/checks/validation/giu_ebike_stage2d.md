# giu_ebike stage 2d: supplementary validation checks

Made by `scripts/checks/validation/giu_ebike_stage2d.py`. All values are measured on raw data (no cleaning).

## Sentinel/placeholder search

No DS18B20 error codes (85.0, -127.0) in any temperature column of any recording. The only missing values are NaN, matching `fielddata/loaders/giu_ebike_SCHEMA.md`. Cell voltage reads exactly 0.000 V on 2 lines of the raw pre-repair file only (cell08); never in the five cleaned files.

## Raw vs cleaned temperature channel names

Raw: t_pack_C, t_amb_C, jk_t1_C, jk_t2_C, jk_mos_C
Cleaned: t_amb_C, t_edge_C, t_center_C
The README defines only the cleaned names. No stated mapping from the raw file's 5 channels to the cleaned file's 3.

## SOC vs coulomb counting

Correlation of `jk_soc_pct` with `ah_out_corr` over `1_capacity_test` (valid rows): -0.9861.

## Group 8 fault timing in the raw pre-repair file

64 of 1305 rows (4.9%) show group 8 below 2.5 V; 57 of those coincide with discharge current above 10 A.
