# What is the 0.96 completion target worth? (DESCRIPTIVE / SIMULATED; one night; no live parity; analysis only)

No controller code, default, limit or configuration changed. Part A is a census of the recorded book and tape (91 windows, 796 acquisitions; cents per share). Part B is the real controller on the same windows with the existing parameter `completion_ceiling` varied (728 replay rows, 0 errors). Rules, targets, schedules and variants were fixed in the docstrings of `completion_target.py` and `completion_replay.py` before any result was produced. Pinned by `tests/test_l5_btc5m_ww_inventory_completion.py`. **Nothing here is a fill or realized P&L.**

## A. Census: every unmatched acquisition, completion at each target

An acquisition is a maker fill D cents under the side's opening bid (D = 5-30: falling-side; D = 0: an opening-price fill, a census proxy for an opening first leg, not the controller's one-legged openings). Taker cost includes the fee 0.11 x q x p x (1 - p) rounded up to the cent per order, which is 4c a share on a 0.25-share order near 50c, and requires displayed size at the ask >= the quantity. se is a bootstrap over windows.

#### Falling-side acquisitions, D = 5-30 pooled (hold to settlement with no completion: -3.11 (1.94))

| completion rule | acquisitions | completed | mean seconds to completion | margin per completed share | extra completions vs 0.96 (of which would have lost at settlement) | residual loss avoided per acquired share | uncompleted (of which lost) / their settlement P&L per acquired share | **EV per acquired share (se)** | **difference vs 0.96 (se)** |
|---|---|---|---|---|---|---|---|---|---|
| MAKER (traded strictly through), target 0.96 | 621 | 493 = 79% | 16 | 4.0 | 0 (0) | 0.00 | 128 (128) / -5.66 | **-2.48 (0.84)** | **+0.00 (0.00)** |
| MAKER (traded strictly through), target 0.97 | 621 | 512 = 82% | 13 | 3.0 | 19 (19) | 0.88 | 109 (109) / -4.77 | **-2.30 (0.71)** | **+0.18 (0.34)** |
| MAKER (traded strictly through), target 0.98 | 621 | 530 = 85% | 10 | 2.0 | 37 (37) | 1.71 | 91 (91) / -3.95 | **-2.24 (0.62)** | **+0.24 (0.45)** |
| MAKER (traded strictly through), target 0.99 | 621 | 552 = 89% | 7 | 1.0 | 59 (59) | 2.50 | 69 (69) / -3.16 | **-2.27 (0.58)** | **+0.21 (0.51)** |
| MAKER (traded strictly through), target 1.00 | 621 | 577 = 93% | 4 | 0.0 | 84 (84) | 3.74 | 44 (44) / -1.92 | **-1.92 (0.43)** | **+0.56 (0.66)** |
| MAKER (traded strictly through), schedule: 0.96 for 30 s, 0.98 to 60 s, then 1.00 | 621 | 503 = 81% | 16 | 3.5 | 10 (10) | 0.36 | 118 (118) / -5.30 | **-2.47 (0.81)** | **+0.02 (0.14)** |
| MAKER (traded strictly through), schedule: 0.96 until 120 s left, 0.98 until 60 s left, then 1.00 | 621 | 504 = 81% | 16 | 3.7 | 11 (11) | 0.31 | 117 (117) / -5.35 | **-2.36 (0.83)** | **+0.12 (0.11)** |
| MAKER (traded strictly through), schedule: 0.96 for 10 s, then 1.00 | 621 | 523 = 84% | 13 | 2.5 | 30 (30) | 1.07 | 98 (98) / -4.58 | **-2.44 (0.76)** | **+0.04 (0.25)** |
| MAKER, optimistic (fills on a print at the price), target 0.96 | 621 | 512 = 82% | 13 | 4.0 | 0 (0) | 0.00 | 109 (109) / -4.77 | **-1.48 (0.73)** | **+0.00 (0.00)** |
| MAKER, optimistic (fills on a print at the price), target 0.97 | 621 | 530 = 85% | 10 | 3.0 | 18 (18) | 0.83 | 91 (91) / -3.95 | **-1.39 (0.63)** | **+0.09 (0.29)** |
| MAKER, optimistic (fills on a print at the price), target 0.98 | 621 | 551 = 89% | 7 | 2.0 | 39 (39) | 1.58 | 70 (70) / -3.20 | **-1.42 (0.60)** | **+0.05 (0.39)** |
| MAKER, optimistic (fills on a print at the price), target 0.99 | 621 | 577 = 93% | 4 | 1.0 | 65 (65) | 2.85 | 44 (44) / -1.92 | **-0.99 (0.45)** | **+0.48 (0.52)** |
| MAKER, optimistic (fills on a print at the price), target 1.00 | 621 | 600 = 97% | 2 | 0.0 | 88 (88) | 3.81 | 21 (21) / -0.97 | **-0.97 (0.27)** | **+0.51 (0.58)** |
| TAKER 0.25 shares, target 0.96 | 621 | 391 = 63% | 31 | 6.1 | 0 (0) | 0.00 | 230 (230) / -10.82 | **-6.98 (1.35)** | **+0.00 (0.00)** |
| TAKER 0.25 shares, target 0.97 | 621 | 402 = 65% | 28 | 5.3 | 11 (11) | 0.57 | 219 (219) / -10.25 | **-6.83 (1.33)** | **+0.15 (0.20)** |
| TAKER 0.25 shares, target 0.98 | 621 | 422 = 68% | 25 | 4.2 | 31 (31) | 1.48 | 199 (199) / -9.33 | **-6.46 (1.21)** | **+0.52 (0.32)** |
| TAKER 0.25 shares, target 0.99 | 621 | 443 = 71% | 22 | 3.0 | 52 (52) | 2.61 | 178 (178) / -8.21 | **-6.06 (1.05)** | **+0.92 (0.49)** |
| TAKER 0.25 shares, target 1.00 | 621 | 460 = 74% | 19 | 2.0 | 69 (69) | 3.33 | 161 (161) / -7.48 | **-6.00 (0.98)** | **+0.98 (0.57)** |
| TAKER 0.25 shares, schedule: 0.96 for 30 s, 0.98 to 60 s, then 1.00 | 621 | 402 = 65% | 31 | 5.2 | 11 (11) | 0.62 | 219 (219) / -10.19 | **-6.82 (1.29)** | **+0.15 (0.23)** |
| TAKER 0.25 shares, schedule: 0.96 until 120 s left, 0.98 until 60 s left, then 1.00 | 621 | 399 = 64% | 31 | 5.8 | 8 (8) | 0.31 | 222 (222) / -10.50 | **-6.76 (1.35)** | **+0.22 (0.13)** |
| TAKER 0.25 shares, schedule: 0.96 for 10 s, then 1.00 | 621 | 427 = 69% | 25 | 3.4 | 36 (36) | 1.64 | 194 (194) / -9.18 | **-6.87 (1.20)** | **+0.11 (0.34)** |
| TAKER 0.50 shares, target 0.96 | 621 | 401 = 65% | 30 | 6.1 | 0 (0) | 0.00 | 220 (220) / -10.63 | **-6.70 (1.35)** | **+0.00 (0.00)** |
| TAKER 0.50 shares, target 0.97 | 621 | 414 = 67% | 27 | 5.2 | 13 (13) | 0.61 | 207 (207) / -10.01 | **-6.56 (1.33)** | **+0.14 (0.21)** |
| TAKER 0.50 shares, target 0.98 | 621 | 434 = 70% | 24 | 4.1 | 33 (33) | 1.51 | 187 (187) / -9.11 | **-6.22 (1.20)** | **+0.48 (0.32)** |
| TAKER 0.50 shares, target 0.99 | 621 | 454 = 73% | 20 | 3.0 | 53 (53) | 2.62 | 167 (167) / -8.00 | **-5.83 (1.05)** | **+0.87 (0.50)** |
| TAKER 0.50 shares, target 1.00 | 621 | 474 = 76% | 18 | 1.9 | 73 (73) | 3.44 | 147 (147) / -7.19 | **-5.74 (0.96)** | **+0.96 (0.58)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 0.96 | 621 | 362 = 58% | 33 | 8.3 | 0 (0) | 0.00 | 259 (259) / -12.27 | **-7.41 (1.47)** | **+0.00 (0.00)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 0.97 | 621 | 378 = 61% | 31 | 7.2 | 16 (16) | 0.68 | 243 (243) / -11.59 | **-7.22 (1.44)** | **+0.19 (0.26)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 0.98 | 621 | 399 = 64% | 27 | 5.8 | 37 (37) | 1.73 | 222 (222) / -10.54 | **-6.80 (1.36)** | **+0.61 (0.37)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 0.99 | 621 | 413 = 67% | 24 | 4.8 | 51 (51) | 2.42 | 208 (208) / -9.85 | **-6.68 (1.29)** | **+0.73 (0.42)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 1.00 | 621 | 431 = 69% | 22 | 3.6 | 69 (69) | 3.22 | 190 (190) / -9.05 | **-6.56 (1.21)** | **+0.85 (0.52)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 0.96 | 621 | 372 = 60% | 32 | 8.2 | 0 (0) | 0.00 | 249 (249) / -12.10 | **-7.18 (1.47)** | **+0.00 (0.00)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 0.97 | 621 | 388 = 62% | 29 | 7.1 | 16 (16) | 0.71 | 233 (233) / -11.38 | **-6.97 (1.44)** | **+0.20 (0.27)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 0.98 | 621 | 410 = 66% | 26 | 5.7 | 38 (38) | 1.75 | 211 (211) / -10.35 | **-6.59 (1.36)** | **+0.59 (0.37)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 0.99 | 621 | 423 = 68% | 23 | 4.7 | 51 (51) | 2.41 | 198 (198) / -9.68 | **-6.51 (1.29)** | **+0.67 (0.41)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 1.00 | 621 | 441 = 71% | 21 | 3.5 | 69 (69) | 3.25 | 180 (180) / -8.84 | **-6.38 (1.20)** | **+0.80 (0.52)** |

