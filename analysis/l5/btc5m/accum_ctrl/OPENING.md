# Opening acquisition and repeated accumulation (MODELLED)

Provenance: lane STEP / CLOSE / SETTLE_RECON lines for 2026-12-11, exported read-only with the Railway get-logs tool (lane service). Campaign bounds come from the `campaign_loss` ids in the STEPs: btc5m-dsab24-20261211-1400z (markets 1400-1555z), btc5m-dsob24-20261211-1605z (1605-1800z), btc5m-dsob24-20261211-1830z (1830-2025z). FIT is btc5m-integ24-20261211-2110z (2110-2210z, 13 windows). Order ids are replaced by salted hashes and account blocks are dropped. The input logs are not committed.
Code: dev/l5-btc5m-accum-controller (c26284a0 plus the default-OFF flags `lot_completion` and `open_from_flat` in this commit). Fill models: conservative (own-side ask at least one tick through the bid) and neutral (ask reaches the bid). Fills are whole-order. Settlement uses the own-oracle outcome (UNVERIFIED). Fixed caps in every arm: max_exposure 2.00, side 1.00, unmatched 0.40, window loss 0.50, loss room 0.50, max_live 4, pair cap 0.96.
**Everything here is MODELLED. Nothing is a fill, settled result or realized P&L.**

## Opening bottleneck
* Logged (live) opening logic across 71 held-out windows: every window placed a first order. Median first order is at t = 20.3 s (p90 29.7 s, max 145.7 s). Only 72 pre-first-order steps were logged, 71 of them the first step of the window (`HOLD_OR_SKIP / WINWIN_NO_ADMITTED_ACTION`). **The existing opening logic delays the first leg by about one step. It is not a material bottleneck.**
* The controller layer without `open_from_flat` cannot open, so it has 86 flat-and-idle steps (same as baseline). `open_from_flat=1` removes them (0), moves the first order to t = 9.6 s and the first fill to about 29.7 s (from 33.1 s, conservative). It does **not** improve settled net (Stage B in LOT_VS_AVG.md). The flag stays OFF.

## Repeated accumulation
A cycle is a completion that raises matched contracts. "GROWS" means the floor after the last cycle is above the floor after the first (windows with 2 or more cycles). "PAIRS ONLY" means it is not.
The controller produces more cycles (144 vs 96 conservative), and in most multi-cycle windows the floor rises across cycles. The final floors are still mostly negative, though, and settled net falls. The extra cycles mostly complete more pairs at small margins while residual inventory grows.


### FIT - conservative fills (MODELLED), 13 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 13 | 0 | 0 | 18.9 | 33.2 | 39 | 15 |
| avg | 13 | 0 | 0 | 18.9 | 33.2 | 39 | 15 |
| lot | 13 | 0 | 0 | 18.9 | 33.2 | 39 | 15 |
| avg_open | 13 | 0 | 0 | 8.6 | 24.5 | 32 | 0 |
| lot_open | 13 | 0 | 0 | 8.6 | 24.5 | 32 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 10 | 18 | 3 | 3 | 1 |
| avg | 10 | 25 | 5 | 6 | 1 |
| lot | 10 | 25 | 5 | 7 | 1 |
| avg_open | 10 | 26 | 4 | 7 | 2 |
| lot_open | 10 | 25 | 4 | 7 | 2 |

### FIT - neutral fills (MODELLED), 13 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 13 | 0 | 0 | 18.9 | 31.3 | 38 | 15 |
| avg | 13 | 0 | 0 | 18.9 | 31.3 | 38 | 15 |
| lot | 13 | 0 | 0 | 18.9 | 31.3 | 38 | 15 |
| avg_open | 13 | 0 | 0 | 8.6 | 24.5 | 30 | 0 |
| lot_open | 13 | 0 | 0 | 8.6 | 24.5 | 30 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 10 | 19 | 4 | 3 | 2 |
| avg | 10 | 29 | 4 | 9 | 0 |
| lot | 10 | 31 | 4 | 9 | 0 |
| avg_open | 10 | 33 | 6 | 9 | 0 |
| lot_open | 10 | 34 | 6 | 9 | 0 |

