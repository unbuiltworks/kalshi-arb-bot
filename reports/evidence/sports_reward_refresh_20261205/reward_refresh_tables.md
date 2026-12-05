# Test R: reward-adjusted net $/h per family, one side, q=1 k=0 BACK (MODELLED reward x kappa; mo60 loss; markouts are not P&L)

tape end 21:48:28Z; half split 19:44:22Z; placement rows 483827; settled markets in union 349

| family | kappa | reward $/h (cal.) | full: net $/h [90% CI] (mkts) | H1 net | H2 net | settled-value net $/h [90% CI] (settled clusters) | verdict |
|---|---|---|---|---|---|---|---|
| TT moneyline | 0.281 | 0.0001 | -1.774 [-2.112, -1.463] (44) | -1.551 [-2.012, -1.134] (28) | -2.020 [-2.531, -1.538] (19) | -1.850 [-2.502, -1.093] (44) | FAIL |
| TT props: set winners | 0.371 | 0.0002 | -0.160 [-0.275, -0.055] (122) | -0.066 [-0.200, +0.068] (71) | -0.291 [-0.473, -0.107] (55) | -0.309 [-0.631, +0.010] (122) | FAIL |
| TT props: totals | 0.371 | 0.0392 | -0.586 [-0.737, -0.443] (94) | -0.572 [-0.803, -0.363] (58) | -0.602 [-0.779, -0.424] (42) | -0.401 [-0.985, +0.231] (94) | FAIL |
| tennis ATP/WTA | 0.004 | 0.0003 | -0.210 [-0.324, -0.133] (5) | -0.306 [-0.530, -0.183] (4) | -0.134 [-0.264, -0.057] (3) | -0.411 [-2.783, +1.852] (30) | BLOCKED |
| tennis ITF | 0.371 | 0.0097 | -0.654 [-0.777, -0.458] (10) | -0.515 [-0.719, -0.340] (6) | -0.831 [-1.125, -0.564] (7) | -2.038 [-2.499, -0.992] (6) | FAIL |
| tennis UTR | 0.135 | 0.0093 | -0.397 [-0.585, -0.266] (18) | -0.347 [-0.606, -0.184] (10) | -0.435 [-0.650, -0.287] (14) | -0.723 [-1.365, -0.325] (13) | FAIL |
| tennis doubles | 0.692 | 0.1713 | -0.336 [-0.672, -0.034] (2) | +0.044 [-0.064, +0.222] (1) | -0.550 [-1.025, -0.189] (1) | +0.739 [-0.320, +1.939] (9) | BLOCKED |

## Best cell per family (POST-HOC selection) and break-even kappa (reward_at_size.py tables)

| family | best q, k, queue | net $/h [90% CI] | optimistic net | break-even kappa | central kappa |
|---|---|---|---|---|---|
| TT moneyline | 1, 2, BACK | -1.333 [-1.602, -1.061] | -0.959 | 2213.74 | 0.281 |
| TT props: set winners | 1, 2, BACK | -0.081 [-0.198, +0.045] | +0.086 | 152.39 | 0.371 |
| TT props: totals | 1, 2, BACK | -0.425 [-0.577, -0.282] | +0.408 | 5.90 | 0.371 |
| tennis ATP/WTA | 1, 2, FRONT | -0.050 [-0.095, -0.008] | -0.005 | 1.02 | 0.004 |
| tennis ITF | 1, 2, FRONT | -0.352 [-0.461, -0.213] | -0.128 | 22.20 | 0.371 |
| tennis UTR | 1, 2, FRONT | -0.250 [-0.411, -0.122] | -0.016 | 5.27 | 0.135 |
| tennis doubles | 1, 2, FRONT | -0.270 [-0.534, -0.062] | -0.066 | 2.05 | 0.692 |

## Two-sided q=1 (reward_at_size.py J['two_sided'])

| family | matched share (market life) | pair value c/pair | residual sh/h | settle SD $/h one -> two | two-sided net $/h |
|---|---|---|---|---|---|
| TT moneyline | 0.78 | +2.11 | 7.85 | 17.94 -> 3.92 | -3.548 [-4.219, -2.920] |
| TT props: set winners | 0.34 | +1.20 | 4.87 | 3.68 -> 2.43 | -0.321 [-0.549, -0.092] |
| TT props: totals | 0.51 | +1.31 | 6.70 | 6.88 -> 3.35 | -1.171 [-1.451, -0.900] |
| tennis ATP/WTA | 0.90 | +1.12 | 1.70 | 8.95 -> 0.85 | -0.421 [-0.634, -0.272] |
| tennis ITF | 0.83 | +1.29 | 4.61 | 13.33 -> 2.31 | -1.308 [-1.574, -0.929] |
| tennis UTR | 0.86 | +1.59 | 2.11 | 7.44 -> 1.05 | -0.795 [-1.146, -0.513] |
| tennis doubles | 0.88 | +1.94 | 2.23 | 8.71 -> 1.04 | -0.672 [-1.304, -0.074] |

## Per filled share, q=1 k=0 BACK (c/share; markouts are not P&L)

