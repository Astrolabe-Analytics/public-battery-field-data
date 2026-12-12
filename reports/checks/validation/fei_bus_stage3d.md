# fei_bus stage 3d: missing-value and placeholder scan

Checked 4 bus files, 662 rows total, through the raw loader (clean has no effect).
NaN values found across SOH, SOH(OCV) and mileage: 0.
Values matching a common placeholder magnitude (0, -1, 9999, -9999, 65535, 99999, 1000000) in SOH, SOH(OCV) or mileage: 0.

 unit  rows  SOH_nan  SOH_min  SOH_max  SOH_sentinel_hits  SOH(OCV)_nan  SOH(OCV)_min  SOH(OCV)_max  SOH(OCV)_sentinel_hits  mileage_nan  mileage_min  mileage_max  mileage_sentinel_hits
 vin1   101        0    0.478    0.970                  0             0         0.709         1.190                       0            0        443.3     241514.6                      0
 vin5   161        0    0.547    0.973                  0             0         0.736         1.137                       0            0         51.7     243601.1                      0
vin12   329        0    0.790    1.028                  0             0         0.893         1.315                       0            0       2082.9     262626.6                      0
vin19    71        0    0.552    0.980                  0             0         0.783         1.342                       0            0      20613.0     119122.5                      0