#### Opening-price fills, D = 0 (hold to settlement with no completion: -1.38 (0.78))

| completion rule | acquisitions | completed | mean seconds to completion | margin per completed share | extra completions vs 0.96 (of which would have lost at settlement) | residual loss avoided per acquired share | uncompleted (of which lost) / their settlement P&L per acquired share | **EV per acquired share (se)** | **difference vs 0.96 (se)** |
|---|---|---|---|---|---|---|---|---|---|
| MAKER (traded strictly through), target 0.96 | 175 | 145 = 83% | 22 | 4.0 | 0 (0) | 0.00 | 30 (30) / -7.41 | **-4.10 (1.34)** | **+0.00 (0.00)** |
| MAKER (traded strictly through), target 0.97 | 175 | 150 = 86% | 18 | 3.0 | 5 (5) | 1.00 | 25 (25) / -6.41 | **-3.84 (1.27)** | **+0.26 (0.51)** |
| MAKER (traded strictly through), target 0.98 | 175 | 158 = 90% | 13 | 2.0 | 13 (13) | 2.95 | 17 (17) / -4.46 | **-2.66 (1.11)** | **+1.44 (0.88)** |
| MAKER (traded strictly through), target 0.99 | 175 | 162 = 93% | 10 | 1.0 | 17 (17) | 3.80 | 13 (13) / -3.61 | **-2.69 (1.03)** | **+1.41 (0.95)** |
| MAKER (traded strictly through), target 1.00 | 175 | 171 = 98% | 5 | 0.0 | 26 (26) | 6.45 | 4 (4) / -0.97 | **-0.97 (0.51)** | **+3.13 (1.27)** |
| MAKER (traded strictly through), schedule: 0.96 for 30 s, 0.98 to 60 s, then 1.00 | 175 | 145 = 83% | 21 | 3.4 | 0 (0) | 0.00 | 30 (30) / -7.41 | **-4.60 (1.32)** | **-0.50 (0.08)** |
| MAKER (traded strictly through), schedule: 0.96 until 120 s left, 0.98 until 60 s left, then 1.00 | 175 | 145 = 83% | 22 | 4.0 | 0 (0) | 0.00 | 30 (30) / -7.41 | **-4.11 (1.34)** | **-0.01 (0.01)** |
| MAKER (traded strictly through), schedule: 0.96 for 10 s, then 1.00 | 175 | 155 = 89% | 16 | 2.0 | 10 (10) | 2.21 | 20 (20) / -5.21 | **-3.45 (1.16)** | **+0.65 (0.77)** |
| MAKER, optimistic (fills on a print at the price), target 0.96 | 175 | 150 = 86% | 19 | 4.0 | 0 (0) | 0.00 | 25 (25) / -6.41 | **-2.98 (1.29)** | **+0.00 (0.00)** |
| MAKER, optimistic (fills on a print at the price), target 0.97 | 175 | 158 = 90% | 13 | 3.0 | 8 (8) | 1.95 | 17 (17) / -4.46 | **-1.75 (1.13)** | **+1.23 (0.75)** |
| MAKER, optimistic (fills on a print at the price), target 0.98 | 175 | 162 = 93% | 10 | 2.0 | 12 (12) | 2.80 | 13 (13) / -3.61 | **-1.76 (1.05)** | **+1.22 (0.85)** |
| MAKER, optimistic (fills on a print at the price), target 0.99 | 175 | 170 = 97% | 5 | 1.0 | 20 (20) | 5.16 | 5 (5) / -1.25 | **-0.28 (0.59)** | **+2.70 (1.16)** |
| MAKER, optimistic (fills on a print at the price), target 1.00 | 175 | 173 = 99% | 3 | 0.0 | 23 (23) | 5.94 | 2 (2) / -0.47 | **-0.47 (0.36)** | **+2.51 (1.26)** |
| TAKER 0.25 shares, target 0.96 | 175 | 133 = 76% | 45 | 5.8 | 0 (0) | 0.00 | 42 (42) / -10.49 | **-6.09 (1.54)** | **+0.00 (0.00)** |
| TAKER 0.25 shares, target 0.97 | 175 | 134 = 77% | 41 | 4.7 | 1 (1) | 0.29 | 41 (41) / -10.20 | **-6.59 (1.50)** | **-0.50 (0.33)** |
| TAKER 0.25 shares, target 0.98 | 175 | 135 = 77% | 33 | 3.3 | 2 (2) | 0.66 | 40 (40) / -9.83 | **-7.32 (1.44)** | **-1.23 (0.54)** |
| TAKER 0.25 shares, target 0.99 | 175 | 138 = 79% | 29 | 2.3 | 5 (5) | 1.47 | 37 (37) / -9.02 | **-7.19 (1.37)** | **-1.10 (0.74)** |
| TAKER 0.25 shares, target 1.00 | 175 | 141 = 81% | 26 | 1.3 | 8 (8) | 2.25 | 34 (34) / -8.24 | **-7.21 (1.31)** | **-1.11 (0.90)** |
| TAKER 0.25 shares, schedule: 0.96 for 30 s, 0.98 to 60 s, then 1.00 | 175 | 135 = 77% | 40 | 4.2 | 2 (2) | 0.38 | 40 (40) / -10.11 | **-6.90 (1.47)** | **-0.81 (0.37)** |
| TAKER 0.25 shares, schedule: 0.96 until 120 s left, 0.98 until 60 s left, then 1.00 | 175 | 133 = 76% | 45 | 5.7 | 0 (0) | 0.00 | 42 (42) / -10.49 | **-6.13 (1.54)** | **-0.03 (0.03)** |
| TAKER 0.25 shares, schedule: 0.96 for 10 s, then 1.00 | 175 | 139 = 79% | 31 | 2.4 | 6 (6) | 1.62 | 36 (36) / -8.87 | **-6.96 (1.35)** | **-0.87 (0.75)** |
| TAKER 0.50 shares, target 0.96 | 175 | 133 = 76% | 43 | 5.8 | 0 (0) | 0.00 | 42 (42) / -10.49 | **-6.07 (1.54)** | **+0.00 (0.00)** |
| TAKER 0.50 shares, target 0.97 | 175 | 136 = 78% | 40 | 4.8 | 3 (3) | 0.79 | 39 (39) / -9.70 | **-5.97 (1.47)** | **+0.10 (0.54)** |
| TAKER 0.50 shares, target 0.98 | 175 | 138 = 79% | 32 | 3.4 | 5 (5) | 1.58 | 37 (37) / -8.91 | **-6.25 (1.37)** | **-0.18 (0.78)** |
| TAKER 0.50 shares, target 0.99 | 175 | 139 = 79% | 28 | 2.5 | 6 (6) | 1.89 | 36 (36) / -8.60 | **-6.65 (1.34)** | **-0.58 (0.85)** |
| TAKER 0.50 shares, target 1.00 | 175 | 145 = 83% | 25 | 1.4 | 12 (12) | 2.69 | 30 (30) / -7.81 | **-6.67 (1.31)** | **-0.61 (0.93)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 0.96 | 175 | 130 = 74% | 54 | 7.3 | 0 (0) | 0.00 | 45 (45) / -11.45 | **-6.00 (1.64)** | **+0.00 (0.00)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 0.97 | 175 | 131 = 75% | 48 | 5.9 | 1 (1) | 0.34 | 44 (44) / -11.10 | **-6.72 (1.57)** | **-0.72 (0.44)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 0.98 | 175 | 134 = 77% | 44 | 4.7 | 4 (4) | 1.27 | 41 (41) / -10.18 | **-6.59 (1.48)** | **-0.59 (0.68)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 0.99 | 175 | 137 = 78% | 39 | 3.7 | 7 (7) | 2.01 | 38 (38) / -9.43 | **-6.53 (1.44)** | **-0.53 (0.88)** |
| TAKER 0.25, 1 s latency, 1 tick slip, target 1.00 | 175 | 138 = 79% | 32 | 2.6 | 8 (8) | 2.42 | 37 (37) / -9.02 | **-6.94 (1.39)** | **-0.94 (0.97)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 0.96 | 175 | 130 = 74% | 52 | 7.5 | 0 (0) | 0.00 | 45 (45) / -11.45 | **-5.90 (1.65)** | **+0.00 (0.00)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 0.97 | 175 | 132 = 75% | 47 | 6.0 | 2 (2) | 0.43 | 43 (43) / -11.01 | **-6.52 (1.58)** | **-0.62 (0.46)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 0.98 | 175 | 135 = 77% | 43 | 4.7 | 5 (5) | 1.36 | 40 (40) / -10.09 | **-6.43 (1.49)** | **-0.53 (0.70)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 0.99 | 175 | 137 = 78% | 38 | 3.9 | 7 (7) | 2.01 | 38 (38) / -9.43 | **-6.39 (1.45)** | **-0.49 (0.89)** |
| TAKER 0.50, 1 s latency, 1 tick slip, target 1.00 | 175 | 140 = 80% | 32 | 2.8 | 10 (10) | 2.62 | 35 (35) / -8.82 | **-6.57 (1.40)** | **-0.67 (0.99)** |

