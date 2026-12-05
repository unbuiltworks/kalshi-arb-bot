# Queue-position fill model on the recorder tape (hypothetical 1-share maker orders; MARKOUTS ARE NOT P&L)

placements 14146 x 2 queue classes; markets 310; 18:00–21:42Z; time split at 19:51Z; settled markets 349

## Deliverable: (family, queue class) -> P(fill within 300 s), fill-time edge per share (+60 s markout), settled value per share

| family | queue class | placements | P(fill) | median wait s | share EMPTIED | edge60 c/share [90% CI] | settled c/share [90% CI] |
|---|---|---|---|---|---|---|---|
| BTC15m | FRONT | 714 | 0.801 | 1 | 0.68 | -0.38 [-0.94, +0.18] (n 536, mk 15) | n/a |
| BTC15m | BACK | 714 | 0.675 | 2 | 0.93 | -0.71 [-1.29, -0.10] (n 461, mk 15) | n/a |
| TT props | FRONT | 4816 | 0.426 | 47 | 0.91 | -6.09 [-7.02, -5.22] (n 1815, mk 196) | -9.01 [-11.88, -6.29] (n 2051, mk 210) |
| TT props | BACK | 4816 | 0.409 | 49 | 0.97 | -6.51 [-7.50, -5.52] (n 1738, mk 196) | -10.40 [-13.30, -7.39] (n 1968, mk 210) |
| table tennis | FRONT | 1404 | 0.578 | 14 | 0.79 | -4.18 [-5.10, -3.31] (n 750, mk 44) | -3.09 [-5.56, -0.88] (n 811, mk 44) |
| table tennis | BACK | 1404 | 0.522 | 20 | 0.98 | -5.46 [-6.53, -4.41] (n 678, mk 44) | -5.70 [-8.51, -3.20] (n 733, mk 44) |
| tennis | FRONT | 7212 | 0.539 | 33 | 0.68 | -1.65 [-2.12, -1.21] (n 3838, mk 33) | -4.06 [-6.61, -2.02] (n 2645, mk 21) |
| tennis | BACK | 7212 | 0.448 | 47 | 0.97 | -2.78 [-3.39, -2.22] (n 3191, mk 33) | -4.22 [-7.11, -1.84] (n 2250, mk 21) |

## Split by fill-time class (EMPTIED = our level was consumed)

| family | queue class | fill class | fills | edge60 c/share [90% CI] | settled c/share [90% CI] |
|---|---|---|---|---|---|
| BTC15m | FRONT | EMPTIED | 389 | -2.09 [-2.78, -1.37] (n 376, mk 15) | n/a |
| BTC15m | FRONT | SURVIVED | 183 | +3.62 [+1.84, +5.70] (n 160, mk 15) | n/a |
| BTC15m | BACK | EMPTIED | 449 | -1.13 [-1.73, -0.47] (n 432, mk 15) | n/a |
| BTC15m | BACK | SURVIVED | 33 | +5.50 [+1.70, +9.64] (n 29, mk 12) | n/a |
| TT props | FRONT | EMPTIED | 1867 | -6.78 [-7.76, -5.84] (n 1641, mk 194) | -11.35 [-14.50, -8.32] (n 1867, mk 209) |
| TT props | FRONT | SURVIVED | 184 | +0.40 [-0.70, +1.56] (n 174, mk 60) | +14.79 [+1.90, +26.37] (n 184, mk 66) |
| TT props | BACK | EMPTIED | 1913 | -6.73 [-7.79, -5.72] (n 1684, mk 194) | -10.69 [-13.72, -7.69] (n 1913, mk 209) |
| TT props | BACK | SURVIVED | 55 | +0.20 [-1.45, +1.61] (n 54, mk 22) | -0.20 [-21.62, +20.51] (n 55, mk 23) |
| table tennis | FRONT | EMPTIED | 637 | -5.66 [-6.79, -4.62] (n 588, mk 44) | -6.02 [-9.43, -2.90] (n 637, mk 44) |
| table tennis | FRONT | SURVIVED | 174 | +1.19 [-0.30, +2.60] (n 162, mk 35) | +7.63 [+3.01, +12.20] (n 174, mk 35) |
| table tennis | BACK | EMPTIED | 717 | -5.80 [-6.81, -4.82] (n 664, mk 44) | -6.04 [-9.16, -3.18] (n 717, mk 44) |
| table tennis | BACK | SURVIVED | 16 | +10.61 [+4.79, +14.53] (n 14, mk 7) | +9.50 [-13.08, +30.56] (n 16, mk 9) |
| tennis | FRONT | EMPTIED | 2649 | -2.94 [-3.52, -2.35] (n 2625, mk 33) | -3.80 [-7.39, -0.75] (n 1816, mk 21) |
| tennis | FRONT | SURVIVED | 1236 | +1.14 [+0.87, +1.51] (n 1213, mk 30) | -4.63 [-8.49, -0.59] (n 829, mk 19) |
| tennis | BACK | EMPTIED | 3120 | -2.94 [-3.56, -2.39] (n 3082, mk 33) | -4.34 [-7.56, -1.77] (n 2172, mk 21) |
| tennis | BACK | SURVIVED | 111 | +1.81 [+1.22, +2.46] (n 109, mk 25) | -0.78 [-11.59, +10.28] (n 78, mk 16) |

