# Why is accumulation small, and does scale fix it? (SIMULATED / MODELED; no live parity; analysis only)

Existing controller at `70146865`, no code, default or limit changed. Replay: the 91 recorded windows, full controller, approved core 0.50 a side and approved limits. Paths: C1, C2, D of `WALKTHROUGH.md` (49/51 start). Scripts `scaling_replay.py`, `scaling_tables.py`; pinned by `tests/test_l5_btc5m_ww_inventory_scaling.py`. **Nothing here is a fill or realized P&L.**

## 1. Which constraints prevent purchases

Method: on every step the planner evaluates one falling-side candidate per side. Intended quantity = `clip_max_qty` per candidate-step; not bought = intended minus the quantity admitted into an order, attributed to the rule that refused or reduced it. This counts opportunities per 5 s step, so the same missing purchase is counted on every step it stays refused; read the shares, not the absolute shares.

#### Replay, all 91 windows, default setting (budget 0), THROUGH (SIMULATED)

| rule | class | candidate-steps | quantity not bought (shares) | share of all not bought | share while the planner was free to act (core balanced, before the 150 s cutoff, two-sided book) |
|---|---|---|---|---|---|
| CUTOFF_OR_REMAINING_TIME | e | 1809 | 452.25 | 36.3% | - |
| CORE_NOT_BALANCED | e | 1054 | 263.50 | 21.2% | - |
| NOT_FALLEN | d | 1020 | 255.00 | 20.5% | 56.5% |
| FLOOR | c | 891 | 150.29 | 12.1% | 33.3% |
| BOOK_UNREADABLE | e | 312 | 78.00 | 6.3% | - |
| SLOTS | e | 172 | 43.00 | 3.5% | 9.5% |
| PRICE_INVALID | d | 11 | 2.75 | 0.2% | 0.6% |

| class | share of all quantity not bought | share while the planner was free to act |
|---|---|---|
| (a) capital limits: per-side 1.20, exposure 2.00, window / daily / campaign loss | 0.0% | 0.0% |
| (b) unmatched exposure limit 0.40 | 0.0% | 0.0% |
| (c) locked-profit restrictions: FLOOR on the matched lock (retain, budget), EXTEND_PROFIT_GUARD | 12.1% | 33.3% |
| (d) price admission: NOT_FALLEN (max_depth_ticks 4, ladder_step 3, pair ceiling 0.96), PRICE_INVALID | 20.7% | 57.1% |
| (e) execution rules: min_remaining_s 150 / cutoff, 2 live-order slots, max_adds, core not yet balanced, one-sided book | 67.2% | 9.5% |

Intended 1340.50 shares (candidate-steps x clip_max_qty), admitted into an order 95.71 (7.1%).

#### Replay, held-out half (last 46 windows), default setting, THROUGH

| rule | class | candidate-steps | quantity not bought (shares) | share of all not bought | share while the planner was free to act (core balanced, before the 150 s cutoff, two-sided book) |
|---|---|---|---|---|---|
| CUTOFF_OR_REMAINING_TIME | e | 1038 | 259.50 | 37.5% | - |
| NOT_FALLEN | d | 603 | 150.75 | 21.8% | 57.1% |
| CORE_NOT_BALANCED | e | 535 | 133.75 | 19.3% | - |
| FLOOR | c | 534 | 92.41 | 13.4% | 35.0% |
| BOOK_UNREADABLE | e | 138 | 34.50 | 5.0% | - |
| SLOTS | e | 80 | 20.00 | 2.9% | 7.6% |
| PRICE_INVALID | d | 4 | 1.00 | 0.1% | 0.4% |

| class | share of all quantity not bought | share while the planner was free to act |
|---|---|---|
| (a) capital limits: per-side 1.20, exposure 2.00, window / daily / campaign loss | 0.0% | 0.0% |
| (b) unmatched exposure limit 0.40 | 0.0% | 0.0% |
| (c) locked-profit restrictions: FLOOR on the matched lock (retain, budget), EXTEND_PROFIT_GUARD | 13.4% | 35.0% |
| (d) price admission: NOT_FALLEN (max_depth_ticks 4, ladder_step 3, pair ceiling 0.96), PRICE_INVALID | 21.9% | 57.4% |
| (e) execution rules: min_remaining_s 150 / cutoff, 2 live-order slots, max_adds, core not yet balanced, one-sided book | 64.7% | 7.6% |

Intended 740.50 shares (candidate-steps x clip_max_qty), admitted into an order 48.59 (6.6%).

#### Path C1, default setting (MODELED)

| rule | class | candidate-steps | quantity not bought (shares) | share of all not bought | share while the planner was free to act (core balanced, before the 150 s cutoff, two-sided book) |
|---|---|---|---|---|---|
| CUTOFF_OR_REMAINING_TIME | e | 46 | 11.50 | 57.1% | - |
| NOT_FALLEN | d | 21 | 5.25 | 26.1% | 60.8% |
| FLOOR | c | 14 | 2.38 | 11.8% | 27.6% |
| SLOTS | e | 4 | 1.00 | 5.0% | 11.6% |