#### By fall depth, MAKER completion: EV per acquired share (se) and difference vs 0.96 (se)

| D | acquisitions | 0.96: completed / EV | 0.97 | 0.98 | 0.99 | 1.00 |
|---|---|---|---|---|---|---|
| 0 | 175 | 83% / -4.10 (1.34) | 86% / -3.84 (1.27); diff +0.26 (0.51) | 90% / -2.66 (1.11); diff +1.44 (0.88) | 93% / -2.69 (1.03); diff +1.41 (0.95) | 98% / -0.97 (0.51); diff +3.13 (1.27) |
| 5 | 155 | 88% / -1.18 (1.19) | 90% / -0.98 (1.05); diff +0.20 (0.58) | 92% / -0.80 (0.84); diff +0.38 (0.86) | 94% / -1.54 (0.81); diff -0.36 (0.87) | 96% / -1.45 (0.60); diff -0.26 (1.02) |
| 10 | 141 | 79% / -2.75 (1.22) | 83% / -2.75 (1.15); diff +0.00 (0.40) | 86% / -2.67 (1.04); diff +0.09 (0.63) | 89% / -2.70 (0.96); diff +0.05 (0.79) | 93% / -2.39 (0.81); diff +0.36 (0.95) |
| 15 | 125 | 83% / -1.72 (1.32) | 84% / -2.14 (1.22); diff -0.42 (0.43) | 85% / -2.89 (1.19); diff -1.17 (0.44) | 87% / -3.20 (1.13); diff -1.48 (0.60) | 92% / -2.36 (0.83); diff -0.64 (1.00) |
| 20 | 117 | 74% / -3.51 (1.35) | 79% / -2.57 (1.13); diff +0.94 (0.80) | 80% / -2.74 (1.01); diff +0.77 (0.94) | 85% / -2.45 (0.86); diff +1.06 (1.08) | 91% / -1.63 (0.62); diff +1.88 (1.25) |
| 30 | 83 | 65% / -4.16 (1.55) | 70% / -3.86 (1.45); diff +0.30 (0.56) | 80% / -2.53 (1.23); diff +1.63 (0.98) | 89% / -1.27 (0.84); diff +2.89 (1.33) | 90% / -1.76 (0.72); diff +2.40 (1.38) |

