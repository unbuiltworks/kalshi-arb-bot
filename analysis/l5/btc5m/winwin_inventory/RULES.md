# The 0.05 candidate, and what the three add rules are worth (SIMULATED / MODELED; no live parity; analysis only)

Existing controller, no code, default or limit changed; every variant is an existing `L5_BTC5M_WW_INVENTORY_PARAMS` key. Core 0.50 a side, approved limits (per-side 1.20, exposure 2.00, unmatched 0.40, window loss 0.50). Replay: the 91 recorded windows, two fill models; held-out = last 46. Paths: C1, C2, D of `WALKTHROUGH.md`. se = window bootstrap of the paired per-window difference. Scripts `rules_replay.py`, `rules_tables.py`; pinned by `tests/test_l5_btc5m_ww_inventory_rules.py`. Replay rows: 4004, errors 0. **Nothing here is a fill or realized P&L.**

**Pre-registration.** The bases, the variants (ladder_step 2, 1; max_depth_ticks 8, 16, 30; min_remaining_s 90, 60, 30; all three together) and the primary measure (paired net vs the base, H1/H2 split) were fixed in the docstring of `rules_replay.py` before any result was produced. No variant was added or dropped afterwards.

## A. Bounded validation candidate

(i) default: `L5_BTC5M_WW_INVENTORY=ON`, `L5_BTC5M_WW_INVENTORY_PARAMS={}`

(ii) candidate: `L5_BTC5M_WW_INVENTORY=ON`, `L5_BTC5M_WW_INVENTORY_PARAMS={"risk_budget_usd": "0.05"}`

Also run: `{"risk_budget_usd": "0.05", "clip_max_qty": "0.50", "max_adds": 20}` (the scaling-study arm).

#### Replay, all 91 windows, THROUGH fill model (SIMULATED)

| setting | add orders sent / filled | add qty filled | reversal purchases filled (qty) | incremental / core | adds left unmatched at settlement: qty (windows) | add completion rate | residual P&L of balanced cores | matched P&L | residual P&L (all) | **NET (se)** | vs default, paired (se) | vs opening-only (se) | losing windows | worst window | worst window vs default | worst step after core balanced |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opening only | 0 / 0 | 0.00 | 0.00 | 0.00 / 64.00 = 0.000x | 0.00 (0) | n/a | +0.000 | +1.510 | -3.490 | **-1.980 (0.945)** | -0.091 (0.087) | +0.000 (0.000) | 14 | -0.285 | -0.045 | +0.025 |
| (i) default `{}` | 483 / 37 | 2.59 | 2.13 | 4.72 / 64.00 = 0.074x | 0.46 (7) | 82% | -0.204 | +1.806 | -3.694 | **-1.889 (0.955)** | +0.000 (0.000) | +0.091 (0.087) | 14 | -0.285 | +0.000 | +0.000 |
| (ii) candidate, budget 0.05, clip 0.25, 6 adds | 442 / 34 | 7.26 | 5.78 | 13.04 / 64.00 = 0.204x | 1.48 (8) | 80% | -0.610 | +2.309 | -4.100 | **-1.791 (0.987)** | +0.098 (0.176) | +0.189 (0.245) | 20 | -0.285 | -0.066 | -0.050 |
| budget 0.05, clip 0.50, 20 adds | 457 / 31 | 7.71 | 6.38 | 14.09 / 64.00 = 0.220x | 1.33 (6) | 83% | -0.505 | +2.386 | -3.995 | **-1.609 (1.002)** | +0.279 (0.196) | +0.371 (0.261) | 18 | -0.285 | -0.065 | -0.050 |

#### Replay, held-out last 46 windows, THROUGH fill model (SIMULATED)

| setting | add orders sent / filled | add qty filled | reversal purchases filled (qty) | incremental / core | adds left unmatched at settlement: qty (windows) | add completion rate | residual P&L of balanced cores | matched P&L | residual P&L (all) | **NET (se)** | vs default, paired (se) | vs opening-only (se) | losing windows | worst window | worst window vs default | worst step after core balanced |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opening only | 0 / 0 | 0.00 | 0.00 | 0.00 / 34.00 = 0.000x | 0.00 (0) | n/a | +0.000 | +0.795 | -1.980 | **-1.185 (0.685)** | -0.073 (0.040) | +0.000 (0.000) | 8 | -0.285 | -0.019 | +0.025 |
| (i) default `{}` | 278 / 19 | 1.08 | 1.00 | 2.08 / 34.00 = 0.061x | 0.08 (3) | 93% | -0.030 | +0.897 | -2.010 | **-1.112 (0.690)** | +0.000 (0.000) | +0.073 (0.040) | 8 | -0.285 | +0.000 | +0.000 |
| (ii) candidate, budget 0.05, clip 0.25, 6 adds | 251 / 18 | 3.64 | 3.16 | 6.80 / 34.00 = 0.200x | 0.48 (4) | 87% | -0.217 | +1.146 | -2.197 | **-1.051 (0.705)** | +0.062 (0.108) | +0.134 (0.135) | 10 | -0.285 | -0.066 | -0.050 |
| budget 0.05, clip 0.50, 20 adds | 257 / 17 | 3.71 | 3.48 | 7.19 / 34.00 = 0.211x | 0.23 (3) | 94% | -0.112 | +1.214 | -2.092 | **-0.878 (0.720)** | +0.235 (0.122) | +0.307 (0.151) | 9 | -0.285 | -0.048 | -0.050 |

#### Replay, all 91 windows, QUEUE fill model (SIMULATED)

