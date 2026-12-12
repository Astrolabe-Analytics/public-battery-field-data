# Message audit (design rule 6)

Rule 6 asks every warning or error to say, in plain words, what happened and give the one command or setting that fixes it. This audit lists the messages in fielddata/ that do not. No code was changed.

## Method

Every `raise X(...)`, `warnings.warn`, logger warning or error, and `print(..., file=sys.stderr)` in fielddata/ (tests excluded) was extracted with Python's ast module, 2026-12-09. Each was read and judged by hand. A message passes if it names what went wrong and either a command to run, a setting to change, or the valid values to pass (for example "system must be an integer from 1 through 28"). Messages raised inside processed-copy checks pass only where every caller wraps them with the build command. `ready_manifest` and `validate` are also called directly by `iter_load` and `load`, so their messages are listed.

## Counts

- Sites found: 152.
- Not messages (bare exit calls in `main()` entry points): 3.
- Messages that already meet rule 6: 56.
- Messages that do not: 93.

| File | Failing messages |
|---|---:|
| fielddata/processed.py | 38 |
| fielddata/_standard.py | 15 |
| fielddata/loaders/cornejo_stabl.py | 9 |
| fielddata/fetch.py | 6 |
| fielddata/loaders/changan.py | 6 |
| fielddata/loaders/cao.py | 3 |
| fielddata/loaders/ppl.py | 3 |
| fielddata/loaders/_snippets.py | 2 |
| fielddata/loaders/deng.py | 2 |
| fielddata/loaders/m5bat_pbacid.py | 2 |
| fielddata/loaders/rwth_home.py | 2 |
| fielddata/loaders/ku_leuven_bev.py | 1 |
| fielddata/loaders/li2026_evfault.py | 1 |
| fielddata/loaders/tongji_rest.py | 1 |
| fielddata/loaders/xie.py | 1 |
| fielddata/registry.py | 1 |

## Messages to reword

Placeholders in braces stand for the values the code fills in. Suggested wording keeps the same facts and adds the fix.