| family | fills | mo60 loss c/share | settled value c/share (settled fills) | reward per fill c (cal.) |
|---|---|---|---|---|
| TT moneyline | 537 | +7.28 | -7.60 (537) | 0.0005 |
| TT props: set winners | 439 | +3.67 | -7.07 (439) | 0.0035 |
| TT props: totals | 565 | +6.68 | -4.71 (565) | 0.4197 |
| tennis ATP/WTA | 717 | +2.09 | -0.93 (531) | 0.0030 |
| tennis ITF | 672 | +3.64 | -12.32 (424) | 0.0529 |
| tennis UTR | 1132 | +3.91 | -7.10 (830) | 0.0895 |
| tennis doubles | 140 | +3.94 | +3.16 (125) | 1.3283 |

# Test TT: does the table-tennis pocket survive? (1-share touch orders; settled = public settlementPx - price; HYPOTHETICAL)

| sub-family | band | queue | placements | fills | settled c/fill full [90% CI] | H1 settled | H2 settled | mo60 c/fill full | verdict |
|---|---|---|---|---|---|---|---|---|---|
| table tennis | all | BACK | 1404 | 733 | -5.70 [-8.43, -3.08] n=733 mk=44 | -3.13 [-7.66, +0.86] n=359 mk=26 | -8.16 [-11.27, -4.85] n=374 mk=20 | -5.46 [-6.47, -4.44] n=678 mk=44 | FAILS |
| table tennis | all | FRONT | 1404 | 811 | -3.09 [-5.57, -0.93] n=811 mk=44 | -1.10 [-5.18, +2.27] n=401 mk=26 | -5.04 [-7.37, -2.74] n=410 mk=20 | -4.18 [-5.13, -3.34] n=750 mk=44 | FAILS |
| table tennis | fav 0.80-0.98 | BACK | 87 | 40 | +9.18 [+4.02, +13.23] n=40 mk=17 | +10.63 [+8.06, +13.20] n=16 mk=7 | +8.21 [+0.12, +14.86] n=24 mk=10 | -7.16 [-12.43, -2.49] n=32 mk=15 | BLOCKED |
| table tennis | fav 0.80-0.98 | FRONT | 87 | 53 | +9.64 [+6.14, +12.81] n=53 mk=20 | +11.12 [+9.64, +13.06] n=24 mk=9 | +8.41 [+1.93, +13.67] n=29 mk=11 | -4.08 [-8.22, -0.76] n=40 mk=17 | BLOCKED |
| TT props | all | BACK | 4816 | 1968 | -10.40 [-13.30, -7.40] n=1968 mk=210 | -9.45 [-13.31, -5.31] n=995 mk=113 | -11.36 [-15.35, -7.16] n=973 mk=107 | -6.51 [-7.48, -5.50] n=1738 mk=196 | FAILS |
| TT props | all | FRONT | 4816 | 2051 | -9.01 [-11.92, -6.24] n=2051 mk=210 | -8.66 [-12.98, -4.72] n=1034 mk=113 | -9.36 [-13.07, -5.33] n=1017 mk=107 | -6.09 [-6.98, -5.19] n=1815 mk=196 | FAILS |
| TT props | fav 0.80-0.98 | BACK | 42 | 11 | +2.36 [-15.36, +11.78] n=11 mk=7 | +11.71 [+8.43, +15.25] n=7 mk=4 | -14.00 [-52.00, +8.80] n=4 mk=3 | +5.88 [+3.17, +10.00] n=8 mk=4 | BLOCKED |
| TT props | fav 0.80-0.98 | FRONT | 42 | 11 | +2.36 [-17.00, +11.87] n=11 mk=7 | +11.71 [+9.50, +15.00] n=7 mk=4 | -14.00 [-52.00, +8.80] n=4 mk=3 | +5.88 [+3.17, +11.50] n=8 mk=4 | BLOCKED |
| tennis | all | BACK | 7212 | 3231 | -4.22 [-7.07, -1.84] n=2250 mk=21 | -3.52 [-7.85, +0.15] n=1475 mk=19 | -5.55 [-8.90, -2.28] n=775 mk=13 | -2.78 [-3.35, -2.25] n=3191 mk=33 | (reference) |
| tennis | all | FRONT | 7212 | 3885 | -4.06 [-6.51, -1.87] n=2645 mk=21 | -3.83 [-7.65, -0.24] n=1721 mk=19 | -4.49 [-7.28, -1.51] n=924 mk=13 | -1.65 [-2.13, -1.19] n=3838 mk=33 | (reference) |
| tennis | fav 0.80-0.98 | BACK | 599 | 372 | -32.61 [-52.58, -6.57] n=260 mk=17 | -34.67 [-57.68, -8.04] n=176 mk=13 | -28.30 [-59.68, +13.41] n=84 mk=10 | -1.78 [-2.61, -1.18] n=363 mk=22 | (reference) |
| tennis | fav 0.80-0.98 | FRONT | 599 | 434 | -30.38 [-50.21, -4.29] n=311 mk=18 | -34.35 [-56.66, -8.50] n=203 mk=13 | -22.92 [-53.64, +12.42] n=108 mk=11 | -1.02 [-1.63, -0.56] n=416 mk=22 | (reference) |