## Does a placement-time observable predict the good (SURVIVED / positive-edge) fills? Time split

Observable: displayed queue ahead relative to taker volume at that price in the previous 60 s (z = Q / (vol60 + 1)); smaller z = the queue is being worked. BACK orders, sports only.

| half | fills | AUC(-z -> SURVIVED) | edge60 z<=median(H1) | edge60 z>median(H1) |
|---|---|---|---|---|
| H1 (fit) | 2933 | 0.565 | -4.84 [-5.93, -3.92] (n 1467, mk 155) | -3.99 [-4.91, -3.33] (n 1466, mk 132) |
| H2 (test) | 2674 | 0.564 | -4.12 [-4.98, -3.35] (n 1254, mk 114) | -4.06 [-5.09, -3.30] (n 1420, mk 102) |

## Rewards at our size (1 share at the touch) vs measured adverse selection (MODELED; rewards are not P&L until credited)

reward share at q=1 = 1/(displayed touch size + 1) on our side (S model at k=0). S $/share-h = 0.5*pool/period*3600*share: an UNCALIBRATED upper bound. E_cal $/share-h = (rate fitted to actual 14-18 Nov payments) x (late-Nov calibration ratio): the only calibrated figure. AS $/share-h = -(sum of +60 s markouts on fills)/(resting share-hours), 90% CI over markets. Live-phase programmes assumed for every tape row (phase not verified per row). Venue paid $0 to us since 26 Nov.

| programme | markets | placements | median touch size | mean share | S $/share-h (upper bound) | E_cal $/share-h | AS FRONT $/share-h | AS BACK $/share-h | E_cal > AS? |
|---|---|---|---|---|---|---|---|---|---|
| atp_wta_moneyline_live | 5 | 1894 | 725 | 0.1052 | 4.8369 | 0.00033 | 0.072 [-0.008, 0.811] | 0.177 [0.031, 0.985] | NO |
| doubles_moneyline_live | 2 | 378 | 27 | 0.2474 | 3.4629 | 0.01547 | 0.586 [0.113, 0.899] | 0.578 [0.096, 0.919] | NO |
| itf_ml_live | 10 | 1600 | 993 | 0.1081 | 1.8732 | 0.00263 | 0.691 [0.534, 0.916] | 0.762 [0.629, 0.941] | NO |
| none: BTC15m | 15 | 714 | 444 | 0.0260 | n/a | n/a | 2.808 [-1.229, 7.512] | 1.116 [0.188, 2.448] | n/a (no calibrated rate) |
| none: no live programme | 11 | 240 | 1 | 0.2998 | n/a | n/a | 0.049 [-0.038, 0.134] | 0.074 [0.003, 0.150] | n/a (no calibrated rate) |
| setka_totals_live | 83 | 2024 | 1 | 0.4832 | 0.7731 | n/a | 1.371 [1.172, 1.607] | 1.358 [1.162, 1.605] | NO (even the uncalibrated upper bound) |
| table_tennis_moneyline_live | 44 | 1404 | 2599 | 0.1581 | 0.5374 | 0.49321 | 2.571 [2.108, 3.056] | 2.570 [2.131, 3.048] | NO |
| table_tennis_set_winners_live | 122 | 2552 | 1 | 0.4576 | 0.3661 | n/a | 0.634 [0.471, 0.817] | 0.619 [0.459, 0.798] | NO (even the uncalibrated upper bound) |
| utr_moneyline_live | 18 | 3340 | 184 | 0.1951 | 1.9510 | 0.00267 | 0.476 [0.342, 0.635] | 0.559 [0.396, 0.770] | NO |