## B. Inventory level: the real controller, `completion_ceiling` 0.96 / 0.97 / 0.98

Parameter names (`L5_BTC5M_MAKER_HYBRID_PARAMS`): `pair_ceiling` (0.96; the code admits 0.80-0.96) prices every maker bid; `completion_ceiling` (configured 0.98; the code admits 0.80-0.98 and not below `pair_ceiling`) is the exposure-reducing relief on the top completion rung and the cap of the cycle taker, which also has a hard code ceiling of 0.98 (`CYCLE_TAKER_HARD_CEILING`). **0.99 and 1.00 cannot be run without changing code bounds and were not.** Setting: planner `{"risk_budget_usd": "0.05"}`, core 0.50, approved limits, cycle taker as configured (45 s dwell, 0.50 qty, $0.03 an order, 1 a window). 0.98 is the configured value and the base.

#### Replay, 91 windows, THROUGH fill model (SIMULATED)

| completion_ceiling | matched qty | average completed-pair cost (all-in) | matched P&L | residual P&L | **NET /91 (se)** | **vs 0.98, paired (se)** | H1 (45) | H2 (46) | add orders filled | reversal purchases filled (qty) | taker orders (all kinds) / qty / fees | adds left unmatched at settlement: qty (windows) | losing windows | worst window | worst step after core balanced | max per-side / exposure / unmatched (limits 1.20 / 2.00 / 0.40) | worst step incl. opening (limit 0.50) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.96 (no relief) | 34.29 | 0.9309 | +2.371 | -4.190 | **-1.819 (0.986)** | **-0.028 (0.109)** | -0.014 | -0.014 | 35 | 5.79 | 4 / 0.57 / $0.0082 | 1.68 (8) | 21 | -0.285 | -0.050 | 0.56 / 0.93 / 0.28 | -0.285 |
| 0.97 | 34.51 | 0.9320 | +2.348 | -4.092 | **-1.744 (0.990)** | **+0.047 (0.066)** | -0.010 | +0.057 | 35 | 6.01 | 7 / 0.90 / $0.0166 | 1.46 (7) | 20 | -0.285 | -0.050 | 0.56 / 0.94 / 0.28 | -0.285 |
| 0.98 (configured, base) | 34.28 | 0.9326 | +2.309 | -4.100 | **-1.791 (0.987)** | **+0.000 (0.000)** | +0.000 | +0.000 | 34 | 5.78 | 9 / 0.85 / $0.0149 | 1.48 (8) | 20 | -0.285 | -0.050 | 0.56 / 0.95 / 0.28 | -0.285 |