### HO_1400Z - conservative fills (MODELLED), 23 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 23 | 0 | 0 | 19.2 | 35.5 | 76 | 27 |
| avg | 23 | 0 | 0 | 19.2 | 39.4 | 78 | 27 |
| lot | 23 | 0 | 0 | 19.2 | 39.4 | 78 | 27 |
| avg_open | 23 | 0 | 0 | 9.6 | 31.6 | 64 | 0 |
| lot_open | 23 | 0 | 0 | 9.6 | 31.6 | 64 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 17 | 28 | 5 | 4 | 1 |
| avg | 17 | 43 | 9 | 8 | 1 |
| lot | 17 | 44 | 8 | 9 | 1 |
| avg_open | 17 | 40 | 6 | 9 | 1 |
| lot_open | 17 | 45 | 6 | 9 | 2 |

Per window, lot_open, conservative

| windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.3380 | +0.2153 | -0.5533 | 3.16 | 5.10 | 100 | 167 | 0 | 1.4042 | 0.1688 | -0.2437 | -0.0651 | 0.2212 | 1.2333 | 8 / 17 |
| avg | -0.8967 | +0.8948 | -1.7915 | 3.75 | 9.45 | 160 | 305 | 50 | 0.6686 | 0.1633 | -0.1541 | -0.0778 | 0.1973 | 1.7915 | 2 / 17 |
| lot | -0.9272 | +0.9255 | -1.8527 | 3.45 | 9.68 | 159 | 311 | 56 | 0.6775 | 0.1577 | -0.1541 | -0.0779 | 0.1973 | 1.8527 | 3 / 17 |
| avg_open | -0.9635 | +1.0793 | -2.0428 | 4.72 | 10.06 | 170 | 325 | 59 | 1.1585 | 0.2040 | -0.1896 | -0.0979 | 0.1896 | 2.0428 | 1 / 17 |
| lot_open | -0.8317 | +1.1364 | -1.9681 | 5.21 | 9.50 | 173 | 331 | 61 | 1.1655 | 0.1988 | -0.1896 | -0.0979 | 0.1896 | 1.9681 | 2 / 17 |

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 23 | 0 | 0 | 19.2 | 35.5 | 76 | 27 |
| avg | 23 | 0 | 0 | 19.2 | 39.4 | 78 | 27 |
| lot | 23 | 0 | 0 | 19.2 | 39.4 | 78 | 27 |
| avg_open | 23 | 0 | 0 | 9.6 | 31.6 | 64 | 0 |
| lot_open | 23 | 0 | 0 | 9.6 | 31.6 | 64 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 17 | 28 | 5 | 4 | 1 |
| avg | 17 | 43 | 9 | 8 | 1 |
| lot | 17 | 44 | 8 | 9 | 1 |
| avg_open | 17 | 40 | 6 | 9 | 1 |
| lot_open | 17 | 45 | 6 | 9 | 2 |

Per window (lot_open, conservative)

| window | cycles | floor after each cycle $ | end floor $ | pair cost | net $ |
|---|---|---|---|---|---|
| 1400z | 0 | - | -0.140 | - | -0.1402 |
| 1405z | 0 | - | -0.150 | - | -0.1504 |
| 1410z | 0 | - | -0.190 | - | -0.1896 |
| 1415z | 0 | - | -0.154 | - | -0.1541 |
| 1420z | 1 | -0.105 | -0.129 | 0.977 | -0.1290 |
| 1425z | 2 | -0.016, -0.019 | -0.021 | 0.992 | -0.0209 |
| 1430z | 6 | -0.040, +0.026, +0.067, +0.064, +0.057, +0.058 | +0.058 | 0.755 | +0.0575 |
| 1435z | 1 | -0.001 | -0.115 | 0.857 | -0.1149 |
| 1440z | 1 | -0.044 | -0.056 | 0.946 | -0.0556 |
| 1445z | 2 | -0.040, +0.012 | -0.036 | 0.697 | -0.0359 |
| 1450z | 4 | -0.087, -0.087, -0.083, +0.058 | +0.047 | 0.697 | +0.0474 |
| 1455z | 2 | -0.085, +0.047 | -0.025 | 0.625 | -0.0249 |
| 1500z | 3 | -0.015, -0.049, -0.025 | -0.025 | 0.925 | -0.0246 |
| 1505z | 6 | -0.040, +0.018, +0.006, +0.070, +0.107, +0.105 | +0.105 | 0.885 | +0.1051 |
| 1510z | 6 | -0.043, -0.018, +0.022, -0.002, +0.014, +0.032 | +0.032 | 0.947 | +0.0324 |
| 1515z | 4 | -0.112, -0.108, +0.028, +0.277 | +0.274 | 0.587 | +0.2736 |
| 1520z | 0 | - | -0.103 | - | -0.1030 |
| 1525z | 2 | -0.083, +0.136 | +0.131 | 0.782 | +0.1307 |
| 1535z | 0 | - | -0.041 | - | -0.0407 |
| 1540z | 2 | -0.034, +0.029 | +0.004 | 0.527 | +0.0041 |
| 1545z | 1 | -0.026 | -0.107 | 0.811 | -0.1074 |
| 1550z | 1 | +0.004 | -0.099 | 0.603 | -0.0993 |
| 1555z | 1 | -0.018 | -0.092 | 0.602 | -0.0920 |

