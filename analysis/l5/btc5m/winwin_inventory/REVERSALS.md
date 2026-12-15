# Do falls recover? A census of the 91 recorded windows (DESCRIPTIVE / SIMULATED; one night; no live parity)

Book and public tape only; independent of every controller rule. 91 windows (UP won 44, DOWN won 47). Prices in cents; EV in cents per share. Intervals are Wilson 95%. Events from one window (two sides, five depths) are not independent, so every se and interval is too narrow; treat them as a lower bound on the uncertainty. Definitions are in the docstring of `reversals.py` and were fixed before the results were looked at. Pinned by `tests/test_l5_btc5m_ww_inventory_reversals.py`. **Nothing here is a fill or realized P&L.**

## 1. After a side falls D cents: does the other side become purchasable, does the fallen side win, or neither?

#### reference (a): the side's opening bid at 20-40 s; all times pooled

| fall D | events | mean fall price | other side maker-reachable at pair <= 1.00 | <= 0.98 | <= 0.96 [95%] | <= 0.90 | <= 0.80 | taker-reachable (fee incl.) <= 1.00 | taker <= 0.96 | fallen side wins [95%] | neither: no completion <= 1.00 and the side loses [95%] | seconds to maker recovery at 0.96: 25% / median / 75% |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | 154 | 43 | 152/154 = 99% | 145/154 = 94% | 136/154 = 88% [82-92] | 108/154 = 70% | 93/154 = 60% | 132/154 = 86% | 113/154 = 73% | 63/154 = 41% [33-49] | 2/154 = 1% [0-5] | 2 / 6 / 22 |
| 10 | 142 | 38 | 136/142 = 96% | 125/142 = 88% | 115/142 = 81% [74-87] | 89/142 = 63% | 76/142 = 54% | 115/142 = 81% | 96/142 = 68% | 51/142 = 36% [28-44] | 6/142 = 4% [2-9] | 3 / 7 / 20 |
| 15 | 126 | 33 | 117/126 = 93% | 105/126 = 83% | 100/126 = 79% [71-86] | 79/126 = 63% | 55/126 = 44% | 99/126 = 79% | 84/126 = 67% | 36/126 = 29% [21-37] | 9/126 = 7% [4-13] | 2 / 5 / 14 |
| 20 | 116 | 29 | 107/116 = 92% | 93/116 = 80% | 84/116 = 72% [64-80] | 70/116 = 60% | 47/116 = 41% | 87/116 = 75% | 72/116 = 62% | 29/116 = 25% [18-34] | 9/116 = 8% [4-14] | 2 / 4 / 9 |
| 30 | 83 | 21 | 76/83 = 92% | 63/83 = 76% | 52/83 = 63% [52-72] | 40/83 = 48% | 24/83 = 29% | 55/83 = 66% | 39/83 = 47% | 12/83 = 14% [8-24] | 7/83 = 8% [4-16] | 1 / 3 / 18 |

#### reference (a): the side's opening bid at 20-40 s; by time left when the fall happened

| fall D | time left | events | maker-reachable pair <= 0.96 | <= 0.90 | fallen side wins | neither |
|---|---|---|---|---|---|---|
| 5 | >240 | 121 | 107/121 = 88% [82-93] | 85/121 = 70% | 55/121 = 45% | 1/121 = 1% |
| 5 | 180-240 | 25 | 21/25 = 84% [65-94] | 19/25 = 76% | 7/25 = 28% | 1/25 = 4% |
| 5 | 120-180 | 7 (n<10, not reliable) | 7/7 = 100% [65-100] | 4/7 = 57% | 1/7 = 14% | 0/7 = 0% |
| 5 | 60-120 | 1 (n<10, not reliable) | 1/1 = 100% [21-100] | 0/1 = 0% | 0/1 = 0% | 0/1 = 0% |
| 5 | <60 | 0 (n<10, not reliable) | n/a | n/a | n/a | n/a |
| 10 | >240 | 80 | 69/80 = 86% [77-92] | 53/80 = 66% | 36/80 = 45% | 0/80 = 0% |
| 10 | 180-240 | 34 | 27/34 = 79% [63-90] | 21/34 = 62% | 9/34 = 26% | 1/34 = 3% |
| 10 | 120-180 | 22 | 16/22 = 73% [52-87] | 12/22 = 55% | 5/22 = 23% | 3/22 = 14% |
| 10 | 60-120 | 5 (n<10, not reliable) | 3/5 = 60% [23-88] | 3/5 = 60% | 1/5 = 20% | 1/5 = 20% |
| 10 | <60 | 1 (n<10, not reliable) | 0/1 = 0% [0-79] | 0/1 = 0% | 0/1 = 0% | 1/1 = 100% |
| 15 | >240 | 53 | 46/53 = 87% [75-93] | 38/53 = 72% | 19/53 = 36% | 2/53 = 4% |
| 15 | 180-240 | 35 | 27/35 = 77% [61-88] | 20/35 = 57% | 8/35 = 23% | 0/35 = 0% |
| 15 | 120-180 | 21 | 18/21 = 86% [65-95] | 14/21 = 67% | 7/21 = 33% | 2/21 = 10% |
| 15 | 60-120 | 15 | 9/15 = 60% [36-80] | 7/15 = 47% | 2/15 = 13% | 3/15 = 20% |
| 15 | <60 | 2 (n<10, not reliable) | 0/2 = 0% [0-66] | 0/2 = 0% | 0/2 = 0% | 2/2 = 100% |
| 20 | >240 | 27 | 21/27 = 78% [59-89] | 19/27 = 70% | 7/27 = 26% | 3/27 = 11% |
| 20 | 180-240 | 43 | 34/43 = 79% [65-89] | 29/43 = 67% | 12/43 = 28% | 1/43 = 2% |
| 20 | 120-180 | 27 | 19/27 = 70% [52-84] | 13/27 = 48% | 7/27 = 26% | 2/27 = 7% |
| 20 | 60-120 | 17 | 10/17 = 59% [36-78] | 9/17 = 53% | 3/17 = 18% | 3/17 = 18% |
| 20 | <60 | 2 (n<10, not reliable) | 0/2 = 0% [0-66] | 0/2 = 0% | 0/2 = 0% | 0/2 = 0% |
| 30 | >240 | 9 (n<10, not reliable) | 7/9 = 78% [45-94] | 4/9 = 44% | 2/9 = 22% | 0/9 = 0% |
| 30 | 180-240 | 29 | 19/29 = 66% [47-80] | 16/29 = 55% | 6/29 = 21% | 4/29 = 14% |
| 30 | 120-180 | 22 | 14/22 = 64% [43-80] | 9/22 = 41% | 2/22 = 9% | 2/22 = 9% |
| 30 | 60-120 | 14 | 5/14 = 36% [16-61] | 4/14 = 29% | 0/14 = 0% | 1/14 = 7% |
| 30 | <60 | 9 (n<10, not reliable) | 7/9 = 78% [45-94] | 7/9 = 78% | 2/9 = 22% | 0/9 = 0% |