| class | share of all quantity not bought | share while the planner was free to act |
|---|---|---|
| (a) capital limits: per-side 1.20, exposure 2.00, window / daily / campaign loss | 0.0% | 0.0% |
| (b) unmatched exposure limit 0.40 | 0.0% | 0.0% |
| (c) locked-profit restrictions: FLOOR on the matched lock (retain, budget), EXTEND_PROFIT_GUARD | 11.8% | 27.6% |
| (d) price admission: NOT_FALLEN (max_depth_ticks 4, ladder_step 3, pair ceiling 0.96), PRICE_INVALID | 26.1% | 60.8% |
| (e) execution rules: min_remaining_s 150 / cutoff, 2 live-order slots, max_adds, core not yet balanced, one-sided book | 62.1% | 11.6% |

Intended 21.25 shares (candidate-steps x clip_max_qty), admitted into an order 1.12 (5.3%).

#### Path C2, default setting (MODELED)

| rule | class | candidate-steps | quantity not bought (shares) | share of all not bought | share while the planner was free to act (core balanced, before the 150 s cutoff, two-sided book) |
|---|---|---|---|---|---|
| CUTOFF_OR_REMAINING_TIME | e | 23 | 5.75 | 42.6% | - |
| FLOOR | c | 19 | 4.24 | 31.4% | 54.8% |
| NOT_FALLEN | d | 10 | 2.50 | 18.5% | 32.3% |
| SLOTS | e | 4 | 1.00 | 7.4% | 12.9% |

| class | share of all quantity not bought | share while the planner was free to act |
|---|---|---|
| (a) capital limits: per-side 1.20, exposure 2.00, window / daily / campaign loss | 0.0% | 0.0% |
| (b) unmatched exposure limit 0.40 | 0.0% | 0.0% |
| (c) locked-profit restrictions: FLOOR on the matched lock (retain, budget), EXTEND_PROFIT_GUARD | 31.4% | 54.8% |
| (d) price admission: NOT_FALLEN (max_depth_ticks 4, ladder_step 3, pair ceiling 0.96), PRICE_INVALID | 18.5% | 32.3% |
| (e) execution rules: min_remaining_s 150 / cutoff, 2 live-order slots, max_adds, core not yet balanced, one-sided book | 50.0% | 12.9% |

Intended 14.00 shares (candidate-steps x clip_max_qty), admitted into an order 0.51 (3.6%).

#### Path D, default setting (MODELED)

| rule | class | candidate-steps | quantity not bought (shares) | share of all not bought | share while the planner was free to act (core balanced, before the 150 s cutoff, two-sided book) |
|---|---|---|---|---|---|
| CUTOFF_OR_REMAINING_TIME | e | 23 | 5.75 | 41.2% | - |
| SLOTS | e | 17 | 4.25 | 30.5% | 51.9% |
| NOT_FALLEN | d | 10 | 2.50 | 17.9% | 30.5% |
| FLOOR | c | 8 | 1.44 | 10.3% | 17.6% |

| class | share of all quantity not bought | share while the planner was free to act |
|---|---|---|
| (a) capital limits: per-side 1.20, exposure 2.00, window / daily / campaign loss | 0.0% | 0.0% |
| (b) unmatched exposure limit 0.40 | 0.0% | 0.0% |
| (c) locked-profit restrictions: FLOOR on the matched lock (retain, budget), EXTEND_PROFIT_GUARD | 10.3% | 17.6% |
| (d) price admission: NOT_FALLEN (max_depth_ticks 4, ladder_step 3, pair ceiling 0.96), PRICE_INVALID | 17.9% | 30.5% |
| (e) execution rules: min_remaining_s 150 / cutoff, 2 live-order slots, max_adds, core not yet balanced, one-sided book | 71.7% | 51.9% |

Intended 14.50 shares (candidate-steps x clip_max_qty), admitted into an order 0.56 (3.9%).

Window level (replay, 91 windows, THROUGH): opened 71; core balanced (planner can act) 57; never opened 20 (band / no opening fill); one-legged core 14. `LIMIT:*` (capital or unmatched) refusals at the default setting: 0.

## 2. Risk budgets at the approved core 0.50 (real controller, approved limits)

Budgets are dollars per window the planner may give back below the matched lock. All three are inside the planner's bound (0.40 = the unmatched limit). The approved limits are unchanged and still enforced.

#### Replay, 91 windows, THROUGH fill model (SIMULATED)