### HO_1400Z - neutral fills (MODELLED), 23 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 23 | 0 | 0 | 19.2 | 32.0 | 66 | 27 |
| avg | 23 | 0 | 0 | 19.2 | 32.0 | 68 | 27 |
| lot | 23 | 0 | 0 | 19.2 | 32.0 | 68 | 27 |
| avg_open | 23 | 0 | 0 | 9.6 | 30.4 | 57 | 0 |
| lot_open | 23 | 0 | 0 | 9.6 | 30.4 | 57 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 18 | 30 | 5 | 4 | 1 |
| avg | 18 | 47 | 9 | 9 | 0 |
| lot | 18 | 50 | 8 | 10 | 0 |
| avg_open | 18 | 43 | 7 | 9 | 0 |
| lot_open | 18 | 50 | 7 | 11 | 0 |

### HO_1605Z - conservative fills (MODELLED), 24 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 24 | 0 | 0 | 20.5 | 30.4 | 98 | 29 |
| avg | 24 | 1 | 0 | 20.5 | 31.9 | 146 | 29 |
| lot | 24 | 1 | 0 | 20.5 | 31.9 | 146 | 29 |
| avg_open | 24 | 1 | 0 | 9.4 | 26.0 | 95 | 0 |
| lot_open | 24 | 1 | 0 | 9.4 | 26.0 | 95 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 16 | 33 | 4 | 3 | 5 |
| avg | 15 | 44 | 6 | 10 | 2 |
| lot | 15 | 43 | 6 | 11 | 1 |
| avg_open | 16 | 51 | 7 | 9 | 3 |
| lot_open | 16 | 50 | 6 | 11 | 2 |

Per window, lot_open, conservative

| windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -0.2679 | +0.5306 | -0.7985 | 5.53 | 7.70 | 99 | 159 | 0 | 1.7136 | 0.2689 | -0.4278 | -0.1120 | 0.4278 | 2.0285 | 4 / 16 |
| avg | -0.7891 | +0.8397 | -1.6288 | 4.30 | 10.76 | 150 | 287 | 52 | 1.2669 | 0.1925 | -0.2515 | -0.0965 | 0.3552 | 2.1788 | 0 / 15 |
| lot | -0.6659 | +0.7364 | -1.4023 | 3.15 | 11.08 | 154 | 297 | 55 | 1.0103 | 0.1942 | -0.2098 | -0.0967 | 0.2592 | 2.2523 | 0 / 15 |
| avg_open | -0.8774 | +1.0967 | -1.9741 | 5.47 | 11.44 | 180 | 329 | 60 | 1.3780 | 0.2497 | -0.2426 | -0.1082 | 0.3564 | 2.5241 | 0 / 16 |
| lot_open | -0.6611 | +1.0362 | -1.6973 | 4.63 | 11.54 | 182 | 337 | 67 | 1.1402 | 0.2512 | -0.2198 | -0.1082 | 0.2709 | 2.5473 | 0 / 16 |

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 24 | 0 | 0 | 20.5 | 30.4 | 98 | 29 |
| avg | 24 | 1 | 0 | 20.5 | 31.9 | 146 | 29 |
| lot | 24 | 1 | 0 | 20.5 | 31.9 | 146 | 29 |
| avg_open | 24 | 1 | 0 | 9.4 | 26.0 | 95 | 0 |
| lot_open | 24 | 1 | 0 | 9.4 | 26.0 | 95 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 16 | 33 | 4 | 3 | 5 |
| avg | 15 | 44 | 6 | 10 | 2 |
| lot | 15 | 43 | 6 | 11 | 1 |
| avg_open | 16 | 51 | 7 | 9 | 3 |
| lot_open | 16 | 50 | 6 | 11 | 2 |