#### reference (b): 50c; all times pooled

| fall D | events | mean fall price | other side maker-reachable at pair <= 1.00 | <= 0.98 | <= 0.96 [95%] | <= 0.90 | <= 0.80 | taker-reachable (fee incl.) <= 1.00 | taker <= 0.96 | fallen side wins [95%] | neither: no completion <= 1.00 and the side loses [95%] | seconds to maker recovery at 0.96: 25% / median / 75% |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | 158 | 45 | 141/158 = 89% | 133/158 = 84% | 127/158 = 80% [73-86] | 112/158 = 71% | 95/158 = 60% | 125/158 = 79% | 115/158 = 73% | 67/158 = 42% [35-50] | 17/158 = 11% [7-17] | 3 / 9 / 27 |
| 10 | 150 | 40 | 127/150 = 85% | 125/150 = 83% | 121/150 = 81% [74-86] | 106/150 = 71% | 85/150 = 57% | 116/150 = 77% | 108/150 = 72% | 59/150 = 39% [32-47] | 23/150 = 15% [10-22] | 2 / 6 / 19 |
| 15 | 137 | 35 | 126/137 = 92% | 117/137 = 85% | 108/137 = 79% [71-85] | 96/137 = 70% | 79/137 = 58% | 105/137 = 77% | 95/137 = 69% | 46/137 = 34% [26-42] | 11/137 = 8% [5-14] | 2 / 7 / 18 |
| 20 | 124 | 30 | 114/124 = 92% | 107/124 = 86% | 100/124 = 81% [73-87] | 80/124 = 65% | 65/124 = 52% | 97/124 = 78% | 82/124 = 66% | 33/124 = 27% [20-35] | 10/124 = 8% [4-14] | 1 / 4 / 11 |
| 30 | 106 | 20 | 96/106 = 91% | 89/106 = 84% | 76/106 = 72% [62-79] | 56/106 = 53% | 39/106 = 37% | 79/106 = 75% | 57/106 = 54% | 15/106 = 14% [9-22] | 10/106 = 9% [5-17] | 1 / 4 / 12 |

#### reference (b): 50c; by time left when the fall happened

| fall D | time left | events | maker-reachable pair <= 0.96 | <= 0.90 | fallen side wins | neither |
|---|---|---|---|---|---|---|
| 5 | >240 | 133 | 106/133 = 80% [72-86] | 96/133 = 72% | 57/133 = 43% | 17/133 = 13% |
| 5 | 180-240 | 13 | 10/13 = 77% [50-92] | 7/13 = 54% | 5/13 = 38% | 0/13 = 0% |
| 5 | 120-180 | 9 (n<10, not reliable) | 8/9 = 89% [56-98] | 7/9 = 78% | 4/9 = 44% | 0/9 = 0% |
| 5 | 60-120 | 2 (n<10, not reliable) | 2/2 = 100% [34-100] | 2/2 = 100% | 1/2 = 50% | 0/2 = 0% |
| 5 | <60 | 1 (n<10, not reliable) | 1/1 = 100% [21-100] | 0/1 = 0% | 0/1 = 0% | 0/1 = 0% |
| 10 | >240 | 113 | 90/113 = 80% [71-86] | 81/113 = 72% | 45/113 = 40% | 18/113 = 16% |
| 10 | 180-240 | 20 | 17/20 = 85% [64-95] | 16/20 = 80% | 9/20 = 45% | 2/20 = 10% |
| 10 | 120-180 | 14 | 12/14 = 86% [60-96] | 8/14 = 57% | 4/14 = 29% | 2/14 = 14% |
| 10 | 60-120 | 2 (n<10, not reliable) | 1/2 = 50% [9-91] | 1/2 = 50% | 1/2 = 50% | 1/2 = 50% |
| 10 | <60 | 1 (n<10, not reliable) | 1/1 = 100% [21-100] | 0/1 = 0% | 0/1 = 0% | 0/1 = 0% |
| 15 | >240 | 92 | 72/92 = 78% [69-85] | 65/92 = 71% | 31/92 = 34% | 10/92 = 11% |
| 15 | 180-240 | 21 | 17/21 = 81% [60-92] | 16/21 = 76% | 8/21 = 38% | 1/21 = 5% |
| 15 | 120-180 | 19 | 15/19 = 79% [57-91] | 11/19 = 58% | 5/19 = 26% | 0/19 = 0% |
| 15 | 60-120 | 4 (n<10, not reliable) | 3/4 = 75% [30-95] | 3/4 = 75% | 2/4 = 50% | 0/4 = 0% |
| 15 | <60 | 1 (n<10, not reliable) | 1/1 = 100% [21-100] | 1/1 = 100% | 0/1 = 0% | 0/1 = 0% |
| 20 | >240 | 71 | 58/71 = 82% [71-89] | 47/71 = 66% | 19/71 = 27% | 6/71 = 8% |
| 20 | 180-240 | 23 | 18/23 = 78% [58-90] | 14/23 = 61% | 8/23 = 35% | 3/23 = 13% |
| 20 | 120-180 | 21 | 15/21 = 71% [50-86] | 13/21 = 62% | 3/21 = 14% | 1/21 = 5% |
| 20 | 60-120 | 8 (n<10, not reliable) | 8/8 = 100% [68-100] | 5/8 = 62% | 3/8 = 38% | 0/8 = 0% |
| 20 | <60 | 1 (n<10, not reliable) | 1/1 = 100% [21-100] | 1/1 = 100% | 0/1 = 0% | 0/1 = 0% |
| 30 | >240 | 29 | 23/29 = 79% [62-90] | 16/29 = 55% | 7/29 = 24% | 1/29 = 3% |
| 30 | 180-240 | 32 | 23/32 = 72% [55-84] | 15/32 = 47% | 4/32 = 12% | 0/32 = 0% |
| 30 | 120-180 | 25 | 17/25 = 68% [48-83] | 13/25 = 52% | 1/25 = 4% | 4/25 = 16% |
| 30 | 60-120 | 14 | 8/14 = 57% [33-79] | 7/14 = 50% | 1/14 = 7% | 4/14 = 29% |
| 30 | <60 | 6 (n<10, not reliable) | 5/6 = 83% [44-97] | 5/6 = 83% | 2/6 = 33% | 1/6 = 17% |