#### Replay, 91 windows, QUEUE fill model (SIMULATED)

| completion_ceiling | matched qty | average completed-pair cost (all-in) | matched P&L | residual P&L | **NET /91 (se)** | **vs 0.98, paired (se)** | H1 (45) | H2 (46) | add orders filled | reversal purchases filled (qty) | taker orders (all kinds) / qty / fees | adds left unmatched at settlement: qty (windows) | losing windows | worst window | worst step after core balanced | max per-side / exposure / unmatched (limits 1.20 / 2.00 / 0.40) | worst step incl. opening (limit 0.50) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.96 (no relief) | 34.76 | 0.9314 | +2.384 | -4.011 | **-1.626 (0.964)** | **-0.050 (0.117)** | -0.048 | -0.003 | 35 | 5.76 | 4 / 0.57 / $0.0082 | 1.76 (10) | 20 | -0.285 | -0.050 | 0.55 / 0.93 / 0.28 | -0.285 |
| 0.97 | 34.87 | 0.9345 | +2.283 | -3.874 | **-1.591 (0.962)** | **-0.015 (0.029)** | -0.011 | -0.004 | 34 | 5.87 | 5 / 0.66 / $0.0107 | 1.44 (10) | 19 | -0.285 | -0.050 | 0.55 / 0.94 / 0.28 | -0.285 |
| 0.98 (configured, base) | 34.91 | 0.9345 | +2.285 | -3.861 | **-1.576 (0.963)** | **+0.000 (0.000)** | +0.000 | +0.000 | 34 | 5.91 | 7 / 0.76 / $0.0126 | 1.40 (10) | 19 | -0.285 | -0.050 | 0.56 / 0.95 / 0.28 | -0.285 |

