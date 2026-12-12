# Cornejo/STABL second-life storage

Source: Cornejo et al., *Estimating the Health and State of Charge of Each Cell
in a Second-Life Battery System from Field Data*, arXiv:2609.04487v1.
The held PDF includes the supplementary material, pages 26 to 35.
The MIT software/data archive is Zenodo 10.5281/zenodo.22281621, v0.1.0.
The README's case-study section identifies the field dataset and the reference
workflow. The publisher archive stays intact and is never extracted by the loader.

## Units and channels

The paper, page 3, describes one STABL research BESS using an MMC topology.
There are three phases, each containing nine independently switched modules.
Each module contains twelve series-connected logical cells, each a parallel pair
of GS Yuasa LEV50N LMO/graphite physical cells. A logical cell has one shared
terminal-voltage measurement. The nominal capacity is 100 Ah per logical
cell/module, made from two rated 50 Ah physical cells.

`cell_voltage_<phase>_<module>_1_<cell>` identifies the phase, module,
fixed board index and logical-cell position. The author code
`yuasa/src/model.jl:cell_dataset` selects that exact pattern.
`yuasa/scripts/main.jl:cell_ids` enumerates phase, module and cell indices.
`cells()` validates and numerically sorts those indices without changing the
lexicographic publisher column order returned by `load()`.
`systems()` describes one system, not one unit per module.
Ledger C1 counts the stated parallel multiplicity as physical cells.
The measured channel map and computed physical-cell count are saved in
`reports/candidates/cornejo_stabl/cell_map.csv` by the facts script.

## Field and auxiliary recordings

`load()` defaults to `cycles/cell_voltages`. A recording is selected by its path
relative to `yuasa/data/`, with or without the CSV or Parquet extension.
Only published measurement tables are accepted. `release_files()` lists the
held members and `source()` reads author code and documentation.

The seven `FIELD_RECORDINGS` are cycling telemetry: logical-cell voltage and
onboard SOC, module voltage, average current, RMS current, sensor temperature
and derating limits. Page 3 describes the controlled cycling window as a load
profile representative of field operation, with telemetry recorded during
normal operation. This is a short prototype experiment, not a long-term aging
record. Channels are asynchronous, and individual channels contain blanks.

`cycles/oscilloscope_p1_m9` is an independent current reference that overlaps
and extends beyond the cycling telemetry, not extra field time or another battery. Page 3 and
`yuasa/src/model.jl:cell_dataset_osci` identify `MEAS1` as the current probe.
`MEAS3` is retained without an invented physical meaning.

The two `validation/combined_log_*` files are publisher-released Parquet files,
read directly in memory from the unchanged archive. They are dedicated
low-power reference measurements, not generated collection copies.
Page 9 identifies phase P3, all nine modules logged, with P3M5 excluded from
the eight-module comparison because its faulty logical cell was fixed.
`yuasa/scripts/reference.jl` and `validation.jl` map rig module m to P3Mm.
The code says the cell was replaced, whereas pages 9 and 14 describe repair
of its busbar contact. This difference is retained, not resolved by assumption.
`validation/reference_ocv` is a derived pseudo-OCV reference with columns
`v` and `soc`, not a time series or an independent battery.
`yuasa/scripts/reference.jl` constructs it from charge/discharge curves.
Hyperparameter and exported model JSON members are model outputs, not telemetry.

## Values, time and sign

The raw interface retains all numeric values, columns, row order and missing
samples. Only `_time` and `timestamp_utc` are parsed as UTC timestamps.
Cycling CSVs carry explicit UTC offsets. Reference files use UTC by their
timestamp column name, with naive publisher timestamps interpreted as UTC,
not a locally inferred zone.
Voltage is in V, average and RMS current in A, and temperature in degrees C
(paper page 3, Figure 1 and `yuasa/src/model.jl`).
SOC is onboard telemetry, not a direct measurement or the fitted SOC of the
paper. Its exact onboard estimator is not specified.

Native signed average current is discharge positive. The author code
`cell_dataset`, `module_dataset` and `cell_dataset_osci` negates it before
Coulomb counting. The paper's equations 4 and 6 on pages 15 to 16 use charge
positive. `load()` preserves native current. `standard(module="P1M1")`
negates signed module current to charge positive, retains module-specific
names, and outer-aligns original timestamps without interpolation or filling.
There is no invented pack current, pack SOC or fixed series pack voltage:
MMC modules switch independently. RMS current is unsigned and is never used
as a signed charge/discharge current.

No sentinel convention is documented by the README or measurement-loading
code. `clean=True` masks nothing. No extreme values or whole rows are dropped.
The publisher's model interpolates current and temperature and inserts missing
voltage timestamps (`model.jl`, paper page 16). This loader does neither.
Per-recording and per-channel raw ranges, missing counts and observed cadence
are saved in `recordings.csv` and `channels.csv` beside the intake facts.

## Counts, ratings and faults

`python scripts/facts/cornejo_stabl.py` produces every measured count and range.
Calendar coverage uses only the raw cycling-telemetry envelope once per system.
Module spans, simultaneous channels, oscilloscope time and later reference
time are not added. The envelope includes gaps and is not gap-free observation
time. The paper's narrower model-fit window is explicitly selected in
`yuasa/scripts/main.jl`, rather than representing all released timestamps.

Nominal system voltage and energy are not stated in the reviewed sources.
LMO is outside the permitted 3.2 V LFP / 3.6 V NMC-class convention, so no
new nominal-voltage convention or energy estimate is introduced. Capacity
is the stated nominal 100 Ah per module, not a claimed whole-system Ah rating.
Degraded fitted capacities are not nominal ratings.

Unlike the initial screening note, the paper explicitly reports two faults.
Pages 3 and 14 name P1M6C1 and P3M5C12 and trace them to busbar contacts.
Ledger F1 counts two faulty logical-cell contacts in one system, not four
faulty physical cells or two additional faulty systems.
The synthetic sensor-bias experiment in Figure S7 is excluded.
No fault-onset timestamps or machine-readable fault-label channel are supplied.