Per window (lot_open, conservative)

| window | cycles | floor after each cycle $ | end floor $ | pair cost | net $ |
|---|---|---|---|---|---|
| 1605z | 4 | -0.046, +0.020, +0.009, +0.022 | -0.200 | 0.786 | -0.2002 |
| 1610z | 0 | - | -0.076 | - | -0.0759 |
| 1615z | 0 | - | -0.104 | - | -0.1039 |
| 1620z | 0 | - | -0.166 | - | -0.1655 |
| 1625z | 0 | - | -0.137 | - | -0.1367 |
| 1630z | 0 | - | -0.166 | - | +0.3840 |
| 1635z | 2 | -0.054, +0.014 | -0.110 | 0.722 | -0.1104 |
| 1640z | 1 | -0.096 | -0.130 | 0.642 | -0.1302 |
| 1645z | 0 | - | -0.220 | - | -0.2198 |
| 1650z | 6 | -0.030, -0.011, -0.000, -0.065, -0.052, +0.103 | +0.103 | 0.696 | +0.1032 |
| 1655z | 0 | - | +0.000 | - | +0.0000 |
| 1700z | 2 | +0.001, -0.020 | -0.028 | 0.863 | -0.0275 |
| 1705z | 3 | -0.020, -0.009, +0.009 | -0.024 | 0.871 | -0.0239 |
| 1710z | 3 | -0.022, +0.013, +0.031 | +0.002 | 0.423 | +0.0022 |
| 1715z | 4 | -0.029, +0.038, -0.018, +0.071 | +0.041 | 0.807 | +0.0411 |
| 1720z | 4 | -0.059, -0.054, -0.033, -0.015 | -0.063 | 0.713 | -0.0629 |
| 1725z | 5 | -0.023, -0.007, +0.012, +0.020, +0.020 | +0.020 | 0.939 | +0.0200 |
| 1730z | 0 | - | -0.127 | - | -0.1273 |
| 1735z | 3 | -0.067, +0.006, +0.012 | -0.135 | 0.871 | +0.1650 |
| 1740z | 1 | -0.045 | -0.081 | 0.663 | -0.0809 |
| 1745z | 6 | -0.085, -0.003, +0.030, +0.036, +0.007, +0.050 | +0.018 | 0.778 | +0.0183 |
| 1750z | 2 | -0.018, -0.023 | -0.035 | 0.894 | -0.0348 |
| 1755z | 1 | +0.005 | -0.084 | 0.910 | -0.0836 |
| 1800z | 3 | -0.099, -0.102, +0.189 | +0.189 | 0.761 | +0.1886 |

### HO_1605Z - neutral fills (MODELLED), 24 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 24 | 0 | 0 | 20.5 | 30.4 | 91 | 29 |
| avg | 24 | 0 | 0 | 20.5 | 35.9 | 133 | 29 |
| lot | 24 | 0 | 0 | 20.5 | 35.9 | 133 | 29 |
| avg_open | 24 | 0 | 0 | 9.4 | 26.0 | 82 | 0 |
| lot_open | 24 | 0 | 0 | 9.4 | 26.0 | 82 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 16 | 32 | 4 | 3 | 5 |
| avg | 15 | 46 | 5 | 10 | 2 |
| lot | 16 | 47 | 6 | 11 | 1 |
| avg_open | 16 | 56 | 7 | 9 | 3 |
| lot_open | 17 | 56 | 8 | 11 | 3 |