| setting | incremental qty / core qty (all windows) | median window ratio (balanced cores) | windows >= 0.25x / >= 1.00x (of balanced) | add orders sent / filled | max cost outstanding (limit 2.00) | max per-side cost (1.20) | max unmatched cost (0.40) | worst case at any step after the core balanced | worst settled window | losing windows | matched P&L | residual P&L | GROSS payout received | total cost | **NET /91 (se)** | NET vs opening-only (se) | same, held-out half |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opening only (no accumulation) | 0.00 / 64.00 = 0.000x | 0.00x | 0 / 0 (of 57) | 0 / 0 | 0.47 | 0.28 | 0.28 | +0.025 | -0.285 | 14 | +1.510 | -3.490 | $28.50 | $30.48 | **-1.980 (0.945)** | +0.000 (0.000) | +0.000 |
| budget 0, default (clip 0.25, 6 adds) | 4.72 / 64.00 = 0.074x | 0.00x | 3 / 0 (of 57) | 483 / 37 | 0.77 | 0.51 | 0.28 | +0.000 | -0.285 | 14 | +1.806 | -3.694 | $30.64 | $32.53 | **-1.889 (0.955)** | +0.091 (0.087) | +0.073 |
| budget 0, clip 0.50, 20 adds | 4.22 / 64.00 = 0.066x | 0.00x | 2 / 0 (of 57) | 486 / 36 | 0.65 | 0.40 | 0.28 | +0.000 | -0.285 | 14 | +1.794 | -3.694 | $30.39 | $32.29 | **-1.900 (0.954)** | +0.080 (0.085) | +0.073 |
| budget 0.05, clip 0.50, 20 adds | 14.09 / 64.00 = 0.220x | 0.00x | 27 / 3 (of 57) | 457 / 31 | 1.12 | 0.77 | 0.28 | -0.050 | -0.285 | 18 | +2.386 | -3.995 | $34.88 | $36.47 | **-1.609 (1.002)** | +0.371 (0.261) | +0.307 |
| budget 0.15, clip 0.50, 20 adds | 25.72 / 64.00 = 0.402x | 0.00x | 26 / 12 (of 57) | 454 / 31 | 1.43 | 0.87 | 0.28 | -0.150 | -0.285 | 21 | +2.819 | -4.855 | $39.60 | $41.61 | **-2.037 (1.048)** | -0.057 (0.461) | +0.153 |
| budget 0.40, clip 0.50, 20 adds | 31.41 / 64.00 = 0.491x | 0.50x | 30 / 22 (of 57) | 433 / 35 | 1.60 | 0.97 | 0.28 | -0.245 | -0.285 | 21 | +3.081 | -4.900 | $42.41 | $44.20 | **-1.819 (1.086)** | +0.161 (0.517) | +0.295 |

#### Replay, 91 windows, QUEUE fill model (SIMULATED)

| setting | incremental qty / core qty (all windows) | median window ratio (balanced cores) | windows >= 0.25x / >= 1.00x (of balanced) | add orders sent / filled | max cost outstanding (limit 2.00) | max per-side cost (1.20) | max unmatched cost (0.40) | worst case at any step after the core balanced | worst settled window | losing windows | matched P&L | residual P&L | GROSS payout received | total cost | **NET /91 (se)** | NET vs opening-only (se) | same, held-out half |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opening only (no accumulation) | 0.00 / 64.50 = 0.000x | 0.00x | 0 / 0 (of 58) | 0 / 0 | 0.47 | 0.28 | 0.28 | +0.025 | -0.285 | 13 | +1.535 | -3.275 | $29.00 | $30.74 | **-1.740 (0.924)** | +0.000 (0.000) | +0.000 |
| budget 0, default (clip 0.25, 6 adds) | 4.82 / 64.50 = 0.075x | 0.00x | 3 / 0 (of 58) | 521 / 37 | 0.76 | 0.50 | 0.28 | +0.000 | -0.285 | 13 | +1.830 | -3.462 | $31.20 | $32.83 | **-1.631 (0.934)** | +0.109 (0.086) | +0.073 |
| budget 0, clip 0.50, 20 adds | 4.32 / 64.50 = 0.067x | 0.00x | 2 / 0 (of 58) | 524 / 36 | 0.65 | 0.40 | 0.28 | +0.000 | -0.285 | 13 | +1.810 | -3.462 | $30.95 | $32.60 | **-1.651 (0.932)** | +0.089 (0.083) | +0.073 |
| budget 0.05, clip 0.50, 20 adds | 14.15 / 64.50 = 0.219x | 0.00x | 27 / 3 (of 58) | 496 / 31 | 1.11 | 0.75 | 0.28 | -0.050 | -0.285 | 17 | +2.365 | -3.705 | $35.56 | $36.89 | **-1.340 (0.980)** | +0.400 (0.257) | +0.299 |
| budget 0.15, clip 0.50, 20 adds | 26.26 / 64.50 = 0.407x | 0.00x | 25 / 14 (of 58) | 495 / 32 | 1.43 | 0.93 | 0.28 | -0.150 | -0.285 | 22 | +2.729 | -4.747 | $40.26 | $42.25 | **-2.018 (1.020)** | -0.278 (0.468) | -0.063 |
| budget 0.40, clip 0.50, 20 adds | 32.10 / 64.50 = 0.498x | 0.50x | 29 / 21 (of 58) | 474 / 36 | 1.60 | 0.97 | 0.28 | -0.245 | -0.285 | 22 | +2.994 | -4.840 | $43.10 | $44.91 | **-1.846 (1.058)** | -0.106 (0.528) | +0.044 |

#### Paths C1 (one reversal), C2 (no reversal), D (three reversals), approved core 0.50 (MODELED)