## C. Reading (DESCRIPTIVE / SIMULATED; one night; no live parity)

**Relaxing the target trades margin for completion and nets out to about zero.** For falling-side acquisitions with maker completion, moving the target from 0.96 to 1.00 raises completion from 79% to 93% and cuts the margin from 4c to 0c. EV per acquired share moves from -2.48 (0.84) to -1.92 (0.43): +0.56 (0.66). At 0.97 / 0.98 / 0.99 the difference is +0.18 (0.34) / +0.24 (0.45) / +0.21 (0.51). None is distinguishable from zero, and the EV is negative at every target.

**Why it nets out.** Every extra completion a looser target buys is a share that would otherwise have lost in full (84 of 84 at 1.00): if the other side never became cheap enough for 0.96, the acquired side never recovered 4c, and it lost. So the residual loss avoided is real (0.88 / 1.71 / 2.50 / 3.74c per acquired share at 0.97 / 0.98 / 0.99 / 1.00). But the looser bid also fills first on the 79% that would have completed at 0.96 anyway, giving up 1-4c on each (0.79 / 1.58 / 2.37 / 3.16c per acquired share). The two almost cancel.

**Time-varying targets do nothing measurable:** +0.02 (0.14), +0.12 (0.11), +0.04 (0.25) for the three pre-registered schedules.

