# Xie current sign check

Reproduce: `python scripts/checks/xie_current_sign.py` with the Xie data available and LIBARCHIVE set on Windows.

The CSV records every device using raw loader values (no cleaning). Negative shares use all finite current values, and also nonzero values separately.

The release does not provide an independent pack-voltage channel or SOC. Instead, consecutive rest-to-load transitions compare the median change of the same positive cell-voltage channels, excluding zero-filled or missing slots from each pair. The previous current is at most 0.1 in magnitude, the next is above 2 and at most 50, and the interval is greater than zero and at most 120 seconds. At least eight common positive channels are required. Current and time limits follow the existing source-audit check, but this check requires a positive interval and compares changes on the same channels.

Raw candidates before these safeguards: 344. Of these, 0 have a nonpositive interval and 0 further pairs have fewer than eight common positive channels.

The earlier source-audit calculation, reproduced with its `DatetimeIndex.asi8 / 1e9` expression, counts 382 positive-current steps (330 rises) and 606 negative-current steps (574 falls). This expression assumes nanosecond index storage. Here the loader produces an index in ms, so the expression makes elapsed times 1,000,000 times too small and does not enforce its claimed 120-second limit. The current check uses timedeltas in seconds instead.

A unit is classified only with at least three nonzero voltage changes and at least 75% agreeing with one convention. This is a descriptive heuristic, not proof of each unit's wiring. Ties do not vote. Units without enough or consistent evidence are indeterminate.

Raw results: 5 of 271 devices (1.8%) are consistent with charge positive, 0 (0.0%) with discharge positive, and 266 (98.2%) are indeterminate.

Negative current occurs in 163 of 271 devices (60.1%); 1217 of 20780 finite current values (5.9%) are negative, including 1217 of 1857 nonzero values (65.5%).

Among the 5 assessable devices, 5 are charge positive and 0 are discharge positive.

The check cannot establish a release-wide convention for indeterminate devices, even when the assessable devices agree. Sparse and selective uploads can bias which transitions are visible.
