## 1-2. Stranded (n=5) vs completed (n=31) anchors at creation
| feature | stranded mean | stranded values | completed mean | completed median | perm p |
|---|---|---|---|---|---|
| t_in_window | +26.848 | 21.3, 14.4, 18.4, 21.2, 59 | +23.004 | +17.810 | 0.588 |
| price | +0.348 | 0.35, 0.37, 0.4, 0.34, 0.28 | +0.457 | +0.450 | 0.033 |
| spread | +0.010 | 0.01, 0.01, 0.01, 0.01, 0.01 | +0.011 | +0.010 | 0.613 |
| imb1 | -0.345 | -0.0092, -0.998, -0.115, -0.476, -0.128 | -0.107 | -0.093 | 0.450 |
| imb4 | -0.145 | -0.0327, -0.19, -0.149, -0.269, -0.0827 | -0.008 | +0.009 | 0.260 |
| tape_age | +0.139 | 0.528, 0.046, 0.04, 0.046, 0.035 | +0.278 | +0.102 | 0.359 |
| lane_quote_age | +0.025 | -, 0.003, 0.036, 0.05, 0.012 | +0.037 | +0.018 | 0.482 |
| depth_bid4 | +1685.898 | 2.13e+03, 1.28e+03, 2.5e+03, 1.31e+03, 1.21e+03 | +2128.609 | +1812.070 | 0.313 |
| depth_ask4 | +2247.378 | 2.27e+03, 1.88e+03, 3.38e+03, 2.28e+03, 1.42e+03 | +2106.176 | +2099.360 | 0.700 |
| dmid_1s | +0.011 | 0, 0.03, 0.015, 0.01, 0 | +0.002 | +0.005 | 0.600 |
| dmid_5s | -0.003 | -0.04, 0.065, -0.01, 0.01, -0.04 | +0.000 | +0.020 | 0.910 |
| dmid_15s | -0.022 | -0.04, -, -0.09, 0.08, -0.04 | +0.016 | +0.030 | 0.350 |
| dmid_30s | -0.030 | -, -, -, -, -0.03 | +0.000 | +0.007 | 1.000 |
| flow_1s | -9.492 | 94.5, -115, -0.13, -143, 117 | -24.634 | +27.080 | 0.903 |
| flow_5s | +540.902 | 943, 372, 50.5, 1.57e+03, -231 | -144.772 | -151.550 | 0.111 |
| flow_15s | +1450.280 | 1.62e+03, 1.71e+03, 1.41e+03, 2.19e+03, 320 | -237.208 | +51.150 | 0.023 |
| flow_30s | +717.600 | 1.62e+03, 1.71e+03, 1.4e+03, 2.18e+03, -3.31e+03 | -477.512 | -329.570 | 0.216 |
| dA_1s_our | -0.370 | -0.32, -0.35, -0.41, -0.35, -0.42 | +0.011 | -0.070 | 0.148 |
| dA_5s_our | -1.708 | -1.07, -1.59, -1.84, -2.03, -2.01 | +0.112 | -0.280 | 0.171 |
| dA_15s_our | -3.252 | 0.21, -1.04, -1.01, -8, -6.42 | -0.209 | -1.340 | 0.416 |
| dA_30s_our | -1.954 | 14.3, 0.03, 0.13, -13.1, -11.2 | +0.644 | -2.000 | 0.744 |
| dist_our | -5.456 | 1.75, -1.98, -0.98, -9.83, -16.2 | +0.985 | -1.840 | 0.296 |
| dist_raw_our | -18.860 | -16.6, -16.7, -30.9, -1.74, -28.4 | -2.119 | -2.588 | 0.217 |
| raw_minus_avg_our | -13.404 | -18.3, -14.7, -29.9, 8.09, -12.1 | -3.103 | -4.734 | 0.385 |
| fv_mean_minus_avg_our | -10.915 | -9.44, -10.3, -12.1, -10.3, -12.4 | +0.314 | -2.065 | 0.147 |
| p_fv | +0.425 | 0.465, 0.459, 0.449, 0.393, 0.356 | +0.513 | +0.496 | 0.053 |
| p_now | +0.420 | 0.425, 0.445, 0.381, 0.491, 0.357 | +0.497 | +0.490 | 0.164 |

Stranded detail (no ids): campaign window side price t_in_window min_pair_ask won_side residual
- C1630 1640 UP px 0.35 t 21.27 minpair 0.98 won False residual -0.0245 p_fv 0.465 p_now 0.425
- C1630 1700 DOWN px 0.37 t 14.37 minpair 0.97 won False residual -0.0296 p_fv 0.459 p_now 0.445
- C1845 1915 DOWN px 0.4 t 18.4 minpair 1.0 won False residual -0.0320 p_fv 0.449 p_now 0.381
- C2105 2110 UP px 0.34 t 21.2 minpair 1.0 won False residual -0.0238 p_fv 0.393 p_now 0.491
- C2105 2145 UP px 0.28 t 59.0 minpair 0.99 won False residual -0.0196 p_fv 0.356 p_now 0.357