| path | setting | incremental / core | milestone 1.00x | rule that stops further adds (largest quantity not bought while free to act) | max cost outstanding | max per-side cost | max unmatched cost | worst case after the core balanced | GROSS payout if UP / if DOWN | total cost | NET if UP / if DOWN | settles | **NET result** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C1 | opening only (no accumulation) | 0.00 / 1.00 = 0.00x | no | n/a (no planner) | 0.47 | 0.24 | 0.00 | +0.0250 | $0.50 / $0.50 | $0.4750 | +0.0250 / +0.0250 | UP | **+0.0250** |
| C1 | budget 0, default (clip 0.25, 6 adds) | 0.18 / 1.00 = 0.18x | no | NOT_FALLEN (class d) | 0.59 | 0.33 | 0.04 | +0.0000 | $0.59 / $0.59 | $0.5584 | +0.0316 / +0.0316 | UP | **+0.0316** |
| C1 | budget 0, clip 0.50, 20 adds | 0.18 / 1.00 = 0.18x | no | NOT_FALLEN (class d) | 0.59 | 0.33 | 0.04 | +0.0000 | $0.59 / $0.59 | $0.5584 | +0.0316 / +0.0316 | UP | **+0.0316** |
| C1 | budget 0.05, clip 0.50, 20 adds | 0.54 / 1.00 = 0.54x | no | NOT_FALLEN (class d) | 0.82 | 0.51 | 0.11 | -0.0479 | $0.77 / $0.77 | $0.7344 | +0.0356 / +0.0356 | UP | **+0.0356** |
| C1 | budget 0.15, clip 0.50, 20 adds | 1.35 / 1.00 = 1.35x | reached and passed | NOT_FALLEN (class d) | 1.29 | 0.78 | 0.20 | -0.1475 | $1.00 / $1.35 | $1.1475 | -0.1475 / +0.2025 | UP | **-0.1475** |
| C1 | budget 0.40, clip 0.50, 20 adds | 1.50 / 1.00 = 1.50x | reached and passed | NOT_FALLEN (class d) | 1.44 | 0.86 | 0.29 | -0.2300 | $1.00 / $1.50 | $1.2300 | -0.2300 / +0.2700 | UP | **-0.2300** |
| C2 | opening only (no accumulation) | 0.00 / 1.00 = 0.00x | no | n/a (no planner) | 0.47 | 0.24 | 0.00 | +0.0250 | $0.50 / $0.50 | $0.4750 | +0.0250 / +0.0250 | DOWN | **+0.0250** |
| C2 | budget 0, default (clip 0.25, 6 adds) | 0.09 / 1.00 = 0.09x | no | FLOOR (class c) | 0.56 | 0.30 | 0.04 | +0.0000 | $0.59 / $0.50 | $0.4993 | +0.0907 / +0.0007 | DOWN | **+0.0007** |
| C2 | budget 0, clip 0.50, 20 adds | 0.09 / 1.00 = 0.09x | no | FLOOR (class c) | 0.56 | 0.30 | 0.04 | +0.0000 | $0.59 / $0.50 | $0.4993 | +0.0907 / +0.0007 | DOWN | **+0.0007** |
| C2 | budget 0.05, clip 0.50, 20 adds | 0.27 / 1.00 = 0.27x | no | SLOTS (class e) | 0.73 | 0.43 | 0.11 | -0.0479 | $0.77 / $0.50 | $0.5479 | +0.2221 / -0.0479 | DOWN | **-0.0479** |
| C2 | budget 0.15, clip 0.50, 20 adds | 0.50 / 1.00 = 0.50x | no | SLOTS (class e) | 0.95 | 0.58 | 0.18 | -0.1100 | $1.00 / $0.50 | $0.6100 | +0.3900 / -0.1100 | DOWN | **-0.1100** |
| C2 | budget 0.40, clip 0.50, 20 adds | 0.50 / 1.00 = 0.50x | no | SLOTS (class e) | 0.95 | 0.58 | 0.18 | -0.1100 | $1.00 / $0.50 | $0.6100 | +0.3900 / -0.1100 | DOWN | **-0.1100** |
| D | opening only (no accumulation) | 0.00 / 1.00 = 0.00x | no | n/a (no planner) | 0.47 | 0.24 | 0.00 | +0.0250 | $0.50 / $0.50 | $0.4750 | +0.0250 / +0.0250 | UP | **+0.0250** |
| D | budget 0, default (clip 0.25, 6 adds) | 0.53 / 1.00 = 0.53x | no | SLOTS (class e) | 0.75 | 0.39 | 0.04 | +0.0000 | $0.75 / $0.78 | $0.7303 | +0.0197 / +0.0497 | UP | **+0.0197** |
| D | budget 0, clip 0.50, 20 adds | 0.53 / 1.00 = 0.53x | no | SLOTS (class e) | 0.75 | 0.39 | 0.04 | +0.0000 | $0.75 / $0.78 | $0.7303 | +0.0197 / +0.0497 | UP | **+0.0197** |
| D | budget 0.05, clip 0.50, 20 adds | 1.62 / 1.00 = 1.62x | reached and passed | SLOTS (class e) | 1.30 | 0.72 | 0.11 | -0.0498 | $1.26 / $1.36 | $1.2548 | +0.0052 / +0.1052 | UP | **+0.0052** |
| D | budget 0.15, clip 0.50, 20 adds | 3.06 / 1.00 = 3.06x | reached and passed | NOT_FALLEN (class d) | 1.94 | 1.17 | 0.22 | -0.1477 | $1.91 / $2.15 | $1.9436 | -0.0336 / +0.2064 | UP | **-0.0336** |
| D | budget 0.40, clip 0.50, 20 adds | 3.12 / 1.00 = 3.12x | reached and passed | NOT_FALLEN (class d) | 1.97 | 1.15 | 0.26 | -0.1900 | $2.00 / $2.12 | $1.9740 | +0.0260 / +0.1460 | UP | **+0.0260** |

