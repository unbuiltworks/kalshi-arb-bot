# Per-lot vs window-average completion pricing (MODELLED)

Provenance: lane STEP / CLOSE / SETTLE_RECON lines for 2026-12-11, exported read-only with the Railway get-logs tool (lane service). Campaign bounds come from the `campaign_loss` ids in the STEPs: btc5m-dsab24-20261211-1400z (markets 1400-1555z), btc5m-dsob24-20261211-1605z (1605-1800z), btc5m-dsob24-20261211-1830z (1830-2025z). FIT is btc5m-integ24-20261211-2110z (2110-2210z, 13 windows). Order ids are replaced by salted hashes and account blocks are dropped. The input logs are not committed.
Code: dev/l5-btc5m-accum-controller (c26284a0 plus the default-OFF flags `lot_completion` and `open_from_flat` in this commit). Fill models: conservative (own-side ask at least one tick through the bid) and neutral (ask reaches the bid). Fills are whole-order. Settlement uses the own-oracle outcome (UNVERIFIED). Fixed caps in every arm: max_exposure 2.00, side 1.00, unmatched 0.40, window loss 0.50, loss room 0.50, max_live 4, pair cap 0.96.
**Everything here is MODELLED. Nothing is a fill, settled result or realized P&L.**

Arms: `avg` = controller with window-average (blended) completion basis (the code default; `lot_completion=0`). `lot` = per-lot pair cap 0.96 (`lot_completion=1`; under it a window's average pair cost may exceed 0.96). `lot_open` / `avg_open` add `open_from_flat=1`. Every hard cap is enforced in every arm (fit_caps, side, unmatched, window loss, loss room, max exposure). Both flags default OFF; live activation needs separate owner approval.

## Findings
* **Stage A (isolation).** Per-lot vs average is a small, sign-unstable effect. Held-out conservative: lot -2.6748 vs avg -2.7951 (+0.12). Neutral: lot -2.7659 vs avg -2.6087 (-0.16). Per campaign the sign flips too. Per-lot lowers peak deployed $ (1.01 vs 1.27) and peak residual (0.26 vs 0.36), and has a shallower worst floor (-0.21 vs -0.25). It lets slightly more windows end with average pair cost > 0.96 (6 vs 4 / 50 conservative). **Not distinguishable from noise on settled net.**
* **Stage B (full controller, lot + OPEN).** lot_open: conservative -2.8651, neutral -2.7875. Both are worse than the baseline (-1.6710 / -1.4675) and no better than `lot`. The OPEN arm buys more matched $ but residual losses grow faster.
* Capital use stays far below the 2.00 cap in every arm (average deployed about $0.17-0.24). The caps are not what binds. The losses come from residual inventory settling against us.


### FIT - conservative fills (MODELLED), 13 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.3235 | +0.0869 | -0.4104 | 1.07 | 1.48 | 55 | 86 | 0 | 0.4119 | 0.1241 | -0.1469 | -0.0584 | 0.1499 | 0.5004 | 3 / 10 |
| avg | -0.9495 | +0.3028 | -1.2523 | 1.06 | 7.79 | 92 | 162 | 25 | 0.5445 | 0.1361 | -0.2539 | -0.0884 | 0.2571 | 1.2523 | 0 / 10 |
| lot | -0.7365 | +0.4366 | -1.1731 | 1.54 | 7.31 | 92 | 165 | 28 | 0.7035 | 0.1422 | -0.1888 | -0.0842 | 0.1908 | 1.1731 | 0 / 10 |
| avg_open | -0.9095 | +0.4297 | -1.3392 | 1.54 | 7.87 | 97 | 172 | 30 | 0.5056 | 0.1575 | -0.1467 | -0.0963 | 0.1633 | 1.3392 | 0 / 10 |
| lot_open | -0.9038 | +0.4401 | -1.3439 | 1.51 | 7.90 | 96 | 175 | 32 | 0.5023 | 0.1651 | -0.1467 | -0.0963 | 0.1633 | 1.3439 | 0 / 10 |

### FIT - neutral fills (MODELLED), 13 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.2251 | +0.0991 | -0.3242 | 1.23 | 1.32 | 57 | 86 | 0 | 0.4119 | 0.1241 | -0.1469 | -0.0561 | 0.1499 | 0.4142 | 3 / 10 |
| avg | -0.4519 | +0.8366 | -1.2885 | 2.47 | 7.62 | 103 | 170 | 25 | 0.8887 | 0.1642 | -0.1874 | -0.0830 | 0.2146 | 1.2885 | 0 / 10 |
| lot | -0.5742 | +0.7471 | -1.3213 | 2.40 | 7.69 | 105 | 177 | 28 | 0.7438 | 0.1725 | -0.1874 | -0.0843 | 0.2363 | 1.3213 | 0 / 10 |
| avg_open | -0.7327 | +0.7970 | -1.5297 | 2.45 | 8.29 | 110 | 180 | 27 | 0.5982 | 0.1928 | -0.1684 | -0.0979 | 0.2146 | 1.5297 | 0 / 10 |
| lot_open | -0.7401 | +0.7891 | -1.5292 | 2.45 | 8.29 | 111 | 185 | 29 | 0.7887 | 0.2017 | -0.1684 | -0.0979 | 0.2146 | 1.5292 | 0 / 10 |

### HO_1400Z - conservative fills (MODELLED), 23 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.3380 | +0.2153 | -0.5533 | 3.16 | 5.10 | 100 | 167 | 0 | 1.4042 | 0.1688 | -0.2437 | -0.0651 | 0.2212 | 1.2333 | 8 / 17 |
| avg | -0.8967 | +0.8948 | -1.7915 | 3.75 | 9.45 | 160 | 305 | 50 | 0.6686 | 0.1633 | -0.1541 | -0.0778 | 0.1973 | 1.7915 | 2 / 17 |
| lot | -0.9272 | +0.9255 | -1.8527 | 3.45 | 9.68 | 159 | 311 | 56 | 0.6775 | 0.1577 | -0.1541 | -0.0779 | 0.1973 | 1.8527 | 3 / 17 |
| avg_open | -0.9635 | +1.0793 | -2.0428 | 4.72 | 10.06 | 170 | 325 | 59 | 1.1585 | 0.2040 | -0.1896 | -0.0979 | 0.1896 | 2.0428 | 1 / 17 |
| lot_open | -0.8317 | +1.1364 | -1.9681 | 5.21 | 9.50 | 173 | 331 | 61 | 1.1655 | 0.1988 | -0.1896 | -0.0979 | 0.1896 | 1.9681 | 2 / 17 |

### HO_1400Z - neutral fills (MODELLED), 23 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.2380 | +0.2423 | -0.4803 | 3.51 | 4.75 | 103 | 167 | 0 | 1.4042 | 0.1728 | -0.2437 | -0.0647 | 0.2212 | 1.1603 | 8 / 18 |
| avg | -1.0197 | +1.0425 | -2.0622 | 4.39 | 13.55 | 177 | 319 | 50 | 0.7070 | 0.1834 | -0.1882 | -0.0835 | 0.1973 | 2.0622 | 1 / 18 |
| lot | -1.0339 | +1.0613 | -2.0952 | 4.10 | 13.77 | 177 | 326 | 55 | 0.7070 | 0.1797 | -0.1882 | -0.0849 | 0.1973 | 2.0952 | 1 / 18 |
| avg_open | -1.0915 | +1.1823 | -2.2738 | 5.25 | 13.97 | 186 | 341 | 59 | 1.1585 | 0.2224 | -0.1882 | -0.1036 | 0.1882 | 2.2738 | 0 / 18 |
| lot_open | -0.9362 | +1.2494 | -2.1856 | 5.85 | 13.42 | 191 | 347 | 60 | 1.1655 | 0.2197 | -0.1882 | -0.1051 | 0.1882 | 2.1856 | 0 / 18 |

### HO_1605Z - conservative fills (MODELLED), 24 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.2679 | +0.5306 | -0.7985 | 5.53 | 7.70 | 99 | 159 | 0 | 1.7136 | 0.2689 | -0.4278 | -0.1120 | 0.4278 | 2.0285 | 4 / 16 |
| avg | -0.7891 | +0.8397 | -1.6288 | 4.30 | 10.76 | 150 | 287 | 52 | 1.2669 | 0.1925 | -0.2515 | -0.0965 | 0.3552 | 2.1788 | 0 / 15 |
| lot | -0.6659 | +0.7364 | -1.4023 | 3.15 | 11.08 | 154 | 297 | 55 | 1.0103 | 0.1942 | -0.2098 | -0.0967 | 0.2592 | 2.2523 | 0 / 15 |
| avg_open | -0.8774 | +1.0967 | -1.9741 | 5.47 | 11.44 | 180 | 329 | 60 | 1.3780 | 0.2497 | -0.2426 | -0.1082 | 0.3564 | 2.5241 | 0 / 16 |
| lot_open | -0.6611 | +1.0362 | -1.6973 | 4.63 | 11.54 | 182 | 337 | 67 | 1.1402 | 0.2512 | -0.2198 | -0.1082 | 0.2709 | 2.5473 | 0 / 16 |

### HO_1605Z - neutral fills (MODELLED), 24 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.2769 | +0.5663 | -0.8432 | 5.53 | 8.00 | 100 | 159 | 0 | 1.7136 | 0.2689 | -0.4278 | -0.1127 | 0.4278 | 2.0732 | 4 / 16 |
| avg | -1.0008 | +0.9485 | -1.9493 | 4.52 | 16.69 | 171 | 303 | 49 | 1.2669 | 0.2139 | -0.2515 | -0.1162 | 0.3552 | 2.7093 | 0 / 15 |
| lot | -1.1342 | +0.8220 | -1.9562 | 4.13 | 16.25 | 177 | 315 | 54 | 0.7981 | 0.2205 | -0.2098 | -0.1138 | 0.2592 | 2.6662 | 1 / 16 |
| avg_open | -1.0796 | +1.3048 | -2.3844 | 5.81 | 17.31 | 204 | 345 | 55 | 1.3780 | 0.2715 | -0.2438 | -0.1252 | 0.3564 | 3.1444 | 0 / 16 |
| lot_open | -1.1495 | +1.1206 | -2.2701 | 5.46 | 16.30 | 205 | 352 | 63 | 0.8483 | 0.2694 | -0.2438 | -0.1234 | 0.2709 | 2.9801 | 1 / 17 |

### HO_1830Z - conservative fills (MODELLED), 24 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -1.0651 | +0.1116 | -1.1767 | 2.81 | 4.94 | 127 | 200 | 0 | 1.2130 | 0.1426 | -0.2227 | -0.0780 | 0.2072 | 1.5167 | 6 / 18 |
| avg | -1.1093 | +0.7939 | -1.9032 | 3.35 | 10.12 | 194 | 351 | 57 | 0.8032 | 0.1612 | -0.1513 | -0.0784 | 0.1513 | 1.9032 | 2 / 18 |
| lot | -1.0817 | +0.7246 | -1.8063 | 4.01 | 9.76 | 197 | 361 | 64 | 0.9472 | 0.1705 | -0.1513 | -0.0814 | 0.1513 | 1.8263 | 3 / 18 |
| avg_open | -1.3546 | +0.8403 | -2.1949 | 3.78 | 10.66 | 201 | 368 | 64 | 0.9919 | 0.1968 | -0.2502 | -0.0982 | 0.2646 | 2.1949 | 2 / 18 |
| lot_open | -1.3723 | +0.8359 | -2.2082 | 3.83 | 10.96 | 203 | 377 | 73 | 0.8677 | 0.1949 | -0.2502 | -0.0999 | 0.2646 | 2.2082 | 2 / 18 |

### HO_1830Z - neutral fills (MODELLED), 24 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.9526 | +0.1617 | -1.1143 | 3.05 | 4.70 | 131 | 200 | 0 | 1.2130 | 0.1426 | -0.2227 | -0.0711 | 0.2072 | 1.4543 | 6 / 20 |
| avg | -0.5882 | +1.3099 | -1.8981 | 5.61 | 10.37 | 215 | 365 | 54 | 0.7727 | 0.1980 | -0.1846 | -0.0849 | 0.1893 | 1.8981 | 0 / 20 |
| lot | -0.5978 | +1.2752 | -1.8730 | 6.01 | 10.22 | 221 | 377 | 62 | 0.7860 | 0.2045 | -0.1846 | -0.0872 | 0.1893 | 1.8930 | 1 / 20 |
| avg_open | -0.6810 | +1.3844 | -2.0654 | 5.92 | 10.45 | 220 | 375 | 58 | 0.7893 | 0.2237 | -0.2009 | -0.0925 | 0.2009 | 2.0654 | 0 / 20 |
| lot_open | -0.7018 | +1.3725 | -2.0743 | 5.87 | 10.72 | 224 | 385 | 68 | 0.7884 | 0.2194 | -0.2009 | -0.0947 | 0.2009 | 2.0743 | 0 / 20 |

### HELDOUT_ALL - conservative fills (MODELLED), 71 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -1.6710 | +0.8575 | -2.5285 | 11.50 | 17.74 | 326 | 526 | 0 | 1.7136 | 0.1938 | -0.4278 | -0.0853 | 0.4278 | 4.7785 | 18 / 51 |
| avg | -2.7951 | +2.5284 | -5.3235 | 11.40 | 30.33 | 504 | 943 | 159 | 1.2669 | 0.1725 | -0.2515 | -0.0843 | 0.3552 | 5.8735 | 4 / 50 |
| lot | -2.6748 | +2.3864 | -5.0612 | 10.61 | 30.52 | 510 | 969 | 175 | 1.0103 | 0.1744 | -0.2098 | -0.0854 | 0.2592 | 5.9312 | 6 / 50 |
| avg_open | -3.1955 | +3.0163 | -6.2118 | 13.97 | 32.16 | 551 | 1022 | 183 | 1.3780 | 0.2170 | -0.2502 | -0.1015 | 0.3564 | 6.7618 | 3 / 51 |
| lot_open | -2.8651 | +3.0085 | -5.8736 | 13.67 | 32.00 | 558 | 1045 | 201 | 1.1655 | 0.2152 | -0.2502 | -0.1021 | 0.2709 | 6.7236 | 4 / 51 |

### HELDOUT_ALL - neutral fills (MODELLED), 71 settled windows

| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels | peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ | peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -1.4675 | +0.9703 | -2.4378 | 12.09 | 17.45 | 334 | 526 | 0 | 1.7136 | 0.1951 | -0.4278 | -0.0831 | 0.4278 | 4.6878 | 18 / 54 |
| avg | -2.6087 | +3.3009 | -5.9096 | 14.52 | 40.61 | 563 | 987 | 153 | 1.2669 | 0.1986 | -0.2515 | -0.0950 | 0.3552 | 6.6696 | 1 / 53 |
| lot | -2.7659 | +3.1584 | -5.9243 | 14.24 | 40.24 | 575 | 1018 | 171 | 0.7981 | 0.2019 | -0.2098 | -0.0954 | 0.2592 | 6.6543 | 3 / 54 |
| avg_open | -2.8521 | +3.8715 | -6.7236 | 16.98 | 41.73 | 610 | 1061 | 172 | 1.3780 | 0.2395 | -0.2438 | -0.1071 | 0.3564 | 7.4836 | 0 / 54 |
| lot_open | -2.7875 | +3.7424 | -6.5299 | 17.18 | 40.44 | 620 | 1084 | 191 | 1.1655 | 0.2364 | -0.2438 | -0.1078 | 0.2709 | 7.2399 | 1 / 55 |
