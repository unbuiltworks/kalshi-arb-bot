# BTC5m: queue position of our maker fills (STEP-LEVEL PROXY; markouts are not P&L)

fills in file 1129; classified 1110 (placement step found by order id); placements 2416; windows 130. Fill-time book: median 0.0 s after the fill.

## Fill-time class (did our level empty?) — ALL days

| class | fills | contracts | markout60 c/share | 90% CI | n/windows | settled c/share | 90% CI | n/windows |
|---|---|---|---|---|---|---|---|---|
| EMPTIED | 578 | 28.69 | -5.31 | [-6.57, -4.07] | 578/128 | -3.34 | [-6.00, -0.82] | 578/128 |
| SURVIVED | 103 | 6.08 | -0.43 | [-3.23, +2.36] | 103/56 | -2.10 | [-8.37, +4.41] | 103/56 |
| THROUGH | 429 | 21.08 | +5.40 | [+3.64, +7.08] | 429/113 | +3.57 | [-0.12, +7.33] | 429/113 |

## Fill-time class (did our level empty?) — 4 Dec

| class | fills | contracts | markout60 c/share | 90% CI | n/windows | settled c/share | 90% CI | n/windows |
|---|---|---|---|---|---|---|---|---|
| EMPTIED | 271 | 12.20 | -4.95 | [-7.13, -2.92] | 271/64 | -3.83 | [-8.19, +0.10] | 271/64 |
| SURVIVED | 42 | 2.15 | +1.98 | [-2.72, +7.51] | 42/25 | -6.51 | [-18.56, +7.00] | 42/25 |
| THROUGH | 219 | 10.48 | +5.67 | [+3.59, +7.75] | 219/54 | +5.14 | [+0.37, +9.59] | 219/54 |

## Fill-time class (did our level empty?) — 5 Dec

| class | fills | contracts | markout60 c/share | 90% CI | n/windows | settled c/share | 90% CI | n/windows |
|---|---|---|---|---|---|---|---|---|
| EMPTIED | 219 | 10.33 | -4.33 | [-6.55, -2.36] | 219/47 | -3.50 | [-8.18, +0.84] | 219/47 |
| SURVIVED | 27 | 1.75 | -3.67 | [-6.87, -0.30] | 27/20 | -2.12 | [-11.87, +7.92] | 27/20 |
| THROUGH | 154 | 6.87 | +5.39 | [+2.33, +8.38] | 154/43 | +3.56 | [-3.55, +10.68] | 154/43 |

## Placement class (queue ahead / our size) — ALL days

| class | fills | contracts | markout60 c/share | 90% CI | n/windows | settled c/share | 90% CI | n/windows |
|---|---|---|---|---|---|---|---|---|
| BEHIND | 168 | 8.57 | -0.88 | [-4.45, +2.56] | 168/78 | -3.57 | [-11.01, +3.41] | 168/78 |
| IMPROVE | 48 | 1.46 | -3.36 | [-9.62, +3.38] | 48/29 | -7.86 | [-17.68, +3.62] | 48/29 |
| TOUCH ahead 50-500x | 91 | 5.35 | +2.04 | [-2.26, +6.41] | 91/59 | +5.15 | [-3.15, +14.03] | 91/59 |
| TOUCH ahead<=50x | 36 | 1.87 | -9.13 | [-15.31, -2.19] | 36/27 | -1.42 | [-16.07, +14.61] | 36/27 |
| TOUCH ahead>500x | 767 | 38.60 | -0.58 | [-1.80, +0.57] | 767/128 | -0.42 | [-2.69, +1.94] | 767/128 |

## Placement class (queue ahead / our size) — 4 Dec

