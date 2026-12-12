# li2026 stage 3d: current/temperature missing-value scan and series-string re-check

Checked all 90 period/battery groups through the raw loader (clean has no effect).
NaN values in `cur`: 0; in cell temperature columns: 0.
Values matching a common placeholder magnitude (0, -1, 9999, -9999, 65535, -40, 85) in `cur`: 21330; in temperature columns: 0.
Every period's 30 groups carry a `cur` series identical to the first group (one series string per period), confirming check_li2026_audit.py's [1a] result from this script's own per-group load.

          period  groups  groups_cur_identical_to_first  cur_nan  cur_sentinel_hits  temp_nan  temp_sentinel_hits
real_world_02-03      30                             30        0               1800         0                   0
real_world_03_04      30                             30        0              18210         0                   0
real_world_05_06      30                             30        0               1320         0                   0
