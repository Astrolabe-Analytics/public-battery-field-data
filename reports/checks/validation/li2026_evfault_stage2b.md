# Li EV snapshots validation stage 2b

Reproduce: `python scripts/checks/validation/li2026_evfault_stage2b.py`.

This check reads only the staged validation YAML, package facts and the saved Li linking report. It does not rescan released data.

All 16 required items load in order. Status counts: Agree 3, Conflict 1, Inferred 2, Measured 5, Stated 3, Unknown 2.

The 99-vehicle paper count is stated, not recoverable from identifiers in the release. The fault-paper grouping uses healthy-cell rest-offset fingerprints, splits file-order runs at a low correlation threshold and merges highly similar blocks, giving 87 groups: 77 with an author label and 10 without. The public linking check has no same-vehicle ground truth and threshold-dependent chains, so the grouping has low certainty, can merge vehicles and must not be presented as released vehicle IDs.