## 3. Core 0.5, 1, 2 and 5 contracts a side (HYPOTHETICAL limits, NOT APPROVED; MODELED by scaling)

**How the larger cores are modeled.** They are not run through the executor: the approved limit package and the parameter bounds (`open_qty` <= 2.00, `clip_max_qty` <= 0.50, `risk_budget_usd` <= 0.40) do not admit them without code or limit changes, which are out of scope. The controller is homogeneous in quantity: multiply the core, the clip, the risk budget and every dollar limit by k and every order quantity, cost and payoff is multiplied by k; prices, timing and refusals are unchanged. The pinned test verifies this on the planner (`WWI.plan`) for k = 2, 4, 10 on a grid of states. Three things do NOT scale and are stated instead: the 0.01 venue minimum / cent quantity grid (helps slightly at larger size), recorded book depth and queue position (hurts at larger size; flagged below), and taker-fee cent rounding. So each row below is the core-0.50 result times k.

The hypothetical limits are the smallest values (rounded up to 0.05) that cover what that run actually used: per-side = max per-side cost, exposure = max cost outstanding, unmatched and window loss = the largest unmatched cost / worst-case loss at any step (opening one-leg included).

#### Replay x k, THROUGH (SIMULATED x scale; se scales with k)

| core a side | setting (budget in $ per window, HYPOTHETICAL) | incremental / core | median window ratio | windows >= 1.00x | HYPOTHETICAL per-side limit (approved 1.20) | HYPOTHETICAL exposure limit (2.00) | HYPOTHETICAL unmatched limit (0.40) | HYPOTHETICAL window-loss limit (0.50) | worst case after the core balanced | worst settled window | GROSS payout received | total cost | **NET /91 (se)** | NET vs opening-only at the same core (se) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.5 | opening only | 0.000x | 0.00x | 0 | 0.30 | 0.50 | 0.30 | 0.30 | +0.025 | -0.285 | $28.50 | $30.48 | **-1.980 (0.945)** | +0.000 (0.000) |
| 0.5 | budget 0 (default clip 0.25, 6 adds) | 0.074x | 0.00x | 0 | 0.55 | 0.80 | 0.30 | 0.30 | +0.000 | -0.285 | $30.64 | $32.53 | **-1.889 (0.955)** | +0.091 (0.087) |
| 0.5 | budget 0 (clip 0.50, 20 adds) | 0.066x | 0.00x | 0 | 0.45 | 0.65 | 0.30 | 0.30 | +0.000 | -0.285 | $30.39 | $32.29 | **-1.900 (0.954)** | +0.080 (0.085) |
| 0.5 | budget 0.05 -> $0.05 | 0.220x | 0.00x | 3 | 0.80 | 1.15 | 0.30 | 0.30 | -0.050 | -0.285 | $34.88 | $36.47 | **-1.609 (1.002)** | +0.371 (0.261) |
| 0.5 | budget 0.15 -> $0.15 | 0.402x | 0.00x | 12 | 0.90 | 1.45 | 0.30 | 0.30 | -0.150 | -0.285 | $39.60 | $41.61 | **-2.037 (1.048)** | -0.057 (0.461) |
| 0.5 | budget 0.40 -> $0.40 | 0.491x | 0.50x | 22 | 1.00 | 1.65 | 0.30 | 0.30 | -0.245 | -0.285 | $42.41 | $44.20 | **-1.819 (1.086)** | +0.161 (0.517) |
| 1 | opening only | 0.000x | 0.00x | 0 | 0.60 | 0.95 | 0.60 EXCEEDS | 0.60 EXCEEDS | +0.050 | -0.570 | $57.00 | $60.96 | **-3.960 (1.891)** | +0.000 (0.000) |
| 1 | budget 0 (default clip 0.25, 6 adds) | 0.074x | 0.00x | 0 | 1.05 | 1.55 | 0.60 EXCEEDS | 0.60 EXCEEDS | +0.000 | -0.570 | $61.28 | $65.05 | **-3.778 (1.909)** | +0.182 (0.174) |
| 1 | budget 0 (clip 0.50, 20 adds) | 0.066x | 0.00x | 0 | 0.85 | 1.30 | 0.60 EXCEEDS | 0.60 EXCEEDS | +0.000 | -0.570 | $60.78 | $64.57 | **-3.800 (1.908)** | +0.160 (0.171) |
| 1 | budget 0.05 -> $0.10 | 0.220x | 0.00x | 3 | 1.55 EXCEEDS | 2.25 EXCEEDS | 0.60 EXCEEDS | 0.60 EXCEEDS | -0.100 | -0.570 | $69.76 | $72.95 | **-3.219 (2.003)** | +0.741 (0.521) |
| 1 | budget 0.15 -> $0.30 | 0.402x | 0.00x | 12 | 1.75 EXCEEDS | 2.90 EXCEEDS | 0.60 EXCEEDS | 0.60 EXCEEDS | -0.300 | -0.570 | $79.20 | $83.21 | **-4.073 (2.096)** | -0.113 (0.923) |
| 1 | budget 0.40 -> $0.80 | 0.491x | 0.50x | 22 | 1.95 EXCEEDS | 3.25 EXCEEDS | 0.60 EXCEEDS | 0.60 EXCEEDS | -0.490 | -0.570 | $84.82 | $88.39 | **-3.637 (2.172)** | +0.323 (1.033) |
| 2 | opening only | 0.000x | 0.00x | 0 | 1.15 | 1.90 | 1.15 EXCEEDS | 1.15 EXCEEDS | +0.100 | -1.140 | $114.00 | $121.92 | **-7.920 (3.782)** | +0.000 (0.000) |
| 2 | budget 0 (default clip 0.25, 6 adds) | 0.074x | 0.00x | 0 | 2.05 EXCEEDS | 3.10 EXCEEDS | 1.15 EXCEEDS | 1.15 EXCEEDS | +0.000 | -1.140 | $122.56 | $130.10 | **-7.555 (3.819)** | +0.365 (0.347) |
| 2 | budget 0 (clip 0.50, 20 adds) | 0.066x | 0.00x | 0 | 1.65 EXCEEDS | 2.60 EXCEEDS | 1.15 EXCEEDS | 1.15 EXCEEDS | +0.000 | -1.140 | $121.56 | $129.15 | **-7.600 (3.816)** | +0.320 (0.341) |
| 2 | budget 0.05 -> $0.20 | 0.220x | 0.00x | 3 | 3.10 EXCEEDS | 4.50 EXCEEDS | 1.15 EXCEEDS | 1.15 EXCEEDS | -0.200 | -1.140 | $139.52 | $145.90 | **-6.438 (4.006)** | +1.482 (1.042) |
| 2 | budget 0.15 -> $0.60 | 0.402x | 0.00x | 12 | 3.50 EXCEEDS | 5.75 EXCEEDS | 1.15 EXCEEDS | 1.15 EXCEEDS | -0.600 | -1.140 | $158.40 | $166.43 | **-8.146 (4.192)** | -0.226 (1.846) |
| 2 | budget 0.40 -> $1.60 | 0.491x | 0.50x | 22 | 3.90 EXCEEDS | 6.45 EXCEEDS | 1.15 EXCEEDS | 1.15 EXCEEDS | -0.980 | -1.140 | $169.64 | $176.78 | **-7.275 (4.343)** | +0.645 (2.066) |
| 5 | opening only | 0.000x | 0.00x | 0 | 2.85 EXCEEDS | 4.75 EXCEEDS | 2.85 EXCEEDS | 2.85 EXCEEDS | +0.250 | -2.850 | $285.00 | $304.80 | **-19.800 (9.454)** | +0.000 (0.000) |
| 5 | budget 0 (default clip 0.25, 6 adds) | 0.074x | 0.00x | 0 | 5.10 EXCEEDS | 7.70 EXCEEDS | 2.85 EXCEEDS | 2.85 EXCEEDS | +0.000 | -2.850 | $306.40 | $325.25 | **-18.888 (9.546)** | +0.912 (0.868) |
| 5 | budget 0 (clip 0.50, 20 adds) | 0.066x | 0.00x | 0 | 4.05 EXCEEDS | 6.50 EXCEEDS | 2.85 EXCEEDS | 2.85 EXCEEDS | +0.000 | -2.850 | $303.90 | $322.86 | **-18.999 (9.539)** | +0.801 (0.853) |
| 5 | budget 0.05 -> $0.50 | 0.220x | 0.00x | 3 | 7.75 EXCEEDS | 11.25 EXCEEDS | 2.85 EXCEEDS | 2.85 EXCEEDS | -0.500 | -2.850 | $348.80 | $364.75 | **-16.094 (10.015)** | +3.706 (2.606) |
| 5 | budget 0.15 -> $1.50 | 0.402x | 0.00x | 12 | 8.70 EXCEEDS | 14.30 EXCEEDS | 2.85 EXCEEDS | 2.85 EXCEEDS | -1.500 | -2.850 | $396.00 | $416.07 | **-20.366 (10.479)** | -0.566 (4.614) |
| 5 | budget 0.40 -> $4.00 | 0.491x | 0.50x | 22 | 9.70 EXCEEDS | 16.05 EXCEEDS | 2.85 EXCEEDS | 2.85 EXCEEDS | -2.450 | -2.850 | $424.10 | $441.95 | **-18.187 (10.859)** | +1.613 (5.165) |