## 2. Expected value of a maker bid resting D cents below the reference (cents per share)

Break-even completion probability q* = P / (100 - X + P): the share of fills that must complete at pair X if every uncompleted share were lost in full. Hold to settlement breaks even when the side wins with probability P / 100. The 0.96 / 0.98 / 1.00 rules and HOLD were fixed in advance; the 0.90 and 0.80 columns were added after the first look (the owner's illustration completes far below 0.96) and are marked POST HOC.

#### reference (a): the side's opening bid at 20-40 s; fill model THROUGH

| D | time left at the fill | fills | mean price P | completed at pair <= 0.96 (observed q) | break-even q* at 0.96 | side wins (observed) | break-even win rate for HOLD | EV complete at 0.96 (se) | EV complete at 0.98 (se) | EV complete at 1.00 (se) | EV HOLD to settlement (se) | fills needed to tell the 0.96 EV from zero at 2 se | POST HOC: completed at <= 0.90 / EV (se) | POST HOC: completed at <= 0.80 / EV (se) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | ALL | 155 | 43 | 136/155 = 88% | 92% | 64/155 = 41% | 43% | -1.2 (1.2) | -0.8 (0.8) | -1.4 (0.6) | -1.9 (3.8) | 641 | 109/155 = 70% / -4.7 (2.0) | 95/155 = 61% / -2.8 (2.5) |
| 5 | >240 | 121 | 44 | 107/121 = 88% | 92% | 56/121 = 46% | 44% | -0.9 (1.3) | -0.5 (0.9) | -1.1 (0.6) | +2.5 (4.3) | 1128 | 86/121 = 71% / -4.4 (2.2) | 75/121 = 62% / -2.6 (2.8) |
| 5 | 180-240 | 24 | 40 | 20/24 = 83% | 91% | 6/24 = 25% | 40% | -3.3 (3.9) | -2.0 (2.5) | -2.0 (2.0) | -14.7 (9.1) | 132 | 18/24 = 75% / -1.9 (4.7) | 16/24 = 67% / +2.6 (5.6) |
| 5 | 120-180 | 9 (n<10, not reliable) | 46 | 8/9 = 89% | 92% | 2/9 = 22% | 46% | -0.6 (4.6) | -2.3 (4.3) | -4.1 (4.1) | -23.3 (13.3) | 2421 | 5/9 = 56% / -13.7 (10.0) | 4/9 = 44% / -16.1 (12.0) |
| 5 | 60-120 | 1 (n<10, not reliable) | 30 | 1/1 = 100% | 88% | 0/1 = 0% | 30% | +4.0 (0.0) | +2.0 (0.0) | +0.0 (0.0) | -30.0 (0.0) | 0 | 0/1 = 0% / -30.0 (0.0) | 0/1 = 0% / -30.0 (0.0) |
| 5 | <60 | 0 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 10 | ALL | 141 | 38 | 112/141 = 79% | 90% | 50/141 = 35% | 38% | -2.8 (1.3) | -2.7 (1.1) | -2.4 (0.8) | -2.4 (3.8) | 118 | 87/141 = 62% / -6.9 (2.0) | 74/141 = 52% / -5.6 (2.4) |
| 10 | >240 | 81 | 40 | 68/81 = 84% | 91% | 36/81 = 44% | 40% | -2.0 (1.7) | -2.1 (1.4) | -1.7 (1.0) | +4.1 (5.4) | 234 | 53/81 = 65% / -6.7 (2.7) | 47/81 = 58% / -4.2 (3.4) |
| 10 | 180-240 | 32 | 32 | 25/32 = 78% | 89% | 9/32 = 28% | 32% | -1.6 (2.2) | -1.2 (1.8) | -0.3 (0.3) | -3.9 (7.4) | 244 | 19/32 = 59% / -5.1 (3.8) | 16/32 = 50% / -3.8 (4.7) |
| 10 | 120-180 | 21 | 38 | 15/21 = 71% | 90% | 4/21 = 19% | 38% | -6.0 (4.0) | -6.0 (3.7) | -6.4 (3.5) | -19.0 (7.8) | 38 | 11/21 = 52% / -11.3 (5.6) | 8/21 = 38% / -13.9 (6.5) |
| 10 | 60-120 | 5 (n<10, not reliable) | 31 | 3/5 = 60% | 89% | 1/5 = 20% | 31% | -5.6 (6.0) | -3.2 (5.2) | -4.8 (4.8) | -11.4 (14.5) | 24 | 3/5 = 60% / -2.0 (7.5) | 2/5 = 40% / -5.0 (10.3) |
| 10 | <60 | 2 (n<10, not reliable) | 44 | 1/2 = 50% | 92% | 0/2 = 0% | 44% | -12.5 (16.5) | -13.5 (15.5) | -14.5 (14.5) | -43.5 (14.5) | 14 | 1/2 = 50% / -9.5 (19.5) | 1/2 = 50% / -4.5 (24.5) |
| 15 | ALL | 125 | 33 | 104/125 = 83% | 89% | 36/125 = 29% | 33% | -1.7 (1.3) | -2.9 (1.2) | -2.4 (0.8) | -4.4 (3.8) | 288 | 83/125 = 66% / -2.6 (1.8) | 59/125 = 47% / -6.2 (2.4) |
| 15 | >240 | 57 | 34 | 50/57 = 88% | 89% | 19/57 = 33% | 34% | -0.1 (1.7) | -1.0 (1.4) | -2.3 (1.2) | -0.3 (6.0) | 41916 | 42/57 = 74% / -0.6 (2.6) | 31/57 = 54% / -3.4 (3.6) |
| 15 | 180-240 | 30 | 36 | 23/30 = 77% | 90% | 8/30 = 27% | 36% | -4.5 (3.2) | -5.6 (3.0) | -1.8 (1.3) | -8.9 (7.6) | 60 | 18/30 = 60% / -6.3 (4.2) | 13/30 = 43% / -10.1 (5.4) |
| 15 | 120-180 | 26 | 33 | 21/26 = 81% | 89% | 8/26 = 31% | 33% | -3.0 (3.4) | -4.7 (3.3) | -3.3 (2.3) | -2.2 (8.3) | 132 | 16/26 = 62% / -3.3 (4.1) | 11/26 = 42% / -7.6 (5.3) |
| 15 | 60-120 | 10 | 23 | 9/10 = 90% | 85% | 1/10 = 10% | 23% | +2.5 (1.5) | +0.7 (1.3) | +0.0 (0.0) | -13.2 (8.7) | 15 | 6/10 = 60% / -0.1 (4.2) | 3/10 = 30% / -7.7 (6.3) |
| 15 | <60 | 2 (n<10, not reliable) | 38 | 1/2 = 50% | 91% | 0/2 = 0% | 38% | -10.0 (14.0) | -11.0 (13.0) | -12.0 (12.0) | -38.5 (14.5) | 16 | 1/2 = 50% / -7.0 (17.0) | 1/2 = 50% / -2.0 (22.0) |
| 20 | ALL | 117 | 29 | 87/117 = 74% | 88% | 32/117 = 27% | 29% | -3.5 (1.4) | -2.7 (1.0) | -1.6 (0.6) | -1.8 (3.8) | 71 | 68/117 = 58% / -4.9 (1.8) | 51/117 = 44% / -6.1 (2.4) |
| 20 | >240 | 24 | 34 | 19/24 = 79% | 90% | 7/24 = 29% | 34% | -3.8 (3.3) | -1.5 (2.4) | -3.3 (2.3) | -5.2 (9.3) | 73 | 16/24 = 67% / -5.1 (4.6) | 10/24 = 42% / -10.9 (5.6) |
| 20 | 180-240 | 47 | 30 | 39/47 = 83% | 88% | 15/47 = 32% | 30% | -1.4 (2.0) | -1.0 (1.3) | -0.1 (0.1) | +1.8 (6.4) | 365 | 32/47 = 68% / -1.9 (2.8) | 25/47 = 53% / -2.9 (3.9) |
| 20 | 120-180 | 30 | 28 | 21/30 = 70% | 88% | 9/30 = 30% | 28% | -4.1 (2.8) | -3.6 (2.1) | -2.1 (1.3) | +1.7 (7.7) | 58 | 14/30 = 47% / -7.7 (3.8) | 12/30 = 40% / -5.9 (4.5) |
| 20 | 60-120 | 14 | 18 | 8/14 = 57% | 82% | 1/14 = 7% | 18% | -4.6 (3.0) | -4.6 (2.7) | -3.3 (2.0) | -11.4 (6.4) | 24 | 6/14 = 43% / -5.1 (4.0) | 4/14 = 29% / -5.5 (4.8) |
| 20 | <60 | 2 (n<10, not reliable) | 34 | 0/2 = 0% | 89% | 0/2 = 0% | 34% | -33.5 (14.5) | -33.5 (14.5) | +0.0 (0.0) | -33.5 (14.5) | 2 | 0/2 = 0% / -33.5 (14.5) | 0/2 = 0% / -33.5 (14.5) |
| 30 | ALL | 83 | 21 | 54/83 = 65% | 84% | 12/83 = 14% | 21% | -4.2 (1.5) | -2.5 (1.2) | -1.8 (0.7) | -6.5 (3.8) | 42 | 40/83 = 48% / -5.2 (1.9) | 24/83 = 29% / -8.7 (2.3) |
| 30 | >240 | 8 (n<10, not reliable) | 24 | 6/8 = 75% | 85% | 2/8 = 25% | 24% | -1.4 (4.1) | +1.0 (1.0) | -0.8 (0.7) | +1.5 (16.7) | 290 | 3/8 = 38% / -11.2 (6.8) | 3/8 = 38% / -7.5 (8.5) |
| 30 | 180-240 | 30 | 24 | 21/30 = 70% | 86% | 7/30 = 23% | 24% | -4.9 (2.8) | -3.1 (2.4) | -2.1 (1.5) | -0.9 (7.5) | 39 | 17/30 = 57% / -4.6 (3.4) | 12/30 = 40% / -6.3 (4.3) |
| 30 | 120-180 | 21 | 22 | 12/21 = 57% | 85% | 1/21 = 5% | 22% | -7.7 (3.6) | -6.4 (3.0) | -3.4 (1.7) | -17.6 (5.1) | 19 | 8/21 = 38% / -9.3 (4.0) | 5/21 = 24% / -12.4 (4.7) |
| 30 | 60-120 | 16 | 14 | 9/16 = 56% | 78% | 1/16 = 6% | 14% | -1.8 (1.9) | -0.4 (1.2) | -0.4 (0.4) | -7.9 (5.9) | 68 | 6/16 = 38% / -3.0 (2.7) | 1/16 = 6% / -11.3 (3.0) |
| 30 | <60 | 8 (n<10, not reliable) | 16 | 6/8 = 75% | 80% | 1/8 = 12% | 16% | +0.5 (2.3) | +2.0 (0.0) | +0.0 (0.0) | -4.0 (12.2) | 677 | 6/8 = 75% / +5.0 (3.3) | 3/8 = 38% / -3.6 (7.6) |

#### reference (a): the side's opening bid at 20-40 s; fill model OPTIMISTIC

| D | time left at the fill | fills | mean price P | completed at pair <= 0.96 (observed q) | break-even q* at 0.96 | side wins (observed) | break-even win rate for HOLD | EV complete at 0.96 (se) | EV complete at 0.98 (se) | EV complete at 1.00 (se) | EV HOLD to settlement (se) | fills needed to tell the 0.96 EV from zero at 2 se | POST HOC: completed at <= 0.90 / EV (se) | POST HOC: completed at <= 0.80 / EV (se) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | ALL | 156 | 43 | 141/156 = 90% | 92% | 65/156 = 42% | 43% | +0.1 (1.0) | +0.4 (0.7) | -0.3 (0.3) | -1.5 (3.8) | 63986 | 114/156 = 73% / -3.2 (1.9) | 96/156 = 62% / -2.6 (2.5) |
| 10 | ALL | 143 | 38 | 119/143 = 83% | 90% | 52/143 = 36% | 38% | -1.4 (1.1) | -1.4 (1.0) | -1.3 (0.6) | -1.3 (3.8) | 386 | 91/143 = 64% / -6.1 (2.0) | 77/143 = 54% / -4.8 (2.4) |
| 15 | ALL | 131 | 33 | 112/131 = 85% | 89% | 41/131 = 31% | 33% | -0.5 (1.1) | -1.7 (1.0) | -1.0 (0.5) | -1.5 (3.8) | 3175 | 91/131 = 69% / -1.2 (1.7) | 66/131 = 50% / -4.6 (2.4) |
| 20 | ALL | 120 | 29 | 90/120 = 75% | 88% | 33/120 = 28% | 29% | -3.3 (1.3) | -2.4 (1.0) | -1.0 (0.5) | -1.3 (3.8) | 80 | 75/120 = 62% / -3.3 (1.8) | 53/120 = 44% / -5.5 (2.3) |
| 30 | ALL | 83 | 21 | 57/83 = 69% | 84% | 12/83 = 14% | 21% | -3.7 (1.5) | -2.3 (1.2) | -1.3 (0.7) | -6.5 (3.8) | 55 | 41/83 = 49% / -4.9 (1.9) | 26/83 = 31% / -7.9 (2.3) |

#### reference (b): 50c; fill model THROUGH

| D | time left at the fill | fills | mean price P | completed at pair <= 0.96 (observed q) | break-even q* at 0.96 | side wins (observed) | break-even win rate for HOLD | EV complete at 0.96 (se) | EV complete at 0.98 (se) | EV complete at 1.00 (se) | EV HOLD to settlement (se) | fills needed to tell the 0.96 EV from zero at 2 se | POST HOC: completed at <= 0.90 / EV (se) | POST HOC: completed at <= 0.80 / EV (se) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | ALL | 157 | 45 | 124/157 = 79% | 92% | 66/157 = 42% | 45% | -6.3 (1.6) | -6.1 (1.4) | -5.2 (1.1) | -3.0 (4.0) | 41 | 109/157 = 69% / -6.8 (2.0) | 94/157 = 60% / -6.1 (2.6) |
| 5 | >240 | 135 | 45 | 108/135 = 80% | 92% | 57/135 = 42% | 45% | -5.8 (1.7) | -6.0 (1.5) | -5.7 (1.3) | -2.8 (4.3) | 47 | 98/135 = 73% / -5.1 (2.1) | 85/135 = 63% / -4.1 (2.7) |
| 5 | 180-240 | 13 | 45 | 9/13 = 69% | 92% | 6/13 = 46% | 45% | -11.1 (6.5) | -5.2 (4.9) | +0.0 (0.0) | +1.2 (14.4) | 19 | 7/13 = 54% / -15.4 (7.9) | 6/13 = 46% / -15.0 (9.4) |
| 5 | 120-180 | 7 (n<10, not reliable) | 45 | 5/7 = 71% | 92% | 2/7 = 29% | 45% | -10.0 (9.0) | -11.4 (8.7) | -6.4 (6.4) | -16.4 (18.4) | 23 | 3/7 = 43% / -21.4 (11.1) | 2/7 = 29% / -26.4 (12.0) |
| 5 | 60-120 | 1 (n<10, not reliable) | 45 | 1/1 = 100% | 92% | 1/1 = 100% | 45% | +4.0 (0.0) | +2.0 (0.0) | +0.0 (0.0) | +55.0 (0.0) | 0 | 1/1 = 100% / +10.0 (0.0) | 1/1 = 100% / +20.0 (0.0) |
| 5 | <60 | 1 (n<10, not reliable) | 45 | 1/1 = 100% | 92% | 0/1 = 0% | 45% | +4.0 (0.0) | +2.0 (0.0) | +0.0 (0.0) | -45.0 (0.0) | 0 | 0/1 = 0% / -45.0 (0.0) | 0/1 = 0% / -45.0 (0.0) |
| 10 | ALL | 147 | 40 | 121/147 = 82% | 91% | 56/147 = 38% | 40% | -3.8 (1.4) | -4.9 (1.3) | -5.4 (1.1) | -1.9 (4.0) | 80 | 105/147 = 71% / -4.3 (1.9) | 81/147 = 55% / -6.9 (2.5) |
| 10 | >240 | 111 | 40 | 89/111 = 80% | 91% | 43/111 = 39% | 40% | -4.7 (1.7) | -5.6 (1.5) | -6.1 (1.4) | -1.3 (4.6) | 56 | 80/111 = 72% / -4.0 (2.1) | 63/111 = 57% / -5.9 (2.8) |
| 10 | 180-240 | 20 | 40 | 17/20 = 85% | 91% | 8/20 = 40% | 40% | -2.6 (3.6) | -4.3 (3.4) | -4.0 (2.8) | +0.0 (11.2) | 154 | 16/20 = 80% / +0.0 (4.6) | 12/20 = 60% / -4.0 (6.7) |
| 10 | 120-180 | 13 | 40 | 12/13 = 92% | 91% | 4/13 = 31% | 40% | +0.6 (3.4) | -1.2 (3.2) | -3.1 (3.1) | -9.2 (13.3) | 1573 | 7/13 = 54% / -13.1 (7.2) | 5/13 = 38% / -16.9 (8.4) |
| 10 | 60-120 | 2 (n<10, not reliable) | 40 | 2/2 = 100% | 91% | 1/2 = 50% | 40% | +4.0 (0.0) | +2.0 (0.0) | +0.0 (0.0) | +10.0 (50.0) | 0 | 2/2 = 100% / +10.0 (0.0) | 1/2 = 50% / -10.0 (30.0) |
| 10 | <60 | 1 (n<10, not reliable) | 40 | 1/1 = 100% | 91% | 0/1 = 0% | 40% | +4.0 (0.0) | +2.0 (0.0) | +0.0 (0.0) | -40.0 (0.0) | 0 | 0/1 = 0% / -40.0 (0.0) | 0/1 = 0% / -40.0 (0.0) |
| 15 | ALL | 138 | 35 | 111/138 = 80% | 90% | 47/138 = 34% | 35% | -3.6 (1.3) | -2.6 (1.0) | -2.5 (0.8) | -0.9 (4.0) | 74 | 98/138 = 71% / -3.0 (1.7) | 80/138 = 58% / -3.1 (2.3) |
| 15 | >240 | 90 | 35 | 70/90 = 78% | 90% | 31/90 = 34% | 35% | -4.7 (1.7) | -3.8 (1.4) | -3.5 (1.1) | -0.6 (5.0) | 49 | 63/90 = 70% / -3.5 (2.2) | 53/90 = 59% / -2.6 (2.9) |
| 15 | 180-240 | 27 | 35 | 23/27 = 85% | 90% | 10/27 = 37% | 35% | -1.8 (2.7) | +0.6 (1.4) | -1.3 (1.3) | +2.0 (9.5) | 253 | 21/27 = 78% / +0.0 (3.7) | 17/27 = 63% / -0.4 (5.2) |
| 15 | 120-180 | 16 | 35 | 13/16 = 81% | 90% | 4/16 = 25% | 35% | -3.3 (3.9) | -2.6 (3.2) | +0.0 (0.0) | -10.0 (11.2) | 91 | 9/16 = 56% / -9.7 (5.8) | 6/16 = 38% / -14.4 (6.9) |
| 15 | 60-120 | 4 (n<10, not reliable) | 35 | 4/4 = 100% | 90% | 2/4 = 50% | 35% | +4.0 (0.0) | +2.0 (0.0) | +0.0 (0.0) | +15.0 (28.9) | 0 | 4/4 = 100% / +10.0 (0.0) | 4/4 = 100% / +20.0 (0.0) |
| 15 | <60 | 1 (n<10, not reliable) | 35 | 1/1 = 100% | 90% | 0/1 = 0% | 35% | +4.0 (0.0) | +2.0 (0.0) | +0.0 (0.0) | -35.0 (0.0) | 0 | 1/1 = 100% / +10.0 (0.0) | 0/1 = 0% / -35.0 (0.0) |
| 20 | ALL | 123 | 30 | 99/123 = 80% | 88% | 32/123 = 26% | 30% | -2.6 (1.2) | -2.7 (1.0) | -2.9 (0.8) | -4.0 (4.0) | 106 | 78/123 = 63% / -4.6 (1.7) | 62/123 = 50% / -4.8 (2.3) |
| 20 | >240 | 68 | 30 | 56/68 = 82% | 88% | 19/68 = 28% | 30% | -2.0 (1.6) | -1.8 (1.3) | -2.2 (1.0) | -2.1 (5.5) | 171 | 44/68 = 65% / -4.1 (2.3) | 37/68 = 54% / -2.8 (3.0) |
| 20 | 180-240 | 26 | 30 | 21/26 = 81% | 88% | 8/26 = 31% | 30% | -2.5 (2.7) | -2.9 (2.3) | -4.6 (2.2) | +0.8 (9.2) | 116 | 17/26 = 65% / -3.8 (3.8) | 15/26 = 58% / -1.2 (4.9) |
| 20 | 120-180 | 20 | 30 | 14/20 = 70% | 88% | 2/20 = 10% | 30% | -6.2 (3.6) | -6.0 (3.2) | -3.0 (2.1) | -20.0 (6.9) | 27 | 11/20 = 55% / -8.0 (4.6) | 6/20 = 30% / -15.0 (5.3) |
| 20 | 60-120 | 7 (n<10, not reliable) | 30 | 7/7 = 100% | 88% | 3/7 = 43% | 30% | +4.0 (0.0) | +2.0 (0.0) | +0.0 (0.0) | +12.9 (20.2) | 0 | 5/7 = 71% / -1.4 (7.4) | 4/7 = 57% / -1.4 (10.1) |
| 20 | <60 | 2 (n<10, not reliable) | 30 | 1/2 = 50% | 88% | 0/2 = 0% | 30% | -13.0 (17.0) | -14.0 (16.0) | -15.0 (15.0) | -30.0 (0.0) | 14 | 1/2 = 50% / -10.0 (20.0) | 0/2 = 0% / -30.0 (0.0) |
| 30 | ALL | 108 | 20 | 84/108 = 78% | 83% | 17/108 = 16% | 20% | -1.3 (1.0) | -0.4 (0.7) | -0.6 (0.3) | -4.3 (3.5) | 227 | 61/108 = 56% / -3.1 (1.4) | 41/108 = 38% / -4.8 (1.9) |
| 30 | >240 | 30 | 20 | 24/30 = 80% | 83% | 8/30 = 27% | 20% | -0.8 (1.8) | -0.2 (1.2) | +0.0 (0.0) | +6.7 (8.2) | 596 | 18/30 = 60% / -2.0 (2.7) | 14/30 = 47% / -1.3 (3.7) |
| 30 | 180-240 | 35 | 20 | 29/35 = 83% | 83% | 5/35 = 14% | 20% | -0.1 (1.6) | +1.4 (0.6) | +0.0 (0.0) | -5.7 (6.0) | 25793 | 17/35 = 49% / -5.4 (2.6) | 13/35 = 37% / -5.1 (3.3) |
| 30 | 120-180 | 23 | 20 | 17/23 = 74% | 83% | 1/23 = 4% | 20% | -2.3 (2.2) | -2.8 (1.9) | -1.7 (1.2) | -15.7 (4.3) | 91 | 12/23 = 52% / -4.3 (3.2) | 7/23 = 30% / -7.8 (3.9) |
| 30 | 60-120 | 14 | 20 | 9/14 = 64% | 83% | 1/14 = 7% | 20% | -4.6 (3.2) | -1.1 (2.1) | +0.0 (0.0) | -12.9 (7.1) | 28 | 9/14 = 64% / -0.7 (4.0) | 3/14 = 21% / -11.4 (4.6) |
| 30 | <60 | 6 (n<10, not reliable) | 20 | 5/6 = 83% | 83% | 2/6 = 33% | 20% | +0.0 (4.0) | -1.7 (3.7) | -3.3 (3.3) | +13.3 (21.1) | n/a | 5/6 = 83% / +5.0 (5.0) | 4/6 = 67% / +6.7 (8.4) |

#### reference (b): 50c; fill model OPTIMISTIC

| D | time left at the fill | fills | mean price P | completed at pair <= 0.96 (observed q) | break-even q* at 0.96 | side wins (observed) | break-even win rate for HOLD | EV complete at 0.96 (se) | EV complete at 0.98 (se) | EV complete at 1.00 (se) | EV HOLD to settlement (se) | fills needed to tell the 0.96 EV from zero at 2 se | POST HOC: completed at <= 0.90 / EV (se) | POST HOC: completed at <= 0.80 / EV (se) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | ALL | 159 | 45 | 132/159 = 83% | 92% | 68/159 = 43% | 45% | -4.3 (1.5) | -4.8 (1.3) | -4.5 (1.1) | -2.2 (3.9) | 73 | 115/159 = 72% / -5.2 (2.0) | 98/159 = 62% / -4.9 (2.5) |
| 10 | ALL | 151 | 40 | 126/151 = 83% | 91% | 60/151 = 40% | 40% | -3.3 (1.3) | -4.1 (1.2) | -4.2 (1.0) | -0.3 (4.0) | 100 | 110/151 = 73% / -3.6 (1.8) | 86/151 = 57% / -5.8 (2.4) |
| 15 | ALL | 141 | 35 | 117/141 = 83% | 90% | 50/141 = 35% | 35% | -2.6 (1.2) | -1.4 (0.9) | -1.5 (0.6) | +0.5 (4.0) | 125 | 106/141 = 75% / -1.2 (1.6) | 85/141 = 60% / -1.8 (2.3) |
| 20 | ALL | 128 | 30 | 107/128 = 84% | 88% | 37/128 = 29% | 30% | -1.6 (1.1) | -1.2 (0.9) | -1.6 (0.6) | -1.1 (4.0) | 257 | 85/128 = 66% / -3.4 (1.7) | 69/128 = 54% / -3.0 (2.2) |
| 30 | ALL | 108 | 20 | 86/108 = 80% | 83% | 17/108 = 16% | 20% | -0.9 (0.9) | -0.2 (0.6) | -0.4 (0.3) | -4.3 (3.5) | 478 | 66/108 = 61% / -1.7 (1.4) | 44/108 = 41% / -3.7 (1.9) |

## 3. Oscillation census (UP mid, per second)

| alternating swings in the window | 0 (never moves that far) | 1 (one-way: moves and never retraces that far) | 2 | 3 | 4 or more | mean |
|---|---|---|---|---|---|---|
| >= 10c swings | 0/91 = 0% | 5/91 = 5% | 2/91 = 2% | 12/91 = 13% | 72/91 = 79% | 8.5 |
| >= 20c swings | 1/91 = 1% | 31/91 = 34% | 15/91 = 16% | 18/91 = 20% | 26/91 = 29% | 3.0 |

One-way share (0 or 1 swing): >= 10c 5/91 = 5%; >= 20c 32/91 = 35%. Oscillating (2 or more): >= 10c 86/91 = 95%; >= 20c 59/91 = 65%.

When the direction is decided = the last second the eventual loser's bid was >= 40c: quartiles 40 / 123 / 183 s into the window.

| decided by (s into the window) | 60 | 120 | 150 | 180 | 240 | 270 |
|---|---|---|---|---|---|---|
| windows | 30/91 = 33% | 45/91 = 49% | 54/91 = 59% | 67/91 = 74% | 85/91 = 93% | 89/91 = 98% |

## 4. Does the recorded night support the thesis? (DESCRIPTIVE / SIMULATED; one night; no live parity)

**Reversals are frequent. That part of the thesis holds.** 95% of windows have two or more alternating swings of 10c or more (mean 8.5 a window); 65% have two or more of 20c or more. After a side falls 5-20c below its opening bid, the other side becomes maker-reachable at a pair of 0.96 or better in 72-88% of cases, usually within 10 seconds (median 4-7 s), and at 0.90 or better in 60-70%. The add is lost outright (no completion even at 1.00 and the side loses) in only 1-8% of falls.

**They are not frequent enough to pay for the failures, at any depth or time measured.** A completed pair at 0.96 earns 4c; an uncompleted fall bought at 30-45c that loses costs 30-45c. Break-even therefore needs 88-92% completion at 0.96 (84% for a 30c fall); observed is 88% / 79% / 83% / 74% / 65% for falls of 5 / 10 / 15 / 20 / 30c. Put as a one-way share: the uncompleted share must stay under 8-12% (16% at 30c); observed is 12-35%.

| plan | EV per share bought on a fall, reference (a), THROUGH, all times | reading |
|---|---|---|
| complete at pair <= 0.96 | -1.2 (1.2) / -2.8 (1.3) / -1.7 (1.3) / -3.5 (1.4) / -4.2 (1.5) cents for falls of 5 / 10 / 15 / 20 / 30c | negative at every depth; 2 se or more below zero at 10, 20 and 30c |
| complete at pair <= 0.98, <= 1.00 | -0.8 to -2.9 | negative at every depth |
| hold to settlement | -1.9 / -2.4 / -4.4 / -1.8 / -6.5, se 3.8 | not distinguishable from zero; the side wins about as often as its price says (41% at 43c, 35% at 38c, 29% at 33c, 27% at 29c, 14% at 21c), slightly less |
| POST HOC: complete at <= 0.90 or <= 0.80 | -2.6 to -8.7 | waiting for a deeper reversal pays more per completion but completes less (48-70%, 29-61%); worse, not better |

- **Depth:** deeper falls are not better. Completion probability falls with depth (88% at 5c to 65% at 30c) faster than the price paid falls.
- **Time:** the least bad cells are falls with more than 240 s left: -0.9 (1.3) at 5c, -0.1 (1.7) at 15c, completion 84-88%. With 120-180 s left the EV is -6.0 (4.0) at 10c and -7.7 (3.6) at 30c, and the fallen side then wins 19% and 5% of the time in those two cells. No cell with 10 or more fills is positive by more than its se except one (15c fall, 60-120 s left, n = 10, +2.5 (1.5)), which is one cell among 25 in that table and not evidence.
- **Optimistic fills** (no queue ahead) move every number up by about 1c: the best cell is +0.1 (1.0) at 5c. Still not positive.
- **Reference (b), 50c,** is worse at shallow depth (-6.3 (1.6) at 5c) partly by construction: a side already trading under the level fills at once at a price above its market. Reference (a) is the cleaner measure.
- **Direction is decided late:** the eventual loser last traded at 40c or better at a median of 123 s into the window; in a quarter of windows after 183 s. A fall in the first two minutes says little about the outcome.

**Plainly:** on this night, buying the falling side with a fixed completion target or a hold-to-settlement plan had zero-to-negative expected value at every depth and time measured, about -1 to -4 cents per share. The market behaved close to a fair bet with a small cost for being filled when wrong. The favourable reversals in the owner's illustration do occur, often; what the night does not show is that they outweigh the one-way cases. This measures fixed, simple rules; it does not test selective sizing, and it says nothing about other nights.

**Sample size.** Per-fill outcomes are noisy: standard deviation about 15c under the 0.96 completion rule and about 47c for hold to settlement. To tell a true EV of +/-1c from zero at 2 se takes about 900 fills per depth under the completion rule (roughly 550-1,000 windows at the observed 0.9-1.7 fills per window per depth) and about 2,200 fills for a 2c edge under hold. The 91 windows can exclude an edge larger than roughly +1 to +2c per share under the completion rule; they cannot distinguish a small positive edge from a small negative one. Because events within a window are correlated, the real requirement is larger.

**Which existing parameters this informs (no change proposed here).**
- `risk_budget_usd`: each share bought on a fall has zero-to-negative modeled EV, so the budget is the price of the test, not an expected gain. Supports keeping it at 0.05.
- `clip_max_qty`: same reasoning; size does not improve the per-share EV.
- `min_remaining_s`: falls with under 180 s left complete less and win less. Supports keeping the cutoff; consistent with the rule study, where relaxing it added unmatched inventory.
- `max_depth_ticks` / `ladder_step`: deeper is not better per share, so nothing here argues for reaching further down the fall.
