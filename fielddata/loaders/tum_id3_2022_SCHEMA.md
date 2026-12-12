# tum_id3_2022 schema (candidate)

Source: Wassiliadis, N. et al. (17 authors), "Quantifying the state of the art of electric powertrains in battery electric vehicles: Range, efficiency, and lifetime from component to system level of the Volkswagen ID.3", eTransportation 12, 100167 (2022), doi:10.1016/j.etran.2022.100167. Data: mediaTUM "Electric powertrain data of a Volkswagen ID.3 during real-world driving situations", doi:10.14459/2022mp1656313 (CC BY 4.0). Signal meanings from `Data/value_definitions.csv`.

## Files

`Data/Tracks/track_0.csv` to `track_147.csv` and the same drives as `.mat`, `Data/value_definitions.csv` (two note lines, then Request_ID, Value_ID, Name_en, Variable_name, Unit, Source (UDS request), Description, 223 rows), and `Data.sha512` (SHA-512 of the other 297 files). The loader reads the CSVs.

## Unit

One ID.3 Pro Performance. `scripts/checks/tum_id3_vs_tumftm.py` shows it is tumftm's ID1: at matching timestamps all 28,185 ID1 SOC readings and 330,778 pack voltage readings are identical (median difference 0), and the clocks agree. Maintainer's decision (2026-10-13): its extra signals belong to that unit, counted once, under tumftm. `fielddata.counting.CANDIDATE_RULES` counts 0 new units.

## Drives

148 drives, 2021-02-11 08:00:50 to 2021-12-08 14:14:20 (time column, ms since 1970, UTC, inferred), 2,168,330 rows at 0.1 s, about 60 hours of driving in all. Columns differ between drives: 8 to 178 per drive, 215 distinct across all.

## Columns (as released)

time (ms since 1970), hv_battery_current (A, "pack current"), hv_battery_voltage (V, "pack voltage", defined twice in value_definitions.csv), hv_soc (%), hv_temp_min and hv_temp_max (degC), hv_battery_temp_inlet and outlet, cell_voltage_1 to cell_voltage_108 (V), pack_temp_0, mileage (km), charger, climate, DC/DC and powertrain signals, and GPS and IMU channels. See definitions() for the full table.

What this release adds to tumftm's ID1 over 2021-02 to 2021-12: pack current and the 108 cell voltages. The tumftm schema notes that tumftm has neither.

## Cleaning

None known. `clean=True` masks nothing.

## Standard view

`fielddata.standard("tum_id3_2022", "ID3")` converts raw loader values without cleaning, resampling, or filling absent measurements. Drives differ in their columns, so a mapped column is present only where the drive released it. Time stays as released (`source__time`, ms since 1970); no time zone is assigned. Tier follows the converted columns (per-cell where cell voltages are present).

Native current sign: charge positive, measured, not stated by any source. Positive `hv_battery_current` goes with rising `hv_soc` in all 87 drives that change SOC by at least 2 % (0 opposite), and integrated current per SOC percent gives a median apparent capacity of 149.4 Ah against the paper's 2 x 78 Ah. The current is kept unchanged.
Where GB/T 32960 has a semantic match, standard names follow its vocabulary. A column absent from the release remains absent; no measurement column is synthesized.

| Authors' column | Our column | Conversion | Meaning and check evidence |
|---|---|---|---|
| `hv_battery_current` | `pack_current` | unchanged (A) | value_definitions.csv: "ID3 BMS HV battery current", A. Sign measured, [evidence](../../reports/checks/standard_view_evidence/tum_id3_2022.json) from `scripts/checks/standard_view_evidence.py`. |
| `hv_battery_voltage` | `pack_voltage` | unchanged (V) | Defined twice in value_definitions.csv (BMS battery voltage, and traction voltage at the power electronics). Measured: minus the sum of the 108 cell voltages, median 0.05 V (1st to 99th percentile -2.66 to 2.75 V, 53,435 rows), so it is the battery series voltage, [evidence](../../reports/checks/standard_view_evidence/tum_id3_2022.json) from `scripts/checks/standard_view_evidence.py`. |
| `hv_soc` | `soc` | unchanged (%) | value_definitions.csv: "ID3 HV SOC %". Raw range 5.2 to 99.6 %. |
| `hv_temp_min`, `hv_temp_max` | `temp_min`, `temp_max` | unchanged (degC) | value_definitions.csv: battery temperature min and max, degC. |
| `pack_temp_0` | `temperature` | unchanged (degC) | value_definitions.csv: "ID3 BMS temperature battery pack", degC. |
| `pack_temp_1` to `pack_temp_18` | `temp_001` to `temp_018` | unchanged (degC) | value_definitions.csv: "ID3 BMS temperature pack N", degC; released sensor positions. |
| `cell_voltage_1` to `cell_voltage_108` | `cell_v_001` to `cell_v_108` | unchanged (V) | value_definitions.csv: "ID3 BMS cell voltage N", V. Raw range 3.40 to 4.20 V. |

Not mapped: the charger, climate, DC/DC, powertrain, GPS and IMU channels, and `hv_battery_temp_inlet` and `outlet` (coolant, "?" in the definitions), which stay source-named.

Other released fields retain their source names or a `source__` prefix with values unchanged; metadata identifiers retain their documented names. A round trip checks value preservation and does not establish an undocumented sensor meaning.