#### Path D x k (MODELED x scale): does it reach the milestone and continue?

| core a side | setting | budget $ (HYPOTHETICAL) | incremental / core | milestone 1.00x | max cost outstanding = exposure needed | max per-side cost | worst case after the core balanced | NET if the window settles UP / DOWN | same path with no reversal (C2): NET |
|---|---|---|---|---|---|---|---|---|---|
| 0.5 | budget 0 (default clip 0.25, 6 adds) | 0.00 | 0.53x | no | 0.75 | 0.39 | +0.000 | +0.020 / +0.050 | +0.0007 |
| 0.5 | budget 0 (clip 0.50, 20 adds) | 0.00 | 0.53x | no | 0.75 | 0.39 | +0.000 | +0.020 / +0.050 | +0.0007 |
| 0.5 | budget 0.05 | 0.05 | 1.62x | reached and passed | 1.30 | 0.72 | -0.050 | +0.005 / +0.105 | -0.0479 |
| 0.5 | budget 0.15 | 0.15 | 3.06x | reached and passed | 1.94 | 1.17 | -0.148 | -0.034 / +0.206 | -0.1100 |
| 0.5 | budget 0.40 | 0.40 | 3.12x | reached and passed | 1.97 | 1.15 | -0.190 | +0.026 / +0.146 | -0.1100 |
| 1 | budget 0 (default clip 0.25, 6 adds) | 0.00 | 0.53x | no | 1.49 | 0.79 | +0.000 | +0.039 / +0.099 | +0.0014 |
| 1 | budget 0 (clip 0.50, 20 adds) | 0.00 | 0.53x | no | 1.49 | 0.79 | +0.000 | +0.039 / +0.099 | +0.0014 |
| 1 | budget 0.05 | 0.10 | 1.62x | reached and passed | 2.61 EXCEEDS 2.00 | 1.43 EXCEEDS 1.20 | -0.100 | +0.010 / +0.210 | -0.0958 |
| 1 | budget 0.15 | 0.30 | 3.06x | reached and passed | 3.89 EXCEEDS 2.00 | 2.33 EXCEEDS 1.20 | -0.295 | -0.067 / +0.413 | -0.2200 |
| 1 | budget 0.40 | 0.80 | 3.12x | reached and passed | 3.95 EXCEEDS 2.00 | 2.30 EXCEEDS 1.20 | -0.380 | +0.052 / +0.292 | -0.2200 |
| 2 | budget 0 (default clip 0.25, 6 adds) | 0.00 | 0.53x | no | 2.98 EXCEEDS 2.00 | 1.57 EXCEEDS 1.20 | +0.000 | +0.079 / +0.199 | +0.0028 |
| 2 | budget 0 (clip 0.50, 20 adds) | 0.00 | 0.53x | no | 2.98 EXCEEDS 2.00 | 1.57 EXCEEDS 1.20 | +0.000 | +0.079 / +0.199 | +0.0028 |
| 2 | budget 0.05 | 0.20 | 1.62x | reached and passed | 5.22 EXCEEDS 2.00 | 2.86 EXCEEDS 1.20 | -0.199 | +0.021 / +0.421 | -0.1916 |
| 2 | budget 0.15 | 0.60 | 3.06x | reached and passed | 7.77 EXCEEDS 2.00 | 4.66 EXCEEDS 1.20 | -0.591 | -0.134 / +0.826 | -0.4400 |
| 2 | budget 0.40 | 1.60 | 3.12x | reached and passed | 7.90 EXCEEDS 2.00 | 4.61 EXCEEDS 1.20 | -0.760 | +0.104 / +0.584 | -0.4400 |
| 5 | budget 0 (default clip 0.25, 6 adds) | 0.00 | 0.53x | no | 7.45 EXCEEDS 2.00 | 3.94 EXCEEDS 1.20 | +0.000 | +0.197 / +0.497 | +0.0070 |
| 5 | budget 0 (clip 0.50, 20 adds) | 0.00 | 0.53x | no | 7.45 EXCEEDS 2.00 | 3.94 EXCEEDS 1.20 | +0.000 | +0.197 / +0.497 | +0.0070 |
| 5 | budget 0.05 | 0.50 | 1.62x | reached and passed | 13.04 EXCEEDS 2.00 | 7.16 EXCEEDS 1.20 | -0.498 | +0.052 / +1.052 | -0.4790 |
| 5 | budget 0.15 | 1.50 | 3.06x | reached and passed | 19.44 EXCEEDS 2.00 | 11.65 EXCEEDS 1.20 | -1.477 | -0.336 / +2.064 | -1.1000 |
| 5 | budget 0.40 | 4.00 | 3.12x | reached and passed | 19.74 EXCEEDS 2.00 | 11.51 EXCEEDS 1.20 | -1.900 | +0.260 / +1.460 | -1.1000 |