| setting | add orders sent / filled | add qty filled | reversal purchases filled (qty) | incremental / core | adds left unmatched at settlement: qty (windows) | add completion rate | residual P&L of balanced cores | matched P&L | residual P&L (all) | **NET (se)** | vs default, paired (se) | vs opening-only (se) | losing windows | worst window | worst window vs default | worst step after core balanced |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opening only | 0 / 0 | 0.00 | 0.00 | 0.00 / 64.50 = 0.000x | 0.00 (0) | n/a | +0.000 | +1.535 | -3.275 | **-1.740 (0.924)** | -0.109 (0.086) | +0.000 (0.000) | 13 | -0.285 | -0.045 | +0.025 |
| (i) default `{}` | 521 / 37 | 2.63 | 2.19 | 4.82 / 64.50 = 0.075x | 0.44 (8) | 83% | -0.187 | +1.830 | -3.462 | **-1.631 (0.934)** | +0.000 (0.000) | +0.109 (0.086) | 13 | -0.285 | +0.000 | +0.000 |
| (ii) candidate, budget 0.05, clip 0.25, 6 adds | 483 / 34 | 7.31 | 5.91 | 13.22 / 64.50 = 0.205x | 1.40 (10) | 81% | -0.586 | +2.285 | -3.861 | **-1.576 (0.963)** | +0.055 (0.170) | +0.164 (0.244) | 19 | -0.285 | -0.066 | -0.050 |
| budget 0.05, clip 0.50, 20 adds | 496 / 31 | 7.59 | 6.56 | 14.15 / 64.50 = 0.219x | 1.03 (8) | 86% | -0.430 | +2.365 | -3.705 | **-1.340 (0.980)** | +0.291 (0.186) | +0.400 (0.257) | 17 | -0.285 | -0.053 | -0.050 |

#### Replay, held-out last 46 windows, QUEUE fill model (SIMULATED)

| setting | add orders sent / filled | add qty filled | reversal purchases filled (qty) | incremental / core | adds left unmatched at settlement: qty (windows) | add completion rate | residual P&L of balanced cores | matched P&L | residual P&L (all) | **NET (se)** | vs default, paired (se) | vs opening-only (se) | losing windows | worst window | worst window vs default | worst step after core balanced |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| opening only | 0 / 0 | 0.00 | 0.00 | 0.00 / 34.00 = 0.000x | 0.00 (0) | n/a | +0.000 | +0.795 | -1.980 | **-1.185 (0.685)** | -0.073 (0.040) | +0.000 (0.000) | 8 | -0.285 | -0.019 | +0.025 |
| (i) default `{}` | 279 / 19 | 1.08 | 1.00 | 2.08 / 34.00 = 0.061x | 0.08 (3) | 93% | -0.030 | +0.897 | -2.010 | **-1.112 (0.690)** | +0.000 (0.000) | +0.073 (0.040) | 8 | -0.285 | +0.000 | +0.000 |
| (ii) candidate, budget 0.05, clip 0.25, 6 adds | 256 / 18 | 3.64 | 3.16 | 6.80 / 34.00 = 0.200x | 0.48 (4) | 87% | -0.217 | +1.138 | -2.197 | **-1.059 (0.705)** | +0.053 (0.107) | +0.126 (0.134) | 10 | -0.285 | -0.066 | -0.050 |
| budget 0.05, clip 0.50, 20 adds | 262 / 17 | 3.71 | 3.48 | 7.19 / 34.00 = 0.211x | 0.23 (3) | 94% | -0.112 | +1.206 | -2.092 | **-0.886 (0.719)** | +0.226 (0.121) | +0.299 (0.151) | 9 | -0.285 | -0.048 | -0.050 |

#### Limits at every step and the loss the candidate can add (replay, both fill models, 91 windows; filled inventory plus every resting order filled adversely)

| setting | fill model | max per-side cost (limit 1.20) | max cost outstanding (2.00) | max unmatched cost (0.40) | worst case at any step incl. the opening (window loss 0.50) | worst case at any step after the core balanced | all four limits hold | worst single window vs default (settled) | worst 24 consecutive windows vs default (settled) | reservation violations |
|---|---|---|---|---|---|---|---|---|---|---|
| default | THROUGH | 0.51 | 0.77 | 0.28 | -0.285 | +0.000 | yes | +0.000 | +0.000 | 0 |
| default | QUEUE | 0.50 | 0.76 | 0.28 | -0.285 | +0.000 | yes | +0.000 | +0.000 | 0 |
| candidate 0.05 (clip 0.25, 6 adds) | THROUGH | 0.56 | 0.95 | 0.28 | -0.285 | -0.050 | yes | -0.066 | -0.110 | 0 |
| candidate 0.05 (clip 0.25, 6 adds) | QUEUE | 0.56 | 0.95 | 0.28 | -0.285 | -0.050 | yes | -0.066 | -0.129 | 0 |
| 0.05, clip 0.50, 20 adds | THROUGH | 0.77 | 1.12 | 0.28 | -0.285 | -0.050 | yes | -0.065 | -0.085 | 0 |
| 0.05, clip 0.50, 20 adds | QUEUE | 0.75 | 1.11 | 0.28 | -0.285 | -0.050 | yes | -0.053 | -0.081 | 0 |

#### Paths at the candidate setting (MODELED), stage by stage