| File | Line | Message | Suggested wording |
|---|---:|---|---|
| fielddata/_standard.py | 141 | standard view is not implemented for {package} | {package} has no standard view yet. Use fielddata.load('{package}') for the released columns. |
| fielddata/_standard.py | 152 | {package}: specify one unit | {package}: choose one unit, for example fielddata.standard('{package}', unit=...). fielddata.systems('{package}') lists the valid units. |
| fielddata/_standard.py | 159 | cao {name}: column meanings not established for GIS | cao {name}: the GIS columns have no established meaning, so there is no standard view. Use fielddata.load('cao', brand='GIS', ...) for the released columns. |
| fielddata/_standard.py | 161 | ppl: unknown unit {name} | ppl: unknown unit {name}. fielddata.systems('ppl') lists the valid units. |
| fielddata/_standard.py | 297 | {package} {name}: raw frame contains another unit | {package} {name}: the raw frame holds rows from another unit. Pass the frame returned by fielddata.load('{package}', unit={name}). |
| fielddata/_standard.py | 332 | stanford_ev: standard time needs the released session identifier | stanford_ev: the frame has no released session identifier, so standard time cannot be set. Pass the frame returned by fielddata.load('stanford_ev', ...). |
| fielddata/_standard.py | 373 | rwth-android: cannot normalize current without the released manufacturer field | rwth-android {name}: the released manufacturer field is missing, so current cannot be normalized. Use fielddata.load('rwth-android', ...) for native current. |
| fielddata/_standard.py | 394 | changan {name}: unexpected sensor count in {source} | changan {name}: {source} has an unexpected number of sensor columns. Run python -m fielddata.verify changan to check the files. |
| fielddata/_standard.py | 503 | {package}: unknown archive {archive} | {package}: unknown archive {archive}. fielddata.systems('{package}') lists the archives. |
| fielddata/_standard.py | 520 | {package}: streaming standard view supports schaeffer, zhang2023, evbattery and stanford_ev | {package}: streaming by archive works only for schaeffer, zhang2023, evbattery and stanford_ev. Use fielddata.iter_standard('{package}', unit=...) instead. |
| fielddata/_standard.py | 536 | xie: bulk raw loader omitted a requested unit | xie: the raw loader returned fewer units than requested. Run python -m fielddata.fetch xie to download it again, then python -m fielddata.verify xie. |
| fielddata/_standard.py | 552 | deng: bulk raw loader omitted a requested pack | deng: the raw loader returned fewer packs than requested. Run python -m fielddata.fetch deng to download it again, then python -m fielddata.verify deng. |
| fielddata/_standard.py | 565 | ppl: no annual ESS files selected or held | ppl: no annual ESS files are held. Run python -m fielddata.fetch ppl. |
| fielddata/_standard.py | 583 | standard view is not implemented for {package} | {package} has no standard view yet. Use fielddata.load('{package}') for the released columns. |
| fielddata/_standard.py | 600 | {package}: systems() does not expose a unit column | {package}: systems() has no unit column, so the standard view cannot pick a unit. Use fielddata.load('{package}') instead. |
| fielddata/fetch.py | 127 | could not find a record number in {url} | Could not find a record number in {url}. The registry entry for this release needs a valid record URL (fielddata/registry.py); please report it. |
| fielddata/fetch.py | 157 | could not find a Mendeley Data id in {url} | Could not find a Mendeley Data id in {url}. The registry entry for this release needs a valid Mendeley URL (fielddata/registry.py); please report it. |
| fielddata/fetch.py | 247 | invalid GitHub repository URL: {url} | Invalid GitHub repository URL {url} in the registry (fielddata/registry.py); please report it. |
| fielddata/fetch.py | 347 | downloaded {partial.stat().st_size} bytes, expected {expected_size} | Download incomplete: got {size} of {expected_size} bytes. Run the same python -m fielddata.fetch command again to retry. |
| fielddata/fetch.py | 471 | the {plan.source_kind} record returned no data files | The {source_kind} record returned no data files. Check the record in a browser, then run python -m fielddata.fetch {package} again. |
| fielddata/fetch.py | 520 | Download failed: {error} | Download failed: {error}. Run the same python -m fielddata.fetch command again to retry. |
| fielddata/loaders/_snippets.py | 90 | {package}: no snippets found for {name} | {package}: no snippets found for {name}. fielddata.systems('{package}') lists the valid units. |
| fielddata/loaders/_snippets.py | 111 | snippet arrays in a batch have different widths | {package}: snippet arrays in one batch have different widths, so the archive may be damaged. Run python -m fielddata.fetch {package} to download it again, then python -m fielddata.verify {package}. |
| fielddata/loaders/cao.py | 30 | cannot infer names for {which} width {width} | Cannot name the {which} columns for width {width}. Use names='generic'. |
| fielddata/loaders/cao.py | 118 | unknown Cao brand: {brand} | Unknown Cao brand {brand}. Use DTI, QAS or GIS. |
| fielddata/loaders/cao.py | 127 | {which}.pkl not found for {brand} vehicle {vehicle} | {which}.pkl is missing for {brand} vehicle {vehicle}. Run python -m fielddata.fetch cao to download it again, then python -m fielddata.verify cao. |
| fielddata/loaders/changan.py | 168 | changan {name}: text outside the known string columns | changan {name}: text outside the known string columns, which the arrow reader cannot reproduce. Use engine='pandas'. |
| fielddata/loaders/changan.py | 171 | changan {name}: per-cell string without a separator | changan {name}: a per-cell string has no separator, which the arrow reader cannot reproduce. Use engine='pandas'. |
| fielddata/loaders/changan.py | 187 | changan: quoted field spans lines | changan: a quoted field spans lines, which the arrow reader cannot reproduce. Use engine='pandas'. |
| fielddata/loaders/changan.py | 190 | changan: quoted block has a different column count | changan: a quoted block has a different column count, which the arrow reader cannot reproduce. Use engine='pandas'. |
| fielddata/loaders/changan.py | 209 | changan: duplicate or empty header names | changan: duplicate or empty header names, which the arrow reader cannot reproduce. Use engine='pandas'. |
| fielddata/loaders/changan.py | 234 | changan: pyarrow could not parse a row ({error}) | changan: pyarrow could not parse a row ({error}). Use engine='pandas'. |
| fielddata/loaders/cornejo_stabl.py | 40 | {PACKAGE}: expected one publisher archive root, got {sorted(roots)} | cornejo_stabl: expected one publisher archive root, found {roots}. Run python -m fielddata.fetch cornejo_stabl to download it again, then python -m fielddata.verify cornejo_stabl. |
| fielddata/loaders/cornejo_stabl.py | 65 | {PACKAGE}: unknown or ambiguous recording {recording} | cornejo_stabl: unknown or ambiguous recording {recording}. Use a full name such as 'cycles/cell_voltages'; release_files() lists them. |
| fielddata/loaders/cornejo_stabl.py | 74 | {PACKAGE}: unsupported measurement table {name} | cornejo_stabl: {name} is not a measurement table this loader reads. release_files() lists the files; load() reads the measurement tables. |
| fielddata/loaders/cornejo_stabl.py | 90 | {PACKAGE}: unrecognized cell-voltage channel {column} | cornejo_stabl: unrecognized cell-voltage channel {column}, so the file may differ from the release. Run python -m fielddata.fetch cornejo_stabl to download it again, then python -m fielddata.verify cornejo_stabl. |
| fielddata/loaders/cornejo_stabl.py | 93 | {PACKAGE}: unexpected cell indices in {column} | cornejo_stabl: unexpected cell indices in {column}, so the file may differ from the release. Run python -m fielddata.fetch cornejo_stabl to download it again, then python -m fielddata.verify cornejo_stabl. |
| fielddata/loaders/cornejo_stabl.py | 97 | {PACKAGE}: no logical-cell voltage channels | cornejo_stabl: no logical-cell voltage channels in this table. Run python -m fielddata.fetch cornejo_stabl to download it again, then python -m fielddata.verify cornejo_stabl. |
| fielddata/loaders/cornejo_stabl.py | 119 | {PACKAGE}: invalid module {module} | cornejo_stabl: invalid module {module}. cells() lists the modules. |
| fielddata/loaders/cornejo_stabl.py | 131 | {PACKAGE}: duplicate timestamps in {recording} | cornejo_stabl: duplicate timestamps in {recording}, so the file may be damaged. Run python -m fielddata.fetch cornejo_stabl to download it again, then python -m fielddata.verify cornejo_stabl. |
| fielddata/loaders/cornejo_stabl.py | 136 | {PACKAGE}: duplicate cell-voltage timestamps | cornejo_stabl: duplicate cell-voltage timestamps, so the file may be damaged. Run python -m fielddata.fetch cornejo_stabl to download it again, then python -m fielddata.verify cornejo_stabl. |
| fielddata/loaders/deng.py | 69 | Deng loader requires UnRAR, for example C:\Program Files\WinRAR\UnRAR.exe | The Deng archive is RAR. Install WinRAR (UnRAR.exe in C:\Program Files\WinRAR) or put unrar on PATH, then retry. |
| fielddata/loaders/deng.py | 76 | pack not present for deng: {pack} | deng: pack {pack} is not in the release. fielddata.systems('deng') lists the packs. |
| fielddata/loaders/ku_leuven_bev.py | 73 | {_PACKAGE}: no session {session} for {name} | ku_leuven_bev: {name} has no session {session}. sessions() lists them. |
| fielddata/loaders/li2026_evfault.py | 75 | {_PACKAGE}: unknown window {w} | li2026_evfault: unknown window {w}. Windows are numbered 0 to 3406. |
| fielddata/loaders/m5bat_pbacid.py | 101 | years not present for {source}: {missing} | m5bat-pbacid: years {missing} are not held for {source}. Run python -m fielddata.fetch m5bat-pbacid, or choose from the years the release covers. |
| fielddata/loaders/m5bat_pbacid.py | 162 | years not present for {source}: {missing} | m5bat-pbacid: years {missing} are not held for {source}. Run python -m fielddata.fetch m5bat-pbacid, or choose from the years the release covers. |
| fielddata/loaders/ppl.py | 78 | year not present for ppl: {year} | ppl: year {year} is not held. Run python -m fielddata.fetch ppl, or choose a year from fielddata.systems('ppl'). |
| fielddata/loaders/ppl.py | 99 | years not present for ppl: {missing} | ppl: years {missing} are not held. Run python -m fielddata.fetch ppl, or choose years from fielddata.systems('ppl'). |
| fielddata/loaders/ppl.py | 140 | year not present for ppl: {year} | ppl: year {year} is not held. Run python -m fielddata.fetch ppl, or choose a year from fielddata.systems('ppl'). |
| fielddata/loaders/rwth_home.py | 79 | {_PACKAGE}: system {name} has no month {m} | rwth-home: system {name} has no month {m}. fielddata.systems('rwth-home') lists each system's months. |
| fielddata/loaders/rwth_home.py | 100 | {_PACKAGE}: system {name} has no month {m} | rwth-home: system {name} has no month {m}. fielddata.systems('rwth-home') lists each system's months. |
| fielddata/loaders/tongji_rest.py | 107 | {_PACKAGE}: no feature workbook named {name} | tongji_rest: no feature workbook named {name}. fielddata.systems('tongji_rest') lists them. |
| fielddata/loaders/xie.py | 91 | {_PACKAGE}: unknown unit(s) {missing} | xie: unknown unit(s) {missing}. fielddata.systems('xie') lists the valid units. |
| fielddata/processed.py | 53 | {package}: invalid copy policy {row['policy']} | {package}: copy policy {policy} is not valid. Use small or large in fielddata/copy_policy.csv. |
| fielddata/processed.py | 55 | {package}: no copy policy recorded | {package} has no entry in fielddata/copy_policy.csv. Add one (small or large) or report it. |
| fielddata/processed.py | 435 | no loader module for {self.package} | No loader module for {package}. Check the package id against fielddata.registry.PACKAGES. |
| fielddata/processed.py | 595 | {package} {unit}: manifest identity mismatch | {package} {unit}: the copy's manifest belongs to a different release or unit. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 597 | {package} {unit}: copy lacks full column-stat verification | {package} {unit}: the copy was never fully verified against its source. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 599 | {package} {unit}: loader hash changed | {package} {unit}: the loader changed since the copy was built. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 601 | {package} {unit}: copy is not raw-after-conversion | {package} {unit}: the copy is not a raw-after-conversion copy. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 605 | {package} {unit}: invalid part row counts | {package} {unit}: the copy's part row counts are invalid. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 609 | {package} {unit}: invalid part path | {package} {unit}: the copy lists an invalid part path. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 611 | {package} {unit}: missing or damaged part {part['file']} | {package} {unit}: part {file} is missing or damaged. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 674 | {package} {unit}: existing copy is cleaned | {package} {unit}: the existing copy holds cleaned values, so it cannot be certified as raw. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 688 | {package} {unit}: existing copy differs from current loader row count or stats | {package} {unit}: the existing copy differs from the current loader's rows or statistics. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 705 | Processed data and scratch space must not be written to C: | Processed copies and scratch space cannot go on drive C:. Set data_root in config/local.toml to a folder on another drive. |
| fielddata/processed.py | 762 | {package}: registry does not declare loader input files | {package}: the registry lists no loader input files. Report it; fielddata/registry.py needs a files entry. |
| fielddata/processed.py | 766 | {package}: unsupported data-file range {pattern} | {package}: data-file range {pattern} is not supported. Report it; fielddata/registry.py needs a plain range. |
| fielddata/processed.py | 777 | {package}: no loader input files held | {package}: none of its input files are held. Run python -m fielddata.fetch {package}. |
| fielddata/processed.py | 785 | {package}: no loader input files held | {package}: none of its input files are held. Run python -m fielddata.fetch {package}. |
| fielddata/processed.py | 812 | {package} {name}: no committed checksum to verify against | {package} {name}: no committed checksum to verify against. Run python -m fielddata.verify {package} after the checksum is added, or report it. |
| fielddata/processed.py | 822 | {package} {name}: size mismatch, expected {expected_size}, found {before.st_size} | {package} {name}: size is {found} bytes, expected {expected_size}. Run python -m fielddata.fetch {package} to download it again, then python -m fielddata.verify {package}. |
| fielddata/processed.py | 825 | {package} {name}: checksum mismatch | {package} {name}: checksum does not match the release. Run python -m fielddata.fetch {package} to download it again, then python -m fielddata.verify {package}. |
| fielddata/processed.py | 828 | {package} {name}: source changed while hashing | {package} {name}: the file changed while it was being hashed. Wait for any copy or download to finish, then run python -m fielddata.verify {package}. |
| fielddata/processed.py | 858 | {package} {unit}: manifest identity mismatch | {package} {unit}: the copy's manifest belongs to a different release or unit. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 860 | {package} {unit}: producing code changed | {package} {unit}: the code that produced the copy has changed. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 862 | {package} {unit}: source content changed | {package} {unit}: the source files changed since the copy was built. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 865 | {package} {unit}: manifest has no output parts | {package} {unit}: the copy's manifest lists no output parts. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 869 | {package} {unit}: invalid part path | {package} {unit}: the copy lists an invalid part path. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 871 | {package} {unit}: missing or damaged part {part['file']} | {package} {unit}: part {file} is missing or damaged. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 874 | {package} {unit}: part shape disagrees with manifest | {package} {unit}: a part's shape disagrees with the manifest. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 876 | {package} {unit}: total rows disagree with manifest | {package} {unit}: the copy's total rows disagree with its manifest. Rebuild the copy with: python -m fielddata.processed {package}. |
| fielddata/processed.py | 903 | {package} {unit}: no processed partition {month} | {package} {unit}: the copy has no partition for {month}. Read the manifest's month list, or load without month. |
| fielddata/processed.py | 933 | {self.package} {self.unit}: part-count guard exceeds {MAX_UNIT_PARTS} | {package} {unit}: the copy would need more than {MAX_UNIT_PARTS} parts. Report it; the writer's part size needs raising for this unit. |
| fielddata/processed.py | 935 | {self.package} {self.unit}: average part holds fewer than {MIN_AVERAGE_PART_ROWS} rows | {package} {unit}: the copy's parts average fewer than {MIN_AVERAGE_PART_ROWS} rows. Report it; the writer's buffering needs raising for this unit. |
| fielddata/processed.py | 1004 | {column}: unsupported mixed source value {type(value).__name__} | {column}: mixed value types ({type}) cannot be written to Parquet. Report it; the converter needs a rule for this column. |
| fielddata/processed.py | 1031 | {self.package} {self.unit}: no data, processed copy not created | {package} {unit}: the loader returned no rows, so no copy was made. Run python -m fielddata.verify {package} to check the source files. |
| fielddata/processed.py | 1041 | {self.package} {self.unit}: Parquet row count or column stats differ from input | {package} {unit}: the new copy's rows or column statistics differ from the source. Nothing was kept. Run python -m fielddata.verify {package}, then build again. |
| fielddata/processed.py | 1058 | {package} {source['file']}: source changed during build | {package} {file}: the source changed during the build. Wait for any copy or download to finish, then build again. |
| fielddata/processed.py | 1082 | {package}: unknown units {sorted(missing)} | {package}: unknown units {missing}. fielddata.systems('{package}') lists the valid units. |
| fielddata/processed.py | 1165 | {package}: loader omitted pending sessions {sorted(missing)[:5]} | {package}: the loader skipped sessions {missing}. Run python -m fielddata.verify {package}, then build again. |
| fielddata/registry.py | 428 | unknown package {package} | Unknown package {package}. fielddata.registry.PACKAGES lists the package ids. |

## Notes

- Many failing messages are internal integrity checks (checksum, manifest and part checks). Their fix is the same for a user: download again (`python -m fielddata.fetch`), verify (`python -m fielddata.verify`) or rebuild the copy (`python -m fielddata.processed`). One shared helper that appends the right command would fix most of processed.py at once.
- Six changan messages come from the optional arrow reader. Their one fix is `engine='pandas'`.
- Suggested names such as `release_files()`, `cells()` and `sessions()` follow the helpers each loader already exposes; check each when the wording is changed.