#### Book-depth realism (recorded UP book at placement; all orders of the budget-0.40 replay arm, THROUGH)

| core a side | orders | order larger than the smaller top-of-book size | order larger than 10% of the smaller 5-level depth | order larger than the smaller 5-level depth |
|---|---|---|---|---|
| 0.5 | 795 | 25 (3.1%) | 0 (0.0%) | 0 (0.0%) |
| 1 | 795 | 28 (3.5%) | 0 (0.0%) | 0 (0.0%) |
| 2 | 795 | 52 (6.5%) | 0 (0.0%) | 0 (0.0%) |
| 5 | 795 | 70 (8.8%) | 0 (0.0%) | 0 (0.0%) |

These are resting maker bids, so depth does not block placement; a larger order needs more volume to trade through its price to fill completely, which the fill models (full fill on a trade-through) do not capture. The larger the core, the more optimistic the replay.

## 4. Conclusion: what 'meaningful accumulation' needs (MODELED; HYPOTHETICAL limits, NOT APPROVED)

Definitions. **A (path):** incremental quantity >= 1.00x the core on the three-reversal path D. **B (replay):** the median balanced-core window buys incremental quantity >= 25% of its core. Smallest tested setting that meets A: `budget 0.05`. Smallest that meets B: `budget 0.40`. Budget 0 meets neither at any core size.