##### Path C1, candidate `{"risk_budget_usd": "0.05"}`

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-40 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.47)) is 5 ticks under the bid 0.50 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.46)) is 5 ticks under the bid 0.49 > max_depth_ticks 4 |
| 30/70 (40-60 s) | FALLING-SIDE ADD: UP 0.27 x 0.25 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.0425 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.66)) is 24 ticks under the bid 0.69 > max_depth_ticks 4<br>UP add at clip_max_qty 0.25 (floor -0.050000, room 0.0750) |
| 20/80 (60-80 s) | REVERSAL PURCHASE (completion): DOWN 0.71 x 0.13 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.67 x 0.12 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.27 x 0.25 | 0.75 / 0.50 | 0.4033 / 0.4800 | 0.50 / 0.0583 | 0.25 UP / 0.1008 | 0.2075 / -0.0425 | -0.0425 | 0.25 / 1.00 = 0.25x | UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.17 would take the worst case below the retained lock |
| 10/90 (80-100 s) | none | none | 0.75 / 0.50 | 0.4033 / 0.4800 | 0.50 / 0.0583 | 0.25 UP / 0.1008 | 0.2075 / -0.0425 | -0.0425 | 0.25 / 1.00 = 0.25x | UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.07 would take the worst case below the retained lock |
| 40/60 (reversal) (100-125 s) | FALLING-SIDE ADD: UP 0.37 x 0.22 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.71 x 0.13<br>REVERSAL PURCHASE (completion): DOWN 0.67 x 0.12 | 0.75 / 0.75 | 0.4033 / 0.5503 | 0.75 / 0.0348 | 0.00 / 0.0000 | 0.0348 / 0.0348 | -0.0466 | 0.50 / 1.00 = 0.50x | DOWN add refused NOT_FALLEN: add price 0.52 (= min(bid - 2, side cost key 0.5503 - 3 ticks, pair cap 0.56)) is 7 ticks under the bid 0.59 > max_depth_ticks 4<br>UP add sized by FLOOR: floor -0.050000, room above it 0.0848 / price 0.37 x clip_frac 1 = 0.22 shares |
| 70/30 (125-300 s) | FALLING-SIDE ADD: DOWN 0.26 x 0.25 maker (MH_WW_ADD) | none | 0.75 / 0.75 | 0.4033 / 0.5503 | 0.75 / 0.0348 | 0.00 / 0.0000 | 0.0348 / 0.0348 | 0.0348 | 0.50 / 1.00 = 0.50x | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>DOWN add at clip_max_qty 0.25 (floor -0.050000, room 0.0848)<br>UP add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>UP add refused NOT_FALLEN: add price 0.37 (= min(bid - 2, side cost key 0.4033 - 3 ticks, pair cap 0.67)) is 33 ticks under the bid 0.70 > max_depth_ticks 4 |

Settles UP (MODELED): **0.0348**. Orders sent: 7, post-only: 7, taker: 0, taker fees 0.0000.

##### Path C2, candidate `{"risk_budget_usd": "0.05"}`

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-40 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.47)) is 5 ticks under the bid 0.50 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.46)) is 5 ticks under the bid 0.49 > max_depth_ticks 4 |
| 30/70 (40-60 s) | FALLING-SIDE ADD: UP 0.27 x 0.25 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.0425 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.66)) is 24 ticks under the bid 0.69 > max_depth_ticks 4<br>UP add at clip_max_qty 0.25 (floor -0.050000, room 0.0750) |
| 20/80 (60-80 s) | REVERSAL PURCHASE (completion): DOWN 0.71 x 0.13 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.67 x 0.12 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.27 x 0.25 | 0.75 / 0.50 | 0.4033 / 0.4800 | 0.50 / 0.0583 | 0.25 UP / 0.1008 | 0.2075 / -0.0425 | -0.0425 | 0.25 / 1.00 = 0.25x | UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.17 would take the worst case below the retained lock |
| 10/90 (no reversal, to the close) (80-300 s) | none | none | 0.75 / 0.50 | 0.4033 / 0.4800 | 0.50 / 0.0583 | 0.25 UP / 0.1008 | 0.2075 / -0.0425 | -0.0425 | 0.25 / 1.00 = 0.25x | UP add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.07 would take the worst case below the retained lock |

Settles DOWN (MODELED): **-0.0425**. Orders sent: 5, post-only: 5, taker: 0, taker fees 0.0000.