### HO_1830Z - conservative fills (MODELLED), 24 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 24 | 0 | 0 | 22.8 | 32.5 | 76 | 30 |
| avg | 24 | 0 | 0 | 22.8 | 32.5 | 86 | 30 |
| lot | 24 | 0 | 0 | 22.8 | 32.5 | 86 | 30 |
| avg_open | 24 | 0 | 0 | 10.4 | 31.7 | 70 | 0 |
| lot_open | 24 | 0 | 0 | 10.4 | 31.7 | 70 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 18 | 35 | 4 | 4 | 6 |
| avg | 18 | 54 | 5 | 15 | 2 |
| lot | 18 | 57 | 4 | 14 | 3 |
| avg_open | 18 | 58 | 7 | 15 | 3 |
| lot_open | 18 | 58 | 7 | 14 | 4 |

Per window, lot_open, conservative

| windows pair cost > 0.96 / with pairs |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base | -1.0651 | +0.1116 | -1.1767 | 2.81 | 4.94 | 127 | 200 | 0 | 1.2130 | 0.1426 | -0.2227 | -0.0780 | 0.2072 | 1.5167 | 6 / 18 |
| avg | -1.1093 | +0.7939 | -1.9032 | 3.35 | 10.12 | 194 | 351 | 57 | 0.8032 | 0.1612 | -0.1513 | -0.0784 | 0.1513 | 1.9032 | 2 / 18 |
| lot | -1.0817 | +0.7246 | -1.8063 | 4.01 | 9.76 | 197 | 361 | 64 | 0.9472 | 0.1705 | -0.1513 | -0.0814 | 0.1513 | 1.8263 | 3 / 18 |
| avg_open | -1.3546 | +0.8403 | -2.1949 | 3.78 | 10.66 | 201 | 368 | 64 | 0.9919 | 0.1968 | -0.2502 | -0.0982 | 0.2646 | 2.1949 | 2 / 18 |
| lot_open | -1.3723 | +0.8359 | -2.2082 | 3.83 | 10.96 | 203 | 377 | 73 | 0.8677 | 0.1949 | -0.2502 | -0.0999 | 0.2646 | 2.2082 | 2 / 18 |

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 24 | 0 | 0 | 22.8 | 32.5 | 76 | 30 |
| avg | 24 | 0 | 0 | 22.8 | 32.5 | 86 | 30 |
| lot | 24 | 0 | 0 | 22.8 | 32.5 | 86 | 30 |
| avg_open | 24 | 0 | 0 | 10.4 | 31.7 | 70 | 0 |
| lot_open | 24 | 0 | 0 | 10.4 | 31.7 | 70 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 18 | 35 | 4 | 4 | 6 |
| avg | 18 | 54 | 5 | 15 | 2 |
| lot | 18 | 57 | 4 | 14 | 3 |
| avg_open | 18 | 58 | 7 | 15 | 3 |
| lot_open | 18 | 58 | 7 | 14 | 4 |

Per window (lot_open, conservative)

| window | cycles | floor after each cycle $ | end floor $ | pair cost | net $ |
|---|---|---|---|---|---|
| 1830z | 4 | -0.087, -0.083, +0.037, +0.042 | +0.034 | 0.842 | +0.0336 |
| 1835z | 3 | -0.006, +0.004, +0.014 | -0.056 | 0.769 | -0.0555 |
| 1840z | 4 | -0.070, -0.055, -0.007, +0.023 | +0.023 | 0.874 | +0.0226 |
| 1845z | 7 | -0.020, +0.006, +0.012, +0.018, +0.052, +0.031, +0.048 | +0.048 | 0.866 | +0.0484 |
| 1850z | 0 | - | -0.125 | - | -0.1247 |
| 1855z | 2 | -0.045, -0.031 | -0.250 | 0.794 | -0.2502 |
| 1900z | 4 | -0.044, -0.125, -0.125, -0.147 | -0.153 | 0.972 | -0.1531 |
| 1905z | 3 | +0.001, -0.029, +0.015 | -0.109 | 0.830 | -0.1093 |
| 1910z | 3 | +0.001, -0.001, -0.006 | -0.071 | 0.863 | -0.0708 |
| 1915z | 2 | -0.000, -0.042 | -0.098 | 0.894 | -0.0979 |
| 1920z | 0 | - | -0.049 | - | -0.0490 |
| 1925z | 2 | -0.008, -0.022 | -0.022 | 0.976 | -0.0219 |
| 1930z | 4 | -0.040, +0.017, +0.009, +0.027 | -0.027 | 0.672 | -0.0267 |
| 1935z | 0 | - | -0.115 | - | -0.1146 |
| 1940z | 0 | - | -0.130 | - | -0.1301 |
| 1945z | 2 | -0.116, +0.062 | +0.045 | 0.896 | +0.0451 |
| 1950z | 5 | -0.020, +0.006, +0.027, +0.029, +0.037 | -0.010 | 0.575 | -0.0101 |
| 1955z | 2 | +0.008, +0.012 | -0.022 | 0.667 | -0.0217 |
| 2000z | 4 | -0.055, -0.044, -0.040, +0.062 | +0.002 | 0.477 | +0.0023 |
| 2005z | 2 | +0.008, +0.046 | +0.009 | 0.765 | +0.0086 |
| 2010z | 0 | - | -0.195 | - | -0.1951 |
| 2015z | 0 | - | -0.150 | - | -0.1498 |
| 2020z | 2 | -0.042, +0.058 | +0.018 | 0.504 | +0.0183 |
| 2025z | 3 | +0.002, -0.028, +0.029 | +0.029 | 0.891 | +0.0293 |

