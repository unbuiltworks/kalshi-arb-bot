# Queue-position fill model on the recorder tape (hypothetical 1-share maker orders; MARKOUTS ARE NOT P&L)

placements 6162 x 2 queue classes; markets 160; 18:00–19:33Z; time split at 18:47Z; settled markets 156

## Deliverable: (family, queue class) -> P(fill within 300 s), fill-time edge per share (+60 s markout), settled value per share

| family | queue class | placements | P(fill) | median wait s | share EMPTIED | edge60 c/share [90% CI] | settled c/share [90% CI] |
|---|---|---|---|---|---|---|---|
| BTC15m | FRONT | 298 | 0.832 | 2 | 0.57 | +0.12 [-0.62, +0.99] (n 229, mk 7) | n/a |
| BTC15m | BACK | 298 | 0.668 | 2 | 0.88 | -0.33 [-1.39, +0.89] (n 188, mk 7) | n/a |
| TT props | FRONT | 2300 | 0.430 | 47 | 0.90 | -6.00 [-7.30, -4.83] (n 895, mk 97) | -8.40 [-12.74, -4.13] (n 990, mk 104) |
| TT props | BACK | 2300 | 0.413 | 49 | 0.97 | -6.40 [-7.76, -5.13] (n 857, mk 97) | -9.22 [-13.50, -5.04] (n 951, mk 104) |
| table tennis | FRONT | 658 | 0.567 | 14 | 0.78 | -3.79 [-5.32, -2.38] (n 338, mk 24) | -1.30 [-5.49, +2.19] (n 364, mk 23) |
| table tennis | BACK | 658 | 0.506 | 19 | 0.97 | -4.99 [-6.70, -3.39] (n 301, mk 24) | -3.71 [-8.34, +0.37] (n 325, mk 23) |
| tennis | FRONT | 2906 | 0.533 | 32 | 0.68 | -1.54 [-2.26, -0.98] (n 1539, mk 19) | -2.66 [-4.90, -1.49] (n 522, mk 7) |
| tennis | BACK | 2906 | 0.440 | 46 | 0.96 | -2.53 [-3.29, -1.92] (n 1270, mk 19) | -2.24 [-5.15, -1.12] (n 442, mk 7) |

## Split by fill-time class (EMPTIED = our level was consumed)

| family | queue class | fill class | fills | edge60 c/share [90% CI] | settled c/share [90% CI] |
|---|---|---|---|---|---|
| BTC15m | FRONT | EMPTIED | 142 | -2.58 [-3.44, -2.01] (n 135, mk 7) | n/a |
| BTC15m | FRONT | SURVIVED | 106 | +4.00 [+2.01, +6.77] (n 94, mk 7) | n/a |
| BTC15m | BACK | EMPTIED | 175 | -1.20 [-2.43, +0.17] (n 166, mk 7) | n/a |
| BTC15m | BACK | SURVIVED | 24 | +6.20 [+3.42, +9.53] (n 22, mk 7) | n/a |
| TT props | FRONT | EMPTIED | 889 | -6.75 [-8.22, -5.37] (n 798, mk 96) | -10.26 [-14.76, -5.83] (n 889, mk 103) |
| TT props | FRONT | SURVIVED | 101 | +0.24 [-1.27, +1.72] (n 97, mk 31) | +8.01 [-11.53, +26.15] (n 101, mk 33) |
| TT props | BACK | EMPTIED | 918 | -6.65 [-8.12, -5.32] (n 824, mk 96) | -9.74 [-14.18, -5.64] (n 918, mk 103) |
| TT props | BACK | SURVIVED | 33 | -0.27 [-1.85, +0.72] (n 33, mk 12) | +5.36 [-28.19, +32.60] (n 33, mk 12) |
| table tennis | FRONT | EMPTIED | 291 | -5.30 [-7.28, -3.41] (n 262, mk 24) | -2.39 [-7.74, +2.20] (n 283, mk 23) |
| table tennis | FRONT | SURVIVED | 82 | +1.43 [-0.81, +3.44] (n 76, mk 19) | +2.51 [-2.22, +6.62] (n 81, mk 18) |
| table tennis | BACK | EMPTIED | 324 | -5.22 [-6.93, -3.59] (n 294, mk 24) | -3.21 [-8.16, +1.06] (n 316, mk 23) |
| table tennis | BACK | SURVIVED | 9 | +4.79 [+0.93, +8.50] (n 7, mk 4) | -21.44 [-39.60, -5.55] (n 9, mk 6) |
| tennis | FRONT | EMPTIED | 1061 | -2.66 [-3.38, -1.99] (n 1055, mk 19) | -2.19 [-5.36, -0.58] (n 343, mk 7) |
| tennis | FRONT | SURVIVED | 489 | +0.91 [+0.54, +1.35] (n 484, mk 18) | -3.57 [-4.48, -0.42] (n 179, mk 6) |
| tennis | BACK | EMPTIED | 1227 | -2.72 [-3.46, -2.09] (n 1218, mk 19) | -1.85 [-5.82, -0.24] (n 429, mk 7) |
| tennis | BACK | SURVIVED | 52 | +1.74 [+0.61, +2.78] (n 52, mk 12) | -14.85 [-25.38, +29.40] (n 13, mk 3) |