| class | fills | contracts | markout60 c/share | 90% CI | n/windows | settled c/share | 90% CI | n/windows |
|---|---|---|---|---|---|---|---|---|
| BEHIND | 91 | 4.69 | +0.83 | [-4.18, +5.78] | 91/43 | +5.31 | [-3.91, +13.97] | 91/43 |
| IMPROVE | 27 | 0.86 | -5.20 | [-13.95, +3.37] | 27/14 | -10.66 | [-23.61, +5.45] | 27/14 |
| TOUCH ahead 50-500x | 37 | 2.02 | +2.44 | [-3.25, +7.97] | 37/25 | +12.66 | [-0.93, +26.14] | 37/25 |
| TOUCH ahead<=50x | 16 | 0.68 | -5.52 | [-16.87, +5.05] | 16/13 | +11.06 | [-8.88, +35.73] | 16/13 |
| TOUCH ahead>500x | 361 | 16.58 | +0.16 | [-1.50, +1.82] | 361/64 | -3.36 | [-7.01, +0.33] | 361/64 |

## Placement class (queue ahead / our size) — 5 Dec

| class | fills | contracts | markout60 c/share | 90% CI | n/windows | settled c/share | 90% CI | n/windows |
|---|---|---|---|---|---|---|---|---|
| BEHIND | 71 | 3.52 | -2.00 | [-6.82, +2.95] | 71/32 | -15.12 | [-26.10, -3.65] | 71/32 |
| IMPROVE | 21 | 0.60 | -0.72 | [-8.80, +9.30] | 21/15 | -3.85 | [-15.67, +13.13] | 21/15 |
| TOUCH ahead 50-500x | 24 | 1.22 | -5.47 | [-13.66, +2.77] | 24/20 | -7.92 | [-21.52, +5.47] | 24/20 |
| TOUCH ahead<=50x | 10 | 0.43 | -8.64 | [-15.10, +0.12] | 10/8 | -18.26 | [-36.48, -1.31] | 10/8 |
| TOUCH ahead>500x | 274 | 13.18 | +0.28 | [-1.41, +1.92] | 274/47 | +4.38 | [+0.51, +8.44] | 274/47 |

## P(fill) per placed order, by placement class

| class | placed | filled | P(fill) | 4 Dec | 5 Dec |
|---|---|---|---|---|---|
| BEHIND | 296 | 168 | 0.568 | 0.583 (156) | 0.550 (129) |
| IMPROVE | 50 | 48 | 0.960 | 0.931 (29) | 1.000 (21) |
| TOUCH ahead 50-500x | 213 | 91 | 0.427 | 0.381 (97) | 0.522 (46) |
| TOUCH ahead<=50x | 89 | 36 | 0.404 | 0.432 (37) | 0.385 (26) |
| TOUCH ahead>500x | 1768 | 771 | 0.436 | 0.458 (793) | 0.458 (603) |

## Does a placement-time observable predict the good class? (train 4 Dec, test 5 Dec)

- 2026-12-04: TOUCH fills 414; AUC(smaller queue ahead -> level NOT emptied) = 0.469
- 2026-12-05: TOUCH fills 308; AUC(smaller queue ahead -> level NOT emptied) = 0.488
- 2026-12-04: fill-time class separates markout60: not-emptied +5.22 c (n 261) vs emptied -6.30 c (n 271)
- 2026-12-05: fill-time class separates markout60: not-emptied +4.05 c (n 181) vs emptied -4.90 c (n 219)

| placement class | 4 Dec settled c/share (n) | 5 Dec settled c/share (n) | 4 Dec mo60 | 5 Dec mo60 |
|---|---|---|---|---|
| BEHIND | +5.31 (91) | -15.12 (71) | +0.83 (91) | -2.00 (71) |
| IMPROVE | -10.66 (27) | -3.85 (21) | -5.20 (27) | -0.72 (21) |
| TOUCH ahead 50-500x | +12.66 (37) | -7.92 (24) | +2.44 (37) | -5.47 (24) |
| TOUCH ahead<=50x | +11.06 (16) | -18.26 (10) | -5.52 (16) | -8.64 (10) |
| TOUCH ahead>500x | -3.36 (361) | +4.38 (274) | +0.16 (361) | +0.28 (274) |