won_side: stranded 0/5, completed 9/31

## 4. FV-lag test: raw nowcast below price while existing FV is not (thr=0)
- stranded: 1/5 ; mean raw_minus_avg_our -13.40 USD; mean p_now-p_fv -0.0048
- completed: 6/31 ; mean raw_minus_avg_our -3.10 USD; mean p_now-p_fv -0.0154

## 5-6. Filters (threshold chosen on TRAIN; acceptance on TEST)
baseline TRAIN {'net_pw': -0.0007375000000000002, 'matched': 21, 'strands': 3, 'fills': 24, 'avoided': 0, 'sacrificed': 0, 'orders_pw': 1.3333333333333333}
baseline TEST  {'net_pw': -0.0007750000000000001, 'matched': 10, 'strands': 2, 'fills': 12, 'avoided': 0, 'sacrificed': 0, 'orders_pw': 1.5833333333333333}
| filter | rule | chosen | TRAIN net/win | TRAIN matched | TEST net/win (base -0.00078) | TEST matched (base 10) | TEST strands (base 2) | avoided | sacrificed | fills/win | orders/win | verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| F1_fv | p_fv edge >= e | -0.1 | -0.00074 | 21 | -0.00078 | 10 | 2 | +0.0000 | +0.0000 | 1.00 | 1.58 | REJECT |
| F2_flow | flow_5s >= -k | inf | -0.00074 | 21 | -0.00078 | 10 | 2 | +0.0000 | +0.0000 | 1.00 | 1.58 | REJECT |
| F3_fresh | quote/tape age <= q | inf | -0.00074 | 21 | -0.00078 | 10 | 2 | +0.0000 | +0.0000 | 1.00 | 1.58 | REJECT |
| F4_nowcast | p_now edge >= e | -0.1 | -0.00087 | 20 | -0.00078 | 10 | 2 | +0.0000 | +0.0000 | 1.00 | 1.58 | REJECT |

### Full grid, ALL 36 windows (descriptive, not a selection)
- F1_fv -0.1: net/win -0.00075 matched 31 strands 5 avoided +0.0000 sacrificed +0.0000
- F1_fv -0.05: net/win -0.00075 matched 31 strands 5 avoided +0.0000 sacrificed +0.0000
- F1_fv 0.0: net/win -0.00093 matched 29 strands 5 avoided +0.0000 sacrificed +0.0064
- F1_fv 0.02: net/win -0.00112 matched 27 strands 5 avoided +0.0000 sacrificed +0.0132
- F1_fv 0.05: net/win -0.00164 matched 12 strands 4 avoided +0.0320 sacrificed +0.0641
- F2_flow inf: net/win -0.00075 matched 31 strands 5 avoided +0.0000 sacrificed +0.0000
- F2_flow 2000: net/win -0.00085 matched 30 strands 5 avoided +0.0000 sacrificed +0.0036
- F2_flow 1000: net/win -0.00114 matched 27 strands 5 avoided +0.0000 sacrificed +0.0141
- F2_flow 500: net/win -0.00158 matched 22 strands 5 avoided +0.0000 sacrificed +0.0297
- F2_flow 0: net/win -0.00214 matched 10 strands 4 avoided +0.0196 sacrificed +0.0697
- F3_fresh inf: net/win -0.00075 matched 31 strands 5 avoided +0.0000 sacrificed +0.0000
- F3_fresh 2: net/win -0.00075 matched 31 strands 5 avoided +0.0000 sacrificed +0.0000
- F3_fresh 1: net/win -0.00082 matched 30 strands 5 avoided +0.0000 sacrificed +0.0024
- F3_fresh 0.5: net/win -0.00059 matched 25 strands 4 avoided +0.0245 sacrificed +0.0188
- F4_nowcast -0.1: net/win -0.00084 matched 30 strands 5 avoided +0.0000 sacrificed +0.0032
- F4_nowcast -0.05: net/win -0.00105 matched 28 strands 5 avoided +0.0000 sacrificed +0.0109
- F4_nowcast 0.0: net/win -0.00043 matched 25 strands 4 avoided +0.0320 sacrificed +0.0205
- F4_nowcast 0.02: net/win -0.00092 matched 20 strands 4 avoided +0.0320 sacrificed +0.0381
- F4_nowcast 0.05: net/win -0.00185 matched 10 strands 4 avoided +0.0320 sacrificed +0.0717
