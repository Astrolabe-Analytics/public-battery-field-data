# Xie validation stage 2b

Reproduce: `python scripts/checks/validation/xie_stage2b.py`.

This check reads the staged validation YAML and saved reports only. It does not rescan released data.

All 16 required items load in order. Status counts: Agree 2, Conflict 4, Inferred 5, Measured 4, Stated 1.

The saved sign check supports charge positive in only five devices and is indeterminate for 266. Our Xie rules use only absolute current magnitude, have no sign-dependent branch and are therefore unaffected by the sign.

The released CSV label version differs from the paper table. The released distinct-cell counts are 24/28/35/29 for codes 1/2/3/4, with 14 double-labelled cells, rather than the paper's 26/31/34/18. The release is the measured basis for released-data calculations.