| core a side | definition | risk budget needed ($/window) | exposure needed (approved 2.00) | per-side needed (1.20) | unmatched needed (0.40) | window-loss needed (0.50) | worst case at any step after the core balanced | worst settled window (replay) | path D NET (settles UP) | no-reversal path C2 NET | replay NET /91 (se) | opening-only at the same core | difference (se), THROUGH | difference (se), QUEUE |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0.5 | A: path D >= 1.00x | 0.05 | 1.30 | 0.77 | 0.28 | 0.28 | -0.050 | -0.285 | +0.0052 | -0.0479 | -1.609 (1.002) | -1.980 | +0.371 (0.261) | +0.400 (0.257) |
| 0.5 | B: replay median >= 0.25x | 0.40 | 1.97 | 1.15 | 0.28 | 0.40 | -0.245 | -0.285 | +0.0260 | -0.1100 | -1.819 (1.086) | -1.980 | +0.161 (0.517) | -0.106 (0.528) |
| 1 | A: path D >= 1.00x | 0.10 | 2.61 EXCEEDS | 1.54 EXCEEDS | 0.57 EXCEEDS | 0.57 EXCEEDS | -0.100 | -0.570 | +0.0104 | -0.0958 | -3.219 (2.003) | -3.960 | +0.741 (0.521) | +0.800 (0.515) |
| 1 | B: replay median >= 0.25x | 0.80 | 3.95 EXCEEDS | 2.30 EXCEEDS | 0.57 EXCEEDS | 0.80 EXCEEDS | -0.490 | -0.570 | +0.0520 | -0.2200 | -3.637 (2.172) | -3.960 | +0.323 (1.033) | -0.212 (1.056) |
| 2 | A: path D >= 1.00x | 0.20 | 5.22 EXCEEDS | 3.09 EXCEEDS | 1.14 EXCEEDS | 1.14 EXCEEDS | -0.200 | -1.140 | +0.0208 | -0.1916 | -6.438 (4.006) | -7.920 | +1.482 (1.042) | +1.600 (1.029) |
| 2 | B: replay median >= 0.25x | 1.60 | 7.90 EXCEEDS | 4.61 EXCEEDS | 1.14 EXCEEDS | 1.60 EXCEEDS | -0.980 | -1.140 | +0.1040 | -0.4400 | -7.275 (4.343) | -7.920 | +0.645 (2.066) | -0.423 (2.113) |
| 5 | A: path D >= 1.00x | 0.50 | 13.04 EXCEEDS | 7.72 EXCEEDS | 2.85 EXCEEDS | 2.85 EXCEEDS | -0.500 | -2.850 | +0.0520 | -0.4790 | -16.094 (10.015) | -19.800 | +3.706 (2.606) | +4.000 (2.573) |
| 5 | B: replay median >= 0.25x | 4.00 | 19.74 EXCEEDS | 11.51 EXCEEDS | 2.85 EXCEEDS | 4.00 EXCEEDS | -2.450 | -2.850 | +0.2600 | -1.1000 | -18.187 (10.859) | -19.800 | +1.613 (5.165) | -1.058 (5.282) |

Needed limits are the larger of the replay maximum and the path-D maximum at that setting, times core/0.50, unrounded. Window-loss needed = the larger of the worst step, the worst settled window and the budget.

**Direct answers (all MODELED / SIMULATED, no live parity):**

1. **Which class binds.** Not the testing budget. Capital limits (a) and the unmatched limit (b) refused or reduced **0** candidate-steps across all 6 settings x 2 fill models x 91 windows, budget 0.40 included. At the default setting, by step count most missing quantity is execution/time rules (e) 67.2% (inside the last 150 s, core not yet balanced, one-sided book); while the planner is free to act it is price admission (d) 57.1% (price has not fallen 3 ticks below the last fill / within 4 ticks) then the locked-profit FLOOR (c) 33.3%, slots (e) 9.5%. When the price has fallen and time remains, the FLOOR is what sizes the add down to 0.03-0.10 shares: that is the controller's own logic (worst case never below the matched lock at budget 0).
2. **Does scale alone fix it? No.** At budget 0 the room for an add is the matched lock, which is proportional to the core, so add quantity / core is the same at every core size (pinned test: 0.185 per add at k = 1, 2, 4, 10; replay 0.074x and path D 0.53x at every core). A 5-contract core buys 10x the shares and 10x the dollars of the same 7% ratio, and needs limits the approved package does not have (section 3).
3. **Only a risk budget changes the ratio.** Budget 0.05 per 0.50 core lifts the replay ratio from 0.074x to 0.220x and path D from 0.53x to 1.62x, inside every approved limit at the 0.50 core. Definition B needs budget 0.40 per 0.50 core.
4. **What the budget costs with no reversal.** Path C2 (no reversal): budget 0 +0.0007, budget 0.05 -0.0479, budget 0.15 -0.1100, budget 0.40 -0.1100 per 0.50 core, against opening-only +0.0250. The budget is spent in full at 0.05 whenever the falling side keeps falling; at larger budgets this path stops at -0.11 on slots and time, not on the budget; losing windows in the replay rise from 14 (opening only) to 18 / 21 / 21.
5. **Profitability.** No setting is distinguishable from opening-only: every difference above is within about 1.6 standard errors (best: budget 0.05), budget 0.15 is negative in both fill models, budget 0.40 changes sign between them, and every arm including opening-only is net negative over the 91 windows (the loss is one-legged cores, which the planner does not touch). More accumulation here buys more gross payout and more variance, not demonstrated net profit.
6. **Not verified.** Cores above 0.50 were not executed by the controller (scaled results only); fill models have no live parity and overstate fills more as size grows; no live or venue data beyond the 91 recorded windows was used.