## Does a placement-time observable predict the good (SURVIVED / positive-edge) fills? Time split

Observable: displayed queue ahead relative to taker volume at that price in the previous 60 s (z = Q / (vol60 + 1)); smaller z = the queue is being worked. BACK orders, sports only.

| half | fills | AUC(-z -> SURVIVED) | edge60 z<=median(H1) | edge60 z>median(H1) |
|---|---|---|---|---|
| H1 (fit) | 1331 | 0.583 | -4.78 [-6.23, -3.52] (n 666, mk 84) | -4.22 [-5.41, -3.29] (n 665, mk 70) |
| H2 (test) | 1097 | 0.527 | -4.55 [-6.08, -3.30] (n 495, mk 61) | -3.26 [-4.27, -2.49] (n 602, mk 58) |

## Rewards at our size (1 share at the touch) vs measured adverse selection (MODELED; rewards are not P&L until credited)

reward share at q=1 = 1/(displayed touch size + 1) on our side (S model at k=0). S $/share-h = 0.5*pool/period*3600*share: an UNCALIBRATED upper bound. E_cal $/share-h = (rate fitted to actual 14-18 Nov payments) x (late-Nov calibration ratio): the only calibrated figure. AS $/share-h = -(sum of +60 s markouts on fills)/(resting share-hours), 90% CI over markets. Live-phase programmes assumed for every tape row (phase not verified per row). Venue paid $0 to us since 26 Nov.

| programme | markets | placements | median touch size | mean share | S $/share-h (upper bound) | E_cal $/share-h | AS FRONT $/share-h | AS BACK $/share-h | E_cal > AS? |
|---|---|---|---|---|---|---|---|---|---|
| atp_wta_moneyline_live | 4 | 1010 | 1586 | 0.1092 | 5.0251 | 0.00033 | 0.152 [0.008, 0.923] | 0.281 [0.078, 1.023] | NO |
| doubles_moneyline_live | 1 | 68 | 23 | 0.1272 | 1.7815 | 0.01547 | 0.113 [0.113, 0.113] | 0.096 [0.096, 0.096] | NO |
| itf_ml_live | 6 | 664 | 683 | 0.1263 | 2.1887 | 0.00263 | 0.513 [0.349, 1.171] | 0.507 [0.391, 0.857] | NO |
| none: BTC15m | 7 | 298 | 674 | 0.0260 | n/a | n/a | -0.798 [-5.290, 4.917] | 0.338 [-1.702, 1.419] | n/a (no calibrated rate) |
| none: no live programme | 5 | 102 | 1 | 0.3792 | n/a | n/a | 0.029 [0.000, 0.111] | 0.029 [0.000, 0.111] | n/a (no calibrated rate) |
| setka_totals_live | 45 | 1012 | 1 | 0.4905 | 0.7849 | n/a | 1.334 [1.039, 1.685] | 1.300 [0.995, 1.668] | NO (even the uncalibrated upper bound) |
| table_tennis_moneyline_live | 24 | 658 | 2427 | 0.1639 | 0.5571 | 0.49321 | 2.147 [1.443, 2.877] | 2.182 [1.535, 2.811] | NO |
| table_tennis_set_winners_live | 58 | 1186 | 1 | 0.4876 | 0.3901 | n/a | 0.633 [0.434, 0.886] | 0.628 [0.429, 0.893] | NO (even the uncalibrated upper bound) |
| utr_moneyline_live | 10 | 1164 | 198 | 0.1461 | 1.4610 | 0.00267 | 0.429 [0.236, 0.703] | 0.488 [0.272, 0.812] | NO |

