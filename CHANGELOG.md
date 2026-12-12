# Changelog

## v1.4.0 (2026-12-11)

Changes since v1.3.0:

- **New release 38: `cornejo_stabl`.** Field logs of a second-life battery storage system from TUM and STABL (one system, 27 modules, 648 physical cells, MIT licence), with its loader, notebook, facts and data card.
- **Validated data cards for every release.** Each of the 49 data cards (38 releases, with Cao, EVBattery, Zhang and Bilfinger 2025 split into their subsets) checks 20 items against the release files and the authors' sources: current sign and units, voltage units, sampling, timestamps and time zone, channel order, temperature, SOC, pack voltage, placeholders, chemistry, pack configuration, nominal voltage, capacity, unit identity, windows, labels and their basis, vehicle type and publisher alterations. Each item says where its answer comes from (Stated, Measured, Agree, Computed, Inferred, Conflict, Unknown or Not logged).
- **Status grid on the dashboard.** One row per card and one column per item, coloured green (Agree, Measured, Stated, Computed), grey (Not logged) or amber (Conflict, Inferred or Unknown, each with a written reason). No item is left unchecked. Each cell links to its card. The dashboard release cards also show what each release logs and its key caveats.
- **Differences appendix.** `docs/RELEASE_PAPER_DIFFERENCES.md` lists every place where a release's files and its paper disagree (counts, labels, units and encoding, cleaning), merged with the paper-versus-release comparisons of Table 4.
- **EVBattery licence is now CC BY 4.0.** The same three archives are deposited on figshare (CC BY-NC-SA 4.0) and on Mendeley Data as "EV field datasets Tsinghua" (CC BY 4.0, doi 10.17632/mcsh4hnb8b.1); their checksums match, so the less restrictive licence applies. Both deposits are cited.
- **Standard views for seven more releases or parts.** `giu_ebike` (e-bike pack), `m5bat-pbacid` Pb1:bsc, `tum_id3_2022`, `tumftm`, `shenzhen_charging`, `cell_to_pack` (field packs) and `rise_conbat` (the 29 modules with module identifiers) now have the common view with charge-positive current where current is released. What stays unmapped, and why, is written in `docs/STANDARD.md`.
- **PPL timestamps changed: every PPL timestamp moves 5 hours.** The PPL files record time as US Eastern Standard Time (UTC-5, no daylight saving; inferred from clock alignment, the authors do not state a zone). `fielddata.load("ppl")` now converts them to UTC, so each timestamp is 5 hours later than the released wall-clock value (for example, `2021-12-31 19:00` becomes `2022-01-01 00:00 UTC`). Values and counts are unchanged, but any time-of-day result for PPL (daily profiles, hour-of-day patterns, alignment with other data) changes.
- **Application classes for electric vehicles renamed.** The class "passenger EV" is split by what each card's "Vehicle type" item says: "passenger car" where the authors state passenger cars or name the car models (Bilfinger 2024, 2025 and 2026, Deng taxis, KU Leuven, Stanford EV, TUM ID.3 2022, TUM FTM, VED, and the two Zhou cars), and "EV (type not disclosed)" where they do not (Beijing EV, Cao, Changan, EVBattery, Li EV faults, Shenzhen charging, Tongji, Zhang). Totals by class, Table 2, Figure 1 and the dashboard filter use the new classes.
- **Loader warnings.** When a large release is read from its original files because it has no fast copy, the package warns once per release per session, in plain words, and gives the command that builds the copy. Small releases without a copy stay quiet.
- **Optional fast copies of large releases.** `python -m fielddata.processed RELEASE` builds a checked Parquet copy once, which later reads use. Copies are optional; without one the package reads the original files and says once per release that a copy would be faster. Large releases are marked "Large" on the dashboard.
- Added dependency locks, safer configured download destinations, Battery Data Commons registry identifiers, and portability and validation tests. Public AGV headings now read "UNIMORE AGV release", with the published package ID unchanged.

## v1.3.0 (2026-11-24)

- Added the released EV fault snapshots (`li2026_evfault`) and e-bike pack logs (`giu_ebike`), bringing the admitted collection to 37 releases.
- Kept the separate AGV intake candidate outside the admitted collection.
- Revised fault counting to distinguish charging-session labels and voltage-snapshot labels from faults in identified batteries. Used the EV fault paper's vehicle-level counts rather than treating every labelled snapshot as a separate battery fault.
- Updated the descriptor, tables and dashboard. A follow-up citation correction restored `cff-version: 1.2.0` and `version: 1.3.0`.
- Release tag: `v1.3.0`, commit `c1ea6586c307009850609ffaff5cef17f8f731b2`. Version DOI: [10.5281/zenodo.24518736](https://doi.org/10.5281/zenodo.24518736).

The GitHub publication timestamp is 2026-11-25 UTC. The date above follows the local release log.

## v1.2.0 (2026-10-16)

- Expanded the collection to 35 releases, including additional vehicle, charging, rest, stationary-storage and satellite data.
- Refined physical-cell counts, overlapping-unit and observation-time deductions, chemistry labels and the distinction between stated and computed energy.
- Added download routes and verified holdings for the newly admitted releases, with regenerated tables and dashboard.
- Corrected the two damaged preview/timeline PNGs carried by the v1.1 tagged archive.
- Release tag: `v1.2.0`, commit `82718974b1bc0827526a851e6459a6628fbe4e99`. Version DOI: [10.5281/zenodo.23422151](https://doi.org/10.5281/zenodo.23422151).

## v1.1.0 (2026-10-07)

- Added the Aitio and Howey off-grid solar-home-system release as release 23.
- Applied the reference-year rule and refreshed the timeline, descriptor and counts. Counted the shared 49-vehicle fleet once.
- Improved clean-machine quick-start instructions, missing-data messages and dashboard totals.
- Recorded an archive erratum: two image files in the tagged snapshot were damaged. The paper's embedded figure was unaffected, and the repository images were corrected in v1.2.0.
- Release tag: `v1.1.0`, commit `5cc749bb960c9439ef1f50315d817616974e37ac`. Version DOI: [10.5281/zenodo.23203256](https://doi.org/10.5281/zenodo.23203256).

## v1.0.0 (2026-10-05)

- First public collection of 22 battery field-data releases.
- Published original-source links, per-release licences, loaders, schema notes, executed notebooks, deterministic summary tables and a searchable dashboard.
- Included checksum verification, a resumable downloader, a quick start and automated checks. Author data was not copied into the code repository.
- Release tag: `v1.0.0`, commit `584bfc283b9fda2a703d4d5f062286222ddb3e51`. Version DOI: [10.5281/zenodo.23150593](https://doi.org/10.5281/zenodo.23150593).

## Sources

The v1.0 to v1.3 entries were backfilled from the dated development shipping logs and verified against the published [release tags](https://github.com/Astrolabe-Analytics/public-battery-field-data/tags) and [release records](https://github.com/Astrolabe-Analytics/public-battery-field-data/releases). Development comparison baseline: `72a2efb89eeceaa67da78d451503612ce8d36cbd`, the v1.3 citation follow-up. The version-independent collection DOI is [10.5281/zenodo.23150592](https://doi.org/10.5281/zenodo.23150592).