**Taker completion is much worse than maker at every target** (-6.0 to -7.4 against -1.9 to -2.5). The fee rounds up to a whole cent per order, which is 4c a share on a 0.25 or 0.50-share order near 50c, and it completes less often (58-76%). Relaxing the taker target helps it a little (+0.98 (0.57) at 1.00) and leaves it far below maker. Latency and one tick of slip cost a further 0.4-0.6c.

**Opening-price fills (D = 0) are the one place a looser target shows:** maker completion at 1.00 is -0.97 (0.51) against -4.10 (1.34) at 0.96, +3.13 (1.27), with 98% completing. That is about what holding to settlement gives (-1.38 (0.78)): at 0.96 the target caps the shares that recover at +4c and keeps the full loss on those that do not. This concerns the opening recovery cap (`L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP`), not `completion_ceiling`, and it is a census proxy, not the controller's one-legged openings.

**By depth the sign is mixed** (looser is worse at a 15c fall, -1.17 (0.44) at 0.98; better at 30c, +2.89 (1.33) at 0.99). That is 20 cells with no correction; it is not a robust pattern.

**Inventory level, real controller.** Within the range the code admits, the completion ceiling makes no measurable difference to settled net: 0.96 against the configured 0.98 is -0.028 (0.109) THROUGH and -0.050 (0.117) QUEUE; 0.97 is +0.047 (0.066) and -0.015 (0.029). The average completed-pair cost moves from 0.9309 to 0.9326, adds left unmatched from 1.68 to 1.48 shares. Every approved limit holds at every step in all three. 0.99 and 1.00 cannot be run without changing code bounds.

**Plainly:** the 0.96 target is not what is costing money, and relaxing it is not what would make money. On this night it trades margin for completion roughly one for one. The loss is in what is acquired and at what price, which a completion target cannot repair after the fact. No configuration change is supported by this.