##### Path D, candidate `{"risk_budget_usd": "0.05"}`

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-30 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.47)) is 5 ticks under the bid 0.50 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.46)) is 5 ticks under the bid 0.49 > max_depth_ticks 4 |
| 37/63 (30-40 s) | FALLING-SIDE ADD: UP 0.34 x 0.22 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.0498 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.59)) is 17 ticks under the bid 0.62 > max_depth_ticks 4<br>UP add sized by FLOOR: floor -0.050000, room above it 0.0750 / price 0.34 x clip_frac 1 = 0.22 shares |
| 30/70 (40-50 s) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.11 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.11 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.34 x 0.22 | 0.72 / 0.50 | 0.4303 / 0.4800 | 0.50 / 0.0449 | 0.22 UP / 0.0947 | 0.1702 / -0.0498 | -0.0498 | 0.22 / 1.00 = 0.22x | UP add refused FLOOR: floor -0.050000, room above it 0.0002 / price 0.27 = 0.00 shares < venue minimum 0.01 |
| 49/51 (reversal 1) (50-60 s) | FALLING-SIDE ADD: DOWN 0.47 x 0.17 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.11<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.11 | 0.72 / 0.72 | 0.4303 / 0.5228 | 0.72 / 0.0338 | 0.00 / 0.0000 | 0.0338 / 0.0338 | -0.0461 | 0.44 / 1.00 = 0.44x | DOWN add sized by FLOOR: floor -0.050000, room above it 0.0838 / price 0.47 x clip_frac 1 = 0.17 shares<br>UP add refused NOT_FALLEN: add price 0.40 (= min(bid - 2, side cost key 0.4303 - 3 ticks, pair cap 0.46)) is 9 ticks under the bid 0.49 > max_depth_ticks 4 |
| 61/39 (60-70 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.09 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.08 maker (MH_RUNG) | FALLING-SIDE ADD: DOWN 0.47 x 0.17 | 0.72 / 0.89 | 0.4303 / 0.5127 | 0.72 / 0.0411 | 0.17 DOWN / 0.0872 | -0.0461 / 0.1239 | -0.0461 | 0.61 / 1.00 = 0.61x | DOWN add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.35 would take the worst case below the retained lock |
| 68/32 (70-80 s) | none | none | 0.72 / 0.89 | 0.4303 / 0.5127 | 0.72 / 0.0411 | 0.17 DOWN / 0.0872 | -0.0461 / 0.1239 | -0.0461 | 0.61 / 1.00 = 0.61x | DOWN add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.28 would take the worst case below the retained lock |
| 49/51 (reversal 2) (80-90 s) | REVERSAL PURCHASE (completion): UP 0.49 x 0.04 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.04 maker (MH_RUNG) | REVERSAL PURCHASE (completion): UP 0.51 x 0.09 | 0.81 / 0.89 | 0.4391 / 0.5127 | 0.81 / 0.0390 | 0.08 DOWN / 0.0410 | -0.0020 / 0.0780 | -0.0020 | 0.70 / 1.00 = 0.70x | DOWN add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.47)) is 6 ticks under the bid 0.50 > max_depth_ticks 4 |
| 37/63 (90-100 s) | FALLING-SIDE ADD: UP 0.34 x 0.25 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): UP 0.49 x 0.04<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.04 | 0.89 / 0.89 | 0.4428 / 0.5127 | 0.89 / 0.0396 | 0.00 / 0.0000 | 0.0396 / 0.0396 | -0.0454 | 0.78 / 1.00 = 0.78x | DOWN add refused NOT_FALLEN: add price 0.48 (= min(bid - 2, side cost key 0.5127 - 3 ticks, pair cap 0.59)) is 14 ticks under the bid 0.62 > max_depth_ticks 4<br>UP add at clip_max_qty 0.25 (floor -0.050000, room 0.0896) |
| 30/70 (100-110 s) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.13 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.12 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.34 x 0.25 | 1.14 / 0.89 | 0.4203 / 0.5127 | 0.89 / 0.0597 | 0.25 UP / 0.1051 | 0.2046 / -0.0454 | -0.0454 | 1.03 / 1.00 = 1.03x **MILESTONE REACHED** | UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.27 would take the worst case below the retained lock |
| 49/51 (reversal 3) (110-120 s) | FALLING-SIDE ADD: DOWN 0.47 x 0.21 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.13<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.12 | 1.14 / 1.14 | 0.4203 / 0.5364 | 1.14 / 0.0494 | 0.00 / 0.0000 | 0.0494 / 0.0494 | -0.0493 | 1.28 / 1.00 = 1.28x **BEYOND MILESTONE** | DOWN add sized by FLOOR: floor -0.050000, room above it 0.0994 / price 0.47 x clip_frac 1 = 0.21 shares<br>UP add refused NOT_FALLEN: add price 0.39 (= min(bid - 2, side cost key 0.4203 - 3 ticks, pair cap 0.46)) is 10 ticks under the bid 0.49 > max_depth_ticks 4 |
| 61/39 (120-130 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.11 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.10 maker (MH_RUNG) | FALLING-SIDE ADD: DOWN 0.47 x 0.21 | 1.14 / 1.35 | 0.4203 / 0.5261 | 1.14 / 0.0612 | 0.21 DOWN / 0.1105 | -0.0493 / 0.1607 | -0.0493 | 1.49 / 1.00 = 1.49x **BEYOND MILESTONE** | DOWN add refused FLOOR: floor -0.050000, room above it 0.0007 / price 0.35 = 0.00 shares < venue minimum 0.01 |
| 68/32 (130-140 s) | none | none | 1.14 / 1.35 | 0.4203 / 0.5261 | 1.14 / 0.0612 | 0.21 DOWN / 0.1105 | -0.0493 / 0.1607 | -0.0493 | 1.49 / 1.00 = 1.49x **BEYOND MILESTONE** | DOWN add refused FLOOR: floor -0.050000, room above it 0.0007 / price 0.28 = 0.00 shares < venue minimum 0.01 |
| 49/51 (140-200 s) | REVERSAL PURCHASE (completion): UP 0.49 x 0.05 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.05 maker (MH_RUNG) | REVERSAL PURCHASE (completion): UP 0.51 x 0.11 | 1.25 / 1.35 | 0.4282 / 0.5261 | 1.25 / 0.0572 | 0.10 DOWN / 0.0526 | 0.0046 / 0.1046 | 0.0046 | 1.60 / 1.00 = 1.60x **BEYOND MILESTONE** | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>DOWN add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.47)) is 6 ticks under the bid 0.50 > max_depth_ticks 4 |
| 70/30 to the close (200-300 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.05 maker (MH_RUNG) | none | 1.25 / 1.35 | 0.4282 / 0.5261 | 1.25 / 0.0572 | 0.10 DOWN / 0.0526 | 0.0046 / 0.1046 | 0.0046 | 1.60 / 1.00 = 1.60x **BEYOND MILESTONE** | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left |

Settles UP (MODELED): **0.0046**. Orders sent: 19, post-only: 19, taker: 0, taker fees 0.0000.

## B. The three rules: ablation

#### Paths (MODELED): incremental / core and NET at settlement, per variant

| base | variant | C1 incr/core | C1 NET | C2 (no reversal) incr/core | C2 NET | D incr/core | D NET | worst case after core balanced (min of the three) |
|---|---|---|---|---|---|---|---|---|
| default (budget 0) | base (ladder_step 3, max_depth_ticks 4, min_remaining_s 150) | 0.18x | +0.0316 | 0.09x | +0.0007 | 0.53x | +0.0197 | +0.0000 |
| default (budget 0) | ladder_step 2 | 0.12x | +0.0296 | 0.06x | +0.0008 | 0.52x | +0.0329 | +0.0001 |
| default (budget 0) | ladder_step 1 | 0.12x | +0.0297 | 0.06x | +0.0003 | 0.52x | +0.0324 | +0.0000 |
| default (budget 0) | max_depth_ticks 8 | 0.12x | +0.0285 | 0.06x | +0.0003 | 0.54x | +0.0352 | +0.0003 |
| default (budget 0) | max_depth_ticks 16 | 0.12x | +0.0285 | 0.06x | +0.0003 | 0.54x | +0.0352 | +0.0003 |
| default (budget 0) | max_depth_ticks 30 (parameter maximum) | 0.12x | +0.0285 | 0.06x | +0.0003 | 0.54x | +0.0352 | +0.0003 |
| default (budget 0) | min_remaining_s 90 | 0.18x | +0.0316 | 0.09x | +0.0007 | 0.53x | +0.0197 | +0.0000 |
| default (budget 0) | min_remaining_s 60 | 0.18x | +0.0316 | 0.09x | +0.0007 | 0.53x | +0.0197 | +0.0000 |
| default (budget 0) | min_remaining_s 30 | 0.18x | +0.0316 | 0.09x | +0.0007 | 0.53x | +0.0197 | +0.0000 |
| default (budget 0) | all three: ladder_step 1, max_depth_ticks 30, min_remaining_s 30 | 0.12x | +0.0297 | 0.06x | +0.0003 | 0.59x | +0.0016 | +0.0000 |
| candidate (budget 0.05) | base (ladder_step 3, max_depth_ticks 4, min_remaining_s 150) | 0.50x | +0.0348 | 0.25x | -0.0425 | 1.60x | +0.0046 | -0.0498 |
| candidate (budget 0.05) | ladder_step 2 | 0.32x | +0.0314 | 0.16x | -0.0470 | 1.66x | +0.0562 | -0.0496 |
| candidate (budget 0.05) | ladder_step 1 | 0.32x | +0.0314 | 0.16x | -0.0486 | 1.66x | +0.0558 | -0.0500 |
| candidate (budget 0.05) | max_depth_ticks 8 | 0.34x | +0.0316 | 0.17x | -0.0498 | 1.72x | +0.0604 | -0.0500 |
| candidate (budget 0.05) | max_depth_ticks 16 | 0.34x | +0.0316 | 0.17x | -0.0498 | 1.72x | +0.0604 | -0.0500 |
| candidate (budget 0.05) | max_depth_ticks 30 (parameter maximum) | 0.34x | +0.0316 | 0.17x | -0.0498 | 1.72x | +0.0604 | -0.0500 |
| candidate (budget 0.05) | min_remaining_s 90 | 0.50x | +0.0348 | 0.25x | -0.0425 | 1.60x | +0.0046 | -0.0498 |
| candidate (budget 0.05) | min_remaining_s 60 | 0.50x | +0.0348 | 0.25x | -0.0425 | 1.60x | +0.0046 | -0.0498 |
| candidate (budget 0.05) | min_remaining_s 30 | 0.50x | +0.0348 | 0.25x | -0.0425 | 1.60x | +0.0046 | -0.0498 |
| candidate (budget 0.05) | all three: ladder_step 1, max_depth_ticks 30, min_remaining_s 30 | 0.32x | +0.0314 | 0.16x | -0.0486 | 1.91x | -0.0492 | -0.0500 |

#### Replay, 91 windows, base = default (budget 0), THROUGH fill model (SIMULATED)

| variant (one change from the base) | add orders sent / filled | incremental / core | add completion rate | adds left unmatched at settlement: qty (windows) | residual P&L of balanced cores | **NET /91** | **vs base, paired (se)** | H1 (45) | H2 (46) | losing windows | worst window | worst window vs base | worst step after core balanced | NOT_FALLEN candidate-steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base (ladder_step 3, max_depth_ticks 4, min_remaining_s 150) | 483 / 37 | 0.074x | 82% | 0.46 (7) | -0.204 | -1.889 | **+0.000 (0.000)** | +0.000 | +0.000 | 14 | -0.285 | +0.000 | +0.000 | 1020 |
| ladder_step 2 | 498 / 38 | 0.066x | 65% | 0.90 (11) | -0.400 | -2.058 | **-0.170 (0.068)** | -0.138 | -0.032 | 14 | -0.285 | -0.040 | +0.000 | 967 |
| ladder_step 1 | 547 / 35 | 0.066x | 72% | 0.70 (7) | -0.308 | -1.942 | **-0.053 (0.059)** | -0.086 | +0.033 | 14 | -0.285 | -0.040 | +0.000 | 959 |
| max_depth_ticks 8 | 519 / 49 | 0.089x | 77% | 0.75 (11) | -0.360 | -1.989 | **-0.100 (0.074)** | -0.089 | -0.012 | 14 | -0.285 | -0.029 | +0.000 | 764 |
| max_depth_ticks 16 | 515 / 62 | 0.109x | 70% | 1.23 (16) | -0.550 | -1.968 | **-0.080 (0.092)** | -0.133 | +0.054 | 14 | -0.285 | -0.028 | +0.000 | 464 |
| max_depth_ticks 30 (parameter maximum) | 503 / 73 | 0.127x | 72% | 1.31 (18) | -0.563 | -2.003 | **-0.114 (0.096)** | -0.102 | -0.012 | 14 | -0.285 | -0.029 | +0.000 | 177 |
| min_remaining_s 90 | 711 / 51 | 0.111x | 70% | 1.28 (13) | -0.531 | -1.983 | **-0.094 (0.073)** | -0.040 | -0.054 | 14 | -0.285 | -0.048 | +0.000 | 1513 |
| min_remaining_s 60 | 780 / 51 | 0.111x | 70% | 1.28 (13) | -0.535 | -1.995 | **-0.106 (0.075)** | -0.040 | -0.066 | 14 | -0.285 | -0.048 | +0.000 | 1703 |
| min_remaining_s 30 | 804 / 51 | 0.111x | 70% | 1.28 (13) | -0.535 | -1.995 | **-0.106 (0.075)** | -0.040 | -0.066 | 14 | -0.285 | -0.048 | +0.000 | 1780 |
| all three: ladder_step 1, max_depth_ticks 30, min_remaining_s 30 | 829 / 93 | 0.165x | 67% | 2.11 (23) | -0.843 | -2.068 | **-0.179 (0.117)** | -0.122 | -0.058 | 14 | -0.285 | -0.042 | +0.000 | 532 |

#### Replay, 91 windows, base = default (budget 0), QUEUE fill model (SIMULATED)

| variant (one change from the base) | add orders sent / filled | incremental / core | add completion rate | adds left unmatched at settlement: qty (windows) | residual P&L of balanced cores | **NET /91** | **vs base, paired (se)** | H1 (45) | H2 (46) | losing windows | worst window | worst window vs base | worst step after core balanced | NOT_FALLEN candidate-steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base (ladder_step 3, max_depth_ticks 4, min_remaining_s 150) | 521 / 37 | 0.075x | 83% | 0.44 (8) | -0.187 | -1.631 | **+0.000 (0.000)** | +0.000 | +0.000 | 13 | -0.285 | +0.000 | +0.000 | 1095 |
| ladder_step 2 | 543 / 38 | 0.071x | 69% | 0.84 (11) | -0.361 | -1.753 | **-0.122 (0.074)** | -0.120 | -0.002 | 13 | -0.285 | -0.040 | +0.000 | 1050 |
| ladder_step 1 | 592 / 36 | 0.072x | 75% | 0.69 (8) | -0.294 | -1.665 | **-0.034 (0.069)** | -0.098 | +0.064 | 13 | -0.285 | -0.040 | +0.000 | 1034 |
| max_depth_ticks 8 | 572 / 48 | 0.089x | 80% | 0.63 (10) | -0.292 | -1.671 | **-0.040 (0.069)** | -0.068 | +0.028 | 13 | -0.285 | -0.029 | +0.000 | 848 |
| max_depth_ticks 16 | 557 / 64 | 0.118x | 77% | 1.00 (17) | -0.461 | -1.721 | **-0.090 (0.094)** | -0.158 | +0.068 | 13 | -0.285 | -0.028 | +0.000 | 486 |
| max_depth_ticks 30 (parameter maximum) | 534 / 76 | 0.134x | 75% | 1.22 (19) | -0.525 | -1.786 | **-0.155 (0.091)** | -0.139 | -0.016 | 13 | -0.285 | -0.029 | +0.000 | 170 |
| min_remaining_s 90 | 750 / 53 | 0.120x | 63% | 1.75 (15) | -0.656 | -1.756 | **-0.125 (0.092)** | -0.096 | -0.029 | 13 | -0.285 | -0.048 | +0.000 | 1596 |
| min_remaining_s 60 | 819 / 53 | 0.120x | 63% | 1.75 (15) | -0.660 | -1.768 | **-0.137 (0.093)** | -0.096 | -0.041 | 13 | -0.285 | -0.048 | +0.000 | 1785 |
| min_remaining_s 30 | 843 / 53 | 0.120x | 63% | 1.75 (15) | -0.660 | -1.768 | **-0.137 (0.093)** | -0.096 | -0.041 | 13 | -0.285 | -0.048 | +0.000 | 1865 |
| all three: ladder_step 1, max_depth_ticks 30, min_remaining_s 30 | 877 / 99 | 0.170x | 68% | 2.07 (24) | -0.798 | -1.815 | **-0.183 (0.137)** | -0.200 | +0.017 | 13 | -0.285 | -0.051 | +0.000 | 564 |

#### Replay, 91 windows, base = candidate (budget 0.05), THROUGH fill model (SIMULATED)

| variant (one change from the base) | add orders sent / filled | incremental / core | add completion rate | adds left unmatched at settlement: qty (windows) | residual P&L of balanced cores | **NET /91** | **vs base, paired (se)** | H1 (45) | H2 (46) | losing windows | worst window | worst window vs base | worst step after core balanced | NOT_FALLEN candidate-steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base (ladder_step 3, max_depth_ticks 4, min_remaining_s 150) -- this row is vs the DEFAULT | 442 / 34 | 0.204x | 80% | 1.48 (8) | -0.610 | -1.791 | **+0.098 (0.176)** | +0.036 | +0.062 | 20 | -0.285 | -0.066 | -0.050 | 996 |
| ladder_step 2 | 466 / 34 | 0.193x | 73% | 1.92 (10) | -0.791 | -1.935 | **-0.145 (0.094)** | -0.035 | -0.109 | 21 | -0.285 | -0.080 | -0.050 | 958 |
| ladder_step 1 | 507 / 34 | 0.191x | 76% | 1.73 (9) | -0.708 | -1.825 | **-0.034 (0.085)** | -0.040 | +0.006 | 20 | -0.285 | -0.026 | -0.050 | 929 |
| max_depth_ticks 8 | 475 / 43 | 0.228x | 75% | 2.04 (11) | -0.897 | -1.960 | **-0.170 (0.193)** | -0.156 | -0.014 | 24 | -0.285 | -0.079 | -0.050 | 772 |
| max_depth_ticks 16 | 450 / 62 | 0.309x | 74% | 2.97 (20) | -1.308 | -2.240 | **-0.449 (0.270)** | -0.358 | -0.091 | 27 | -0.285 | -0.082 | -0.050 | 428 |
| max_depth_ticks 30 (parameter maximum) | 422 / 72 | 0.360x | 74% | 3.42 (23) | -1.530 | -2.382 | **-0.591 (0.258)** | -0.267 | -0.324 | 29 | -0.285 | -0.095 | -0.050 | 150 |
| min_remaining_s 90 | 639 / 48 | 0.287x | 73% | 2.81 (13) | -1.081 | -1.769 | **+0.022 (0.182)** | -0.086 | +0.108 | 22 | -0.285 | -0.090 | -0.050 | 1489 |
| min_remaining_s 60 | 703 / 48 | 0.287x | 73% | 2.81 (13) | -1.081 | -1.769 | **+0.022 (0.182)** | -0.086 | +0.108 | 22 | -0.285 | -0.090 | -0.050 | 1674 |
| min_remaining_s 30 | 731 / 48 | 0.287x | 73% | 2.81 (13) | -1.081 | -1.769 | **+0.022 (0.182)** | -0.086 | +0.108 | 22 | -0.285 | -0.090 | -0.050 | 1761 |
| all three: ladder_step 1, max_depth_ticks 30, min_remaining_s 30 | 757 / 90 | 0.440x | 74% | 4.17 (23) | -1.515 | -2.120 | **-0.329 (0.340)** | -0.146 | -0.183 | 30 | -0.285 | -0.106 | -0.050 | 540 |

#### Replay, 91 windows, base = candidate (budget 0.05), QUEUE fill model (SIMULATED)

| variant (one change from the base) | add orders sent / filled | incremental / core | add completion rate | adds left unmatched at settlement: qty (windows) | residual P&L of balanced cores | **NET /91** | **vs base, paired (se)** | H1 (45) | H2 (46) | losing windows | worst window | worst window vs base | worst step after core balanced | NOT_FALLEN candidate-steps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| base (ladder_step 3, max_depth_ticks 4, min_remaining_s 150) -- this row is vs the DEFAULT | 483 / 34 | 0.205x | 81% | 1.40 (10) | -0.586 | -1.576 | **+0.055 (0.170)** | +0.002 | +0.053 | 19 | -0.285 | -0.066 | -0.050 | 1076 |
| ladder_step 2 | 511 / 34 | 0.195x | 75% | 1.82 (11) | -0.757 | -1.660 | **-0.084 (0.103)** | -0.023 | -0.061 | 20 | -0.285 | -0.080 | -0.050 | 1040 |
| ladder_step 1 | 556 / 34 | 0.194x | 77% | 1.63 (10) | -0.675 | -1.552 | **+0.024 (0.091)** | -0.030 | +0.054 | 19 | -0.285 | -0.026 | -0.050 | 1012 |
| max_depth_ticks 8 | 521 / 46 | 0.247x | 79% | 1.86 (13) | -0.833 | -1.624 | **-0.048 (0.191)** | -0.150 | +0.102 | 23 | -0.285 | -0.079 | -0.050 | 850 |
| max_depth_ticks 16 | 501 / 63 | 0.329x | 81% | 2.18 (16) | -0.998 | -1.699 | **-0.123 (0.248)** | -0.246 | +0.123 | 24 | -0.285 | -0.082 | -0.050 | 489 |
| max_depth_ticks 30 (parameter maximum) | 461 / 75 | 0.376x | 75% | 3.51 (23) | -1.535 | -2.115 | **-0.539 (0.245)** | -0.373 | -0.166 | 29 | -0.285 | -0.095 | -0.050 | 150 |
| min_remaining_s 90 | 686 / 48 | 0.288x | 75% | 2.70 (14) | -1.030 | -1.453 | **+0.124 (0.189)** | -0.044 | +0.168 | 20 | -0.285 | -0.090 | -0.050 | 1569 |
| min_remaining_s 60 | 750 / 48 | 0.288x | 75% | 2.68 (13) | -1.020 | -1.499 | **+0.077 (0.176)** | -0.035 | +0.112 | 20 | -0.285 | -0.090 | -0.050 | 1759 |
| min_remaining_s 30 | 778 / 48 | 0.288x | 75% | 2.68 (13) | -1.020 | -1.499 | **+0.077 (0.176)** | -0.035 | +0.112 | 20 | -0.285 | -0.090 | -0.050 | 1844 |
| all three: ladder_step 1, max_depth_ticks 30, min_remaining_s 30 | 814 / 88 | 0.429x | 74% | 4.18 (23) | -1.738 | -2.060 | **-0.484 (0.296)** | -0.232 | -0.252 | 28 | -0.285 | -0.106 | -0.050 | 537 |

## C. Why each rule exists, and the verdict (SIMULATED / MODELED; no live parity)

**How the add price is formed (`src/l5_btc5m_ww_inventory.py`, `plan`).** `p = min(bid - add_ticks, KEY - ladder_step ticks, pair_ceiling - opposite bid)`, KEY = the lower of the side's average all-in cost and its cheapest unmatched lot. The add is refused `NOT_FALLEN` when `bid - p > max_depth_ticks`. On a side whose bid is at or above its KEY (it has not fallen, or it has reversed back up) the KEY term binds: with KEY 0.47 and the bid at 0.70 the add price is 0.44, 26 ticks under the bid. That is every 16-30 tick refusal in the walk-throughs: it is the side that went UP, and the rule keeps a bid from resting far below a market that has moved away. On the side that is actually falling the touch term binds (`bid - 2`), the distance is 2 ticks and the rule never refuses. So `NOT_FALLEN` is not removing falling-side purchases; it removes deep resting bids on the other side.

| rule | what it is for (design) | what lowering it did in the replay | verdict |
|---|---|---|---|
| `ladder_step` 3 | Each add must be at least 3 ticks under the side's cost key, so every add lowers the side's average and adds are spaced down the fall instead of spending the room at one price. | 2 or 1: accumulation does not rise (default 0.074x -> 0.07x; candidate 0.204x -> 0.19x). Net vs base is negative in 7 of 8 cells; step 2 under default is -0.170 (0.068) THROUGH, -0.122 (0.074) QUEUE. | **Keep. Not a constraint on accumulation;** lowering it buys nothing and costs a little. |
| `max_depth_ticks` 4 | No bid resting more than 4 ticks under the touch: such a bid fills only when the market drops sharply into it (adverse selection) and it occupies one of the two order slots. | 8 / 16 / 30: accumulation rises (default 0.074x -> 0.089x / 0.11x / 0.13x; candidate 0.204x -> 0.23x / 0.31x / 0.36x) and net falls monotonically. At 30 under the candidate: -0.591 (0.258) THROUGH, -0.539 (0.245) QUEUE, negative in both halves, losing windows 20 -> 29, adds left unmatched 1.48 -> 3.42 shares. `NOT_FALLEN` candidate-steps drop from 996 to 150, i.e. the rule removes about 85% of them, and the purchases it removes lose money. | **Necessary.** The only rule with a measurable protective effect (about 2 se at the widest setting). Resting at the capped price regardless of distance is the losing variant. |
| `min_remaining_s` 150 | An add needs time for its reversal purchase; set equal to the live late-window profit guard (150 s). | 90 / 60 / 30: accumulation rises (default 0.074x -> 0.11x; candidate 0.204x -> 0.29x). 60 and 30 fill the same number of adds as 90: below 90 s remaining nothing more fills. Net vs base: default -0.094 (0.073) THROUGH, -0.125 (0.092) QUEUE; candidate +0.022 (0.182) THROUGH, +0.124 (0.189) QUEUE. Adds left unmatched roughly double (candidate 1.48 -> 2.81 shares), losing windows 20 -> 22. | **Indistinguishable on net; costs accumulation.** Under the candidate it is the one change that adds accumulation (+40%) without a measurable loss increase. Under budget 0 it leans negative (1.3 se). |
| all three together | | Default -0.179 (0.117) / -0.183 (0.137); candidate -0.329 (0.340) / -0.484 (0.296). | **Do not combine.** The depth rule dominates. |

**Smallest parameter-only changes that raise accumulation without a measurable loss increase.**

1. `{"risk_budget_usd": "0.05"}` alone (the candidate): incremental/core 0.074x -> 0.204x, net vs default +0.098 (0.176) THROUGH, +0.055 (0.170) QUEUE; worst step after the core balances -0.050, every approved limit holds. Clip 0.50 / 20 adds adds almost no quantity (0.220x) and is not needed; its better net (+0.28 (0.19)) is inside noise. Recommended candidate: budget only.
2. Second stage only, after the candidate has settled evidence: `{"risk_budget_usd": "0.05", "min_remaining_s": 90}`, 0.204x -> 0.29x, net vs the candidate inside noise. Not recommended for the first validation: it doubles the adds left unmatched at settlement.
3. No change to `ladder_step` or `max_depth_ticks` is supported.

All three rules are parameters; nothing is hard-coded and no switch is needed. Two bounds are hard-coded in `_INTS`: `max_depth_ticks` <= 30 and `min_remaining_s` <= 300. Separately, the live late-window profit guard (`L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S` = 150) and the add cutoff `ladder_until_s` 285 still apply when `min_remaining_s` is lowered; neither was changed.

**Loss the candidate can add.** Worst case at any step once the core is balanced: default never below +0.000, candidate never below -0.050, across all 182 replay runs of each and the three paths, so the candidate can put at most its budget, 0.05 a window, below the default's floor. Over a 24-window campaign that bound is 24 x 0.05 = 1.20 (campaign loss limit 2.00; the bound assumes every window spends the whole budget and none reverses). The settled difference in one window can exceed 0.05 (worst observed -0.066) because the default can settle above its floor in the same window. The opening's one-legged risk (-0.285 worst window) is unchanged by the planner.

**Paths vs replay.** On the scripted paths the cutoff variants change nothing (no fall happens late), and on path D alone a smaller ladder step or a deeper bid settles better (+0.056 / +0.060 against +0.005 at the candidate). That is one scripted path; the 91 recorded windows show the opposite on average, and the replay is the evidence used for the verdicts.

**What this does not show.** No setting, including the candidate, is distinguishable from the default or from opening-only on net; every arm is net negative over the 91 windows because of the one-legged openings. The fill models have no live parity. The candidate is justified as a bounded test of whether accumulation completes profitably, not as a demonstrated improvement.