### HO_1830Z - neutral fills (MODELLED), 24 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 24 | 0 | 0 | 22.8 | 31.7 | 69 | 30 |
| avg | 24 | 0 | 0 | 22.8 | 31.7 | 76 | 30 |
| lot | 24 | 0 | 0 | 22.8 | 31.7 | 76 | 30 |
| avg_open | 24 | 0 | 0 | 10.4 | 29.7 | 61 | 0 |
| lot_open | 24 | 0 | 0 | 10.4 | 29.7 | 61 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 20 | 39 | 4 | 5 | 7 |
| avg | 20 | 64 | 8 | 14 | 4 |
| lot | 20 | 70 | 8 | 14 | 4 |
| avg_open | 20 | 69 | 7 | 15 | 4 |
| lot_open | 20 | 72 | 7 | 15 | 4 |

### HELDOUT_ALL - conservative fills (MODELLED), 71 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 71 | 0 | 0 | 20.3 | 32.0 | 250 | 86 |
| avg | 71 | 1 | 0 | 20.3 | 33.1 | 310 | 86 |
| lot | 71 | 1 | 0 | 20.3 | 33.1 | 310 | 86 |
| avg_open | 71 | 1 | 0 | 9.6 | 29.7 | 229 | 0 |
| lot_open | 71 | 1 | 0 | 9.6 | 29.7 | 229 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 51 | 96 | 5 | 11 | 12 |
| avg | 50 | 141 | 9 | 33 | 5 |
| lot | 50 | 144 | 8 | 34 | 5 |
| avg_open | 51 | 149 | 7 | 33 | 7 |
| lot_open | 51 | 153 | 7 | 34 | 8 |

### HELDOUT_ALL - neutral fills (MODELLED), 71 settled windows

Opening

| arm | windows | no fill (never opened) | no order placed | median t first order s | median t first fill s | flat steps | flat+idle steps (no resting order) |
|---|---|---|---|---|---|---|---|
| base | 71 | 0 | 0 | 20.3 | 31.4 | 226 | 86 |
| avg | 71 | 0 | 0 | 20.3 | 31.9 | 277 | 86 |
| lot | 71 | 0 | 0 | 20.3 | 31.9 | 277 | 86 |
| avg_open | 71 | 0 | 0 | 9.6 | 27.6 | 200 | 0 |
| lot_open | 71 | 0 | 0 | 9.6 | 27.6 | 200 | 0 |

Accumulation cycles

| arm | windows with >=1 cycle | total cycles | max cycles/window | windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |
|---|---|---|---|---|---|
| base | 54 | 101 | 5 | 12 | 13 |
| avg | 53 | 157 | 9 | 33 | 6 |
| lot | 54 | 167 | 8 | 35 | 5 |
| avg_open | 54 | 168 | 7 | 33 | 7 |
| lot_open | 55 | 178 | 8 | 37 | 7 |
