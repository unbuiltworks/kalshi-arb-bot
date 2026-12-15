# BTC5m Win-Win inventory planner (OFFLINE; default OFF; replay is SIMULATED)

Branch `dev/l5-btc5m-winwin-inventory`, based on `d21f04d7` (live release `c2c8bb95` + the default-OFF leg-fill log).

**Nothing here is live. No deployment, arming, venue call or credential was used. Every replay and walk-through
number is SIMULATED / MODELED on recorded public data or scripted books; this replay has shown no parity with live
execution (CLAUDE.md). The only live figures are the C103 settled numbers in section 5, quoted from the task
record.** No order ids, balances or account data.

## 1. Summary

- **Built:** a portfolio-level accumulation planner inside the existing maker-hybrid CYCLE path
  (`src/l5_btc5m_ww_inventory.py`, called from `Btc5mExecutor._mh_propose`). Switch `L5_BTC5M_WW_INVENTORY=ON`
  (exact), params `L5_BTC5M_WW_INVENTORY_PARAMS` (JSON, fail closed). No new service. OFF is byte-identical to
  `d21f04d7` (parity test against the base commit).
- **What changes when ON:** after the opening (core) is balanced, the controller no longer starts independent
  fixed 0.5-share two-sided pairs (`MH_INIT`) and no longer uses ladder-down. Each step it evaluates lone
  post-only adds (`MH_WW_ADD`) on the side that has fallen below its own cost, against the whole window's payoff
  vector with every outstanding order counted filled adversely, sized from the room above a floor. The opposite
  side (reversal capture) is the existing completion rungs, unchanged.
- **Replay (SIMULATED, 91 windows, two fill models):** every planner setting is **not distinguishable from
  opening-only** (differences +0.09 to -0.26 per 91 windows, each within about one standard error). All planner
  settings and opening-only are about 2.1 to 2.4 better than the current C103 setting, which is the removal of
  the fixed-size cycles, already known from the cycle-leg-risk study. **The planner adds no measurable profit.**
- **What it does deliver:** bounded behaviour. At the default (strict) setting no add can take a window with a
  profitable core below zero. C103's three losing windows (-0.155, -0.20, -0.215) were all of that kind.
- **Every arm still loses overall in this replay** (-1.6 to -2.2 per 91 windows): the remaining losses are
  one-legged openings, which this change does not touch.
- **New vs C103 on identical paths and limits (sections 7 and 8):** the rule is mechanically different
  (one-sided falling-side bids sized from the whole payoff vector, no pair initiation), but at the approved limits
  its adds are tiny: on the held-out half 19 add fills, 1.08 shares, 3% of the core. **Its advantage over C103 is
  mostly restriction** (no fixed 0.5-share cycles), which `L5_BTC5M_CYCLE_PROFIT_GUARD_MODE=BOTH` already gives.
- **Fully executable walk-throughs (49/51 start, no override; MODELED):** no reversal: NEW +0.0007, C103 -0.21;
  one reversal: NEW +0.0316, C103 +0.035; three reversals: NEW +0.0197, C103 +0.055.
- **Milestone (incremental quantity = core quantity):** not reached at the default setting (0.53x after three
  reversals; `FLOOR`). Reached and passed only with a risk budget, which the replay does not support.
- **Opening admission (section 9, analysis only):** no cost, depth, execution-risk or payoff rule tested beats the
  0.40-0.60 band, and none is distinguishable from it; wider admission adds one-legged openings. Band unchanged.
- **Owner clarification (5-contract equal core, gross payout $5):** not executable under the approved limits
  (10x `open_qty`; per-side, exposure, unmatched and window-loss limits exceeded; table in section 7). Shown as a
  labelled 10x illustration; executable equivalent is the 0.50 core (gross $0.50, net +$0.025). Section 10A lists
  the minimal change, removable layers, blockers and the next bounded validation package.
- **Existing limits that bind the planner** (none weakened): the 0.025 locked by one 0.95 core pair (clips of
  0.04 to 0.25 shares at the strict floor), the extend-profit guard, the 2-live-order bound, the opening band.
  The dollar limits (window loss, unmatched, per side, exposure) never bound in the replay.

## 2. Design

Code: `src/l5_btc5m_ww_inventory.py` (pure), glue `Btc5mExecutor._ww_inventory` / `_ww_core` in
`src/l5_btc5m_execution.py`; lane Dockerfile COPY added.

Per step, in state ACCUMULATION (the opening confirmed balanced; needs `L5_BTC5M_MH_OPEN_STATES=ON`):

- **Payoff vector** V[o] = filled quantity of o minus every dollar paid, fees included. **Worst vector** W[o] = V[o]
  with every outstanding order that stays (other modes' orders, kept legs, completion rungs, our orders whose
  cancel is in flight) counted filled where it hurts. An UNCERTAIN order already stops the whole step upstream.
- **Falling-side add** on side s, a lone post-only bid:
  - price = min(best bid - `add_ticks`, KEY - `ladder_step` ticks, pair_ceiling - opposite best bid), where KEY =
    min(s's average all-in cost, its cheapest unmatched lot). So each add lowers s's average (and the blended pair
    cost), sits lower than the last unpaired add, and at placement its marginal pair cost against the expected
    opposite is <= 0.96. A bid more than `max_depth_ticks` under the touch is not placed (`NOT_FALLEN`).
  - floor: after the add fills adversely, worst case >= `retain` x matched locked profit - `risk_budget_usd`. The
    floor is anchored on the matched pairs, so the budget is spent once per window, not re-granted.
  - size: largest cent quantity <= `clip_max_qty` with cost <= `clip_frac` x (worst case - floor); halved until
    the executor's unchanged whole-set limit check and the extend-profit guard pass. Cheaper price, more shares.
  - gates: before `ladder_until_s`, at least `min_remaining_s` left, at most `max_adds` filled adds, a free slot.
- **Balanced:** both sides are candidates, each independently. **Imbalanced:** only the heavy (falling) side; the
  light side belongs to the existing completion rungs (`MH.cycle_plan`, pair <= 0.96, relief to 0.98), which are
  never sized or stopped here. Opening recovery, adaptive completion and the cycle taker are untouched.
- **Order slots:** when rungs hold both live-order slots and an add would be admitted, the rungs are re-planned
  onto one slot (same total quantity, top rung), the reservation the existing ladder-down already makes.
- **`hold_ticks`** (default 0): 0 re-prices the add every step (it stays 3 ticks under the touch and fills only on
  a fast move). > 0 keeps a resting add so the market can trade down into it.
- **Core vs incremental:** the inventory at the first balanced step is latched on the opening rows (`ww_core`) and
  every step line reports core, incremental and `milestone_multiple`. Nothing gates on the core quantity.
- **Trace:** `maker_hybrid.plan.cycle.ww_inventory` on the step line: payoff and worst vectors before and after,
  locked, floor, core split, and per candidate the three price bounds, the binding one, marginal pair cost, room,
  size, averages before and after, loss if no reversal, or the refusal reason.
- **Fail closed:** invalid params, a missing state machine or any planner error -> no initiating pair and no add;
  completions keep working.

**Honest statement of the economics.** A falling-side add buys what the market is selling. Nothing here predicts
a reversal; if none comes the add settles worthless. The planner bounds that loss, it does not create an edge.
With a completed pair earning about 0.02 to 0.04 per share and a failed add losing its whole price, a budgeted
add needs roughly nine completions in ten to break even.

## 3. Proposed settings for a bounded probe (owner approval needed for an exact SHA; none is given here)

```
L5_BTC5M_WW_INVENTORY=ON
L5_BTC5M_WW_INVENTORY_PARAMS={"retain":"0","risk_budget_usd":"0","clip_frac":"1","clip_max_qty":"0.25","add_ticks":2,"ladder_step":3,"max_depth_ticks":4,"hold_ticks":0,"min_remaining_s":150,"max_adds":6}
L5_BTC5M_MH_OPEN_STATES=ON            # unchanged; required by the planner
# everything else exactly as C103: band 0.40/0.60, recovery cap 0.98, cycle guard ON/LATE/150 (inert with the
# planner: no MH_INIT exists), extend-profit guard ON, taker terms, every dollar limit.
```

- These are the defaults (`{}` is equivalent); this is arm W1_STRICT, the arm selected on the first half.
- Per-window worst case added by the planner at this setting: none below zero once the core is profitable. The
  campaign's loss exposure is therefore the opening's own (one-legged openings), as in opening-only.
- A non-zero `risk_budget_usd` is not recommended: the replay shows no gain from it and the extend-profit guard
  stops laddering after the first add anyway.
- Rollback: unset `L5_BTC5M_WW_INVENTORY`.

## 4. Limits that bind (exact; none changed)

| constraint | effect on the planner | evidence |
|---|---|---|
| Locked profit of one core pair (0.5 x 0.05 = 0.025) with floor >= 0 | clip = 0.025 / price: 0.05 shares at 0.45, 0.07 at 0.35, 0.25 (cap) below 0.10. Incremental quantity is 7% (strict) of the core in the replay | unit tests; replay `FLOOR` |
| `L5_BTC5M_EXTEND_PROFIT_GUARD=ON` (RETAIN 0), existing | a second add on the same falling side may not take the worst case below zero, so a risk budget is usable only by the first add from balance | `EXTEND_PROFIT_GUARD`: 342 to 361 candidate-steps refused in the budget arms |
| Live-order bound (2) | one completion rung + one add, or two adds | `SLOTS_FULL_AND_NOT_ADMISSIBLE`, `SLOT_RESERVED_FOR_ADD` |
| `min_remaining_s` 150 (planner's own, set to the live LATE 150 value) | no new add in the last 150 s; the largest single reason no add is placed | `CUTOFF_OR_REMAINING_TIME` |
| Pair ceiling 0.96 at placement | the add rests 3 ticks under the touch on a one-tick book | `binding_price` |
| Opening band 0.40-0.60 | no opening, hence no accumulation, at 30/70 | walk-through, section 7 |
| Window loss 0.50, unmatched 0.40, per side 1.20, exposure 2.00 | **never bound**: 0 `LIMIT:*` refusals in 1,092 replay runs | replay census |

Planner candidate census, THROUGH (candidate-steps; SIMULATED):

| arm | outcome counts |
|---|---|
| W1_STRICT | CUTOFF_OR_REMAINING_TIME 1809, NOT_FALLEN 1114, ADMITTED 984, CORE_NOT_BALANCED:OPENING_RECOVERY 980, BOOK_UNREADABLE 312, SLOTS_FULL_AND_NOT_ADMISSIBLE 172, SLOT_RESERVED_FOR_ADD 84, FLOOR 77, CORE_NOT_BALANCED:OPENING 74, PRICE_INVALID 12 |
| W2_STRICT_HOLD | CUTOFF_OR_REMAINING_TIME 1577, CORE_NOT_BALANCED:OPENING_RECOVERY 980, NOT_FALLEN 848, ADMITTED 684, SLOTS_FULL_AND_NOT_ADMISSIBLE 413, BOOK_UNREADABLE 312, FLOOR 255, SLOT_RESERVED_FOR_ADD 158, ADMITTED_HELD 82, CORE_NOT_BALANCED:OPENING 74, PRICE_INVALID 12 |
| W3_B05_HOLD | CUTOFF_OR_REMAINING_TIME 1588, CORE_NOT_BALANCED:OPENING_RECOVERY 980, NOT_FALLEN 831, ADMITTED 532, SLOTS_FULL_AND_NOT_ADMISSIBLE 490, EXTEND_PROFIT_GUARD 342, BOOK_UNREADABLE 312, ADMITTED_REDUCED:EXTEND_PROFIT_GUARD 96, SLOT_RESERVED_FOR_ADD 96, CORE_NOT_BALANCED:OPENING 74, ADMITTED_HELD 72, PRICE_INVALID 10 |
| W4_B15_HOLD | CUTOFF_OR_REMAINING_TIME 1565, CORE_NOT_BALANCED:OPENING_RECOVERY 980, NOT_FALLEN 846, ADMITTED 534, SLOTS_FULL_AND_NOT_ADMISSIBLE 501, EXTEND_PROFIT_GUARD 361, BOOK_UNREADABLE 312, CORE_NOT_BALANCED:OPENING 74, ADMITTED_HELD 71, SLOT_RESERVED_FOR_ADD 65, ADMITTED_REDUCED:EXTEND_PROFIT_GUARD 64, PRICE_INVALID 10 |

## 5. Replay study (SIMULATED; no live parity claimed)

Method: `replay_ww.py`, the 91-window harness of `open_admission_v2/replay_recorded.py` unchanged (production
runner, controller, executor on the e2e harness; recorded book each second; maker fills from the public tape under
THROUGH and QUEUE; settlement on the recorded outcome). Data: one night, 2026-12-10 23:25Z to 2026-12-11 07:00Z.
1,092 runs, 0 errors, 0 reservation violations; a second full run reproduced the tables exactly.

| arm | setting |
|---|---|
| A_C103_LATE150 | as live: OPEN_STATES ON, cycle guard LATE 150, CYCLE, `ld_max_adds` 1 |
| B_OPENING_ONLY | cycle guard BOTH, RETAIN 0 (refuses every cycle once the opening is profitable) |
| W1_STRICT | planner defaults (floor 0, re-priced every step) |
| W2_STRICT_HOLD | floor 0, `hold_ticks` 3 |
| W3_B05_HOLD | `risk_budget_usd` 0.05, `clip_frac` 0.5, `hold_ticks` 3 |
| W4_B15_HOLD | `risk_budget_usd` 0.15, `clip_frac` 0.34, `hold_ticks` 3 |

The four planner settings were fixed before any replay result was seen and were not changed afterwards. Hold-out:
H1 (first 45 windows) is the only half used to choose a setting; H2 (last 46) is reported separately. `se` is a
window bootstrap (4,000 draws). "adds" are filled post-core adds (`MH_WW_ADD`; for arm A, `MH_INIT` and ladder-down
legs). Matched-pair P&L = matched shares x (1 - avg UP - avg DOWN) at average cost; residual P&L = net - matched.
The two fill models share the same windows and are not independent evidence.

#### THROUGH fill model (SIMULATED)

| arm | traded | adds filled (windows) | filled qty | core / incremental qty | >0 | <0 | =0 | worst window | residual windows / share of filled qty | matched-pair P&L | residual P&L | **net /91 (se)** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A_C103_LATE150 | 71 | 104 (49) | 136.81 | 64.00 / 72.81 | 39 | 32 | 20 | -0.332 | 32 / 11.7% | +3.225 | -7.518 | **-4.293 (1.249)** |
| B_OPENING_ONLY | 71 | 0 (0) | 64.00 | 64.00 / 0.00 | 57 | 14 | 20 | -0.285 | 14 / 10.9% | +1.510 | -3.490 | **-1.980 (0.945)** |
| W1_STRICT | 71 | 37 (28) | 68.72 | 64.00 / 4.72 | 56 | 14 | 21 | -0.285 | 21 / 10.9% | +1.806 | -3.694 | **-1.889 (0.955)** |
| W2_STRICT_HOLD | 71 | 84 (52) | 74.13 | 64.00 / 10.13 | 54 | 14 | 23 | -0.285 | 35 / 11.8% | +2.193 | -4.223 | **-2.030 (0.952)** |
| W3_B05_HOLD | 71 | 79 (52) | 78.96 | 64.00 / 14.96 | 43 | 28 | 20 | -0.285 | 34 / 11.9% | +2.378 | -4.497 | **-2.119 (0.953)** |
| W4_B15_HOLD | 71 | 76 (52) | 85.69 | 64.00 / 21.69 | 41 | 30 | 20 | -0.285 | 36 / 12.4% | +2.750 | -4.991 | **-2.242 (0.970)** |

Hold-out, THROUGH (SIMULATED): H1 = first 45 windows (selection), H2 = last 46 (held out); differences are paired against B_OPENING_ONLY.

| arm | net H1 (se) | net H2 (se) | diff vs opening-only, all (se) | diff H1 (se) | diff H2 (se) | windows differing |
|---|---|---|---|---|---|---|
| A_C103_LATE150 | -1.930 (0.814) | -2.363 (0.945) | -2.313 (0.963) | -1.135 (0.620) | -1.178 (0.751) | 49 |
| B_OPENING_ONLY | -0.795 (0.623) | -1.185 (0.685) | +0.000 (0.000) | +0.000 (0.000) | +0.000 (0.000) | 0 |
| W1_STRICT | -0.776 (0.628) | -1.112 (0.690) | +0.091 (0.087) | +0.019 (0.075) | +0.073 (0.040) | 28 |
| W2_STRICT_HOLD | -0.936 (0.620) | -1.094 (0.697) | -0.050 (0.133) | -0.141 (0.100) | +0.091 (0.083) | 52 |
| W3_B05_HOLD | -1.057 (0.615) | -1.062 (0.703) | -0.139 (0.174) | -0.262 (0.130) | +0.123 (0.111) | 52 |
| W4_B15_HOLD | -1.163 (0.623) | -1.079 (0.715) | -0.262 (0.265) | -0.368 (0.190) | +0.106 (0.179) | 52 |

Selected on H1 (THROUGH): **W1_STRICT** (H1 net -0.776). Held-out H2: net -1.112, vs opening-only +0.073 (se 0.040).

#### QUEUE fill model (SIMULATED)

| arm | traded | adds filled (windows) | filled qty | core / incremental qty | >0 | <0 | =0 | worst window | residual windows / share of filled qty | matched-pair P&L | residual P&L | **net /91 (se)** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A_C103_LATE150 | 71 | 103 (50) | 138.81 | 64.50 / 74.31 | 39 | 32 | 20 | -0.332 | 32 / 11.5% | +3.498 | -7.529 | **-4.031 (1.271)** |
| B_OPENING_ONLY | 71 | 0 (0) | 64.50 | 64.50 / 0.00 | 58 | 13 | 20 | -0.285 | 13 / 10.1% | +1.535 | -3.275 | **-1.740 (0.924)** |
| W1_STRICT | 71 | 37 (28) | 69.32 | 64.50 / 4.82 | 57 | 13 | 21 | -0.285 | 21 / 10.0% | +1.830 | -3.462 | **-1.631 (0.934)** |
| W2_STRICT_HOLD | 71 | 92 (55) | 75.62 | 64.50 / 11.12 | 54 | 13 | 24 | -0.285 | 34 / 11.0% | +2.271 | -4.018 | **-1.747 (0.932)** |
| W3_B05_HOLD | 71 | 84 (55) | 80.60 | 64.50 / 16.10 | 44 | 27 | 20 | -0.285 | 34 / 11.2% | +2.496 | -4.286 | **-1.789 (0.937)** |
| W4_B15_HOLD | 71 | 81 (55) | 88.23 | 64.50 / 23.73 | 42 | 28 | 21 | -0.285 | 36 / 11.5% | +2.876 | -4.753 | **-1.877 (0.956)** |

Hold-out, QUEUE (SIMULATED): H1 = first 45 windows (selection), H2 = last 46 (held out); differences are paired against B_OPENING_ONLY.

| arm | net H1 (se) | net H2 (se) | diff vs opening-only, all (se) | diff H1 (se) | diff H2 (se) | windows differing |
|---|---|---|---|---|---|---|
| A_C103_LATE150 | -1.842 (0.806) | -2.189 (0.973) | -2.291 (0.995) | -1.287 (0.640) | -1.004 (0.776) | 50 |
| B_OPENING_ONLY | -0.555 (0.589) | -1.185 (0.685) | +0.000 (0.000) | +0.000 (0.000) | +0.000 (0.000) | 0 |
| W1_STRICT | -0.519 (0.597) | -1.112 (0.690) | +0.109 (0.086) | +0.036 (0.074) | +0.073 (0.040) | 28 |
| W2_STRICT_HOLD | -0.649 (0.592) | -1.098 (0.696) | -0.007 (0.136) | -0.094 (0.109) | +0.087 (0.078) | 55 |
| W3_B05_HOLD | -0.720 (0.593) | -1.070 (0.702) | -0.049 (0.176) | -0.165 (0.134) | +0.115 (0.112) | 55 |
| W4_B15_HOLD | -0.770 (0.609) | -1.107 (0.712) | -0.137 (0.270) | -0.215 (0.203) | +0.078 (0.176) | 55 |

Selected on H1 (QUEUE): **W1_STRICT** (H1 net -0.519). Held-out H2: net -1.112, vs opening-only +0.073 (se 0.040).

Reading:

- **Planner vs opening-only: not distinguishable.** W1 +0.09 (se 0.09) / +0.11 (0.09); W2 -0.05 (0.13) / -0.01
  (0.14); W3 -0.14 (0.17) / -0.05 (0.18); W4 -0.26 (0.27) / -0.14 (0.27). The sign flips between halves for W2 to
  W4 (negative in H1, positive in H2).
- **Hold-out.** W1_STRICT is the H1 choice in both models. On H2 it is +0.073 (se 0.040) against opening-only:
  small, about 1.8 standard errors, on 46 windows of one night. Not established.
- **Larger budgets look worse, not better**, though within noise: more incremental quantity, more matched-pair
  P&L (+0.3 to +1.2) and a larger residual loss that cancels it. Reversal capture did not pay for the trending
  adds in this data.
- **Planner vs current C103: +2.1 to +2.4 per 91 windows** (the opening-only vs C103 difference, +2.3, has se
  about 1.0). This comes from not running the fixed
  0.5-share cycles; opening-only gets the same.
- **Distribution.** Strict arms: 14 / 13 losing windows, the same ones as opening-only (one-legged openings),
  worst -0.285. Budget arms turn 14 to 16 small winners into small losers by design. C103: 32 losers, worst -0.332.
- **Residual.** More windows end with a small unmatched quantity under the planner (21 to 36 vs 14 / 13), at
  about the same share of filled quantity (10 to 12%).

**Live C103 settled numbers (release c2c8bb95; from the task record; settled, not modeled):** nine windows, net
-0.415. Five openings completed at about 0.94 to 0.95 (+0.025 each). Losing windows, each a one-legged
fixed-size cycle after a completed opening: 18:30Z -0.155, 18:55Z -0.20, 19:10Z -0.215. Clean windows: 18:40Z
+0.045, 18:45Z +0.065, 19:05Z +0.045. These nine windows are not in the replay data set and were not replayed.

## 6. Scenario tests on the e2e harness (SIMULATED; prices as live, timing compressed to 5 s wakes)

| scenario | planner result | live / switch-off comparison |
|---|---|---|
| 18:30Z trending, no reversal | one UP add 0.35 x 0.07 (strict); DOWN rungs 0.63 / 0.59 never fill; ends **+0.0005 if DOWN**, +0.0705 if UP. Budget 0.05: -0.010; budget 0.15: -0.0345 | live -0.155; switch off in the harness -0.155 |
| 18:55Z trending | strict, re-priced: adds chase the bid down and never fill, **+0.025 kept**; held: UP 0.44 x 0.05 fills, **+0.003**; budget 0.05 / 0.15: -0.0102 / -0.0322 | live -0.20 |
| partial fill | add fills 0.03 of 0.07; rungs cover exactly 0.03; a lower add is admitted beside one rung; reversal completes; +0.0256 both ways | - |
| repeated reversals | adds on UP, DOWN, DOWN, UP, each completed by rungs; matched 0.67 vs core 0.50; +0.0278 / +0.0378 | - |
| 18:40Z clean | DOWN 0.46 x 0.05 add, completed by UP rungs at <= 0.50; **+0.0274** | live +0.045 with full-size cycles |
| completion safety | one-legged opening (4 paths x 3 settings): orders, places, cancels, steps and payoff identical to switch off | - |
| limits | on every step of every scenario, with all outstanding orders: executor subset-risk check passes, slots <= 2, worst case >= -budget | - |

The 18:55Z opening prices are not in the task record; 0.47 / 0.48 is assumed.

## 7. Scripted walk-through and side-by-side with C103 on identical paths and limits (MODELED, not live)

Script `walkthrough.py`, document `WALKTHROUGH.md`, pinned by `tests/test_l5_btc5m_ww_inventory_walkthrough.py`.
Five paths, each run through the real runner + controller + executor twice: NEW (planner ON, default params) and
the EXISTING C103 controller (c2c8bb95 behaviour: opening state machine + CYCLE ladder + cycle guard LATE 150),
same scripted book, same limits, same fill rule.

- **C1 / C2 / D are fully executable:** they start at 49/51, inside the approved 0.40-0.60 band, with no override.
- **Owner checklist, where to look** (order labels in the tables: `CORE`, `FALLING-SIDE ADD`,
  `REVERSAL PURCHASE (completion)`, `C103 FIXED PAIR LEG`; the last column gives the rule, its value and the
  computed quantity for every refused or reduced purchase):
  1. initial balanced inventory: first row of every executed path (`CORE` 0.47 x 0.50 + 0.48 x 0.50);
  2. progressive falling-side accumulation: C1 / C2 rows 30/70 to 10/90, D rows 37/63 and 30/70;
  3. reversal purchases: C1 rows 40/60 and 70/30, D rows "reversal 1-3";
  4. additional accumulation equal to the core quantity: the "incremental qty / core qty" column, row marked
     **MILESTONE REACHED**, path D. **At the default setting it is not reached** (0.53x after three reversals;
     blocked by `FLOOR`). It is reached with a risk budget: 1.09x at 0.15, 1.00x at the first reversal at 0.40;
  5. beyond the milestone: rows marked **BEYOND MILESTONE** (path D, budget settings, up to 3.12x), stopped by
     the existing `LIMIT:PER_SIDE` (1.20) and `LIMIT:EXPOSURE` (2.00), which downsize the adds;
  6. the market never reverses: C2 (and illustrative B);
  7. exact constraints: last column of every row.
- **A / B (30/70 start): with the approved limits neither controller opens.** The binding constraint is the
  opening band (`open_band` 0.40-0.60: both mids must be inside; refusal `OUTSIDE_OPEN_BAND`), and on path A, by
  the time the book is back inside the band, the opening deadline (`open_by_s` 60; `OPEN_PAST_OPEN_BY`). Neither
  was changed. The illustrative variant widens only the band, through the existing override, so the accumulation
  is visible; it is not a proposal (section 9 evaluates opening admission).

Generated by `analysis/l5/btc5m/winwin_inventory/walkthrough.py` through the real controller code on the e2e harness; pinned by `tests/test_l5_btc5m_ww_inventory_walkthrough.py`. Prices UP/DOWN in cents, one-tick UP book. Both controllers run the SAME scripted path with the SAME limits and live C103 switches (opening state machine ON, cycle profit guard LATE 150, CYCLE); the only difference is `L5_BTC5M_WW_INVENTORY=ON` with `L5_BTC5M_WW_INVENTORY_PARAMS={}` (NEW) against the switch unset (EXISTING C103 = c2c8bb95 behaviour).

**Fill assumption (MODELED):** both opening legs fill in full on the first step after they rest; any other resting maker bid fills in full at its own price on the first 5 s step at which the scripted book has reached or traded through it, never otherwise. Maker fee 0; a taker order fills on submit at its limit and pays 0.11 x q x p x (1 - p), rounded up to the cent. All dollar figures are per window at the live quantities.

### Side-by-side summary (end of window; MODELED)

GROSS payout is what the inventory pays at settlement (quantity x $1 on the winning side). NET profit is gross payout minus everything paid for the inventory. They are different numbers: a 0.50 + 0.50 core pays $0.50 gross and nets $0.025.

| variant | path | controller | orders sent (by kind) | filled orders x qty by kind | final inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure | GROSS payout if UP wins / if DOWN wins (shares x $1) | total all-in cost | NET profit if UP wins / if DOWN wins (gross - cost) | lowest worst case at any step after the core first balanced (every resting order filled adversely) | settled result (MODELED) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| EXECUTABLE | C1 | NEW | 8 (MH_OPEN 2, MH_RUNG 3, MH_WW_ADD 3) | MH_OPEN 2 x 1.00, MH_RUNG 2 x 0.09, MH_WW_ADD 1 x 0.09 | 0.59 / 0.59 | 0.4395 / 0.5069 | 0.59 / 0.0316 | 0.00 / 0.0000 | 0.59 / 0.59 | 0.5584 | 0.0316 / 0.0316 | 0.0000 | **0.0316** (UP) |
| EXECUTABLE | C1 | C103 | 7 (MH_INIT 4, MH_OPEN 2, MH_RUNG 1) | MH_INIT 1 x 0.50, MH_OPEN 2 x 1.00, MH_RUNG 1 x 0.50 | 1.00 / 1.00 | 0.4700 / 0.4950 | 1.00 / 0.0350 | 0.00 / 0.0000 | 1.00 / 1.00 | 0.9650 | 0.0350 / 0.0350 | -0.3050 | **0.0350** (UP) |
| EXECUTABLE | C2 | NEW | 7 (MH_OPEN 2, MH_RUNG 3, MH_WW_ADD 2) | MH_OPEN 2 x 1.00, MH_WW_ADD 1 x 0.09 | 0.59 / 0.50 | 0.4395 / 0.4800 | 0.50 / 0.0403 | 0.09 UP / 0.0396 | 0.59 / 0.50 | 0.4993 | 0.0907 / 0.0007 | 0.0000 | **0.0007** (DOWN) |
| EXECUTABLE | C2 | C103 | 7 (MH_INIT 2, MH_OPEN 2, MH_RUNG 3) | MH_INIT 1 x 0.50, MH_OPEN 2 x 1.00 | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 1.00 / 0.50 | 0.7100 | 0.2900 / -0.2100 | -0.2150 | **-0.2100** (DOWN) |
| EXECUTABLE | A | NEW | 0 (-) | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.00 / 0.00 | 0.0000 | 0.0000 / 0.0000 | - | **0.0000** (UP) |
| EXECUTABLE | A | C103 | 0 (-) | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.00 / 0.00 | 0.0000 | 0.0000 / 0.0000 | - | **0.0000** (UP) |
| EXECUTABLE | B | NEW | 0 (-) | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.00 / 0.00 | 0.0000 | 0.0000 / 0.0000 | - | **0.0000** (DOWN) |
| EXECUTABLE | B | C103 | 0 (-) | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.00 / 0.00 | 0.0000 | 0.0000 / 0.0000 | - | **0.0000** (DOWN) |
| ILLUSTRATIVE | A | NEW | 10 (MH_OPEN 2, MH_RUNG 4, MH_WW_ADD 4) | MH_OPEN 2 x 1.00, MH_RUNG 1 x 0.14, MH_WW_ADD 2 x 0.18 | 0.64 / 0.68 | 0.2559 / 0.6924 | 0.64 / 0.0331 | 0.04 DOWN / 0.0277 | 0.64 / 0.68 | 0.6346 | 0.0054 / 0.0454 | 0.0002 | **0.0054** (UP) |
| ILLUSTRATIVE | A | C103 | 10 (MH_INIT 4, MH_OPEN 2, MH_RUNG 4) | MH_INIT 2 x 1.00, MH_OPEN 2 x 1.00, MH_RUNG 1 x 0.50 | 1.00 / 1.50 | 0.2800 / 0.6467 | 1.00 / 0.0733 | 0.50 DOWN / 0.3233 | 1.00 / 1.50 | 1.2500 | -0.2500 / 0.2500 | -0.3100 | **-0.2500** (UP) |
| ILLUSTRATIVE | B | NEW | 7 (MH_OPEN 2, MH_RUNG 3, MH_WW_ADD 2) | MH_OPEN 2 x 1.00, MH_WW_ADD 1 x 0.14 | 0.64 / 0.50 | 0.2559 / 0.6700 | 0.50 / 0.0370 | 0.14 UP / 0.0358 | 0.64 / 0.50 | 0.4988 | 0.1412 / 0.0012 | 0.0005 | **0.0012** (DOWN) |
| ILLUSTRATIVE | B | C103 | 7 (MH_INIT 2, MH_OPEN 2, MH_RUNG 3) | MH_INIT 1 x 0.50, MH_OPEN 2 x 1.00 | 1.00 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.50 UP / 0.1400 | 1.00 / 0.50 | 0.6150 | 0.3850 / -0.1150 | -0.3100 | **-0.1150** (DOWN) |
| EXECUTABLE (milestone) | D | NEW, default | 19 (MH_OPEN 2, MH_RUNG 13, MH_WW_ADD 4) | MH_OPEN 2 x 1.00, MH_RUNG 8 x 0.25, MH_WW_ADD 4 x 0.28 | 0.75 / 0.78 | 0.4488 / 0.5047 | 0.75 / 0.0348 | 0.03 DOWN / 0.0151 | 0.75 / 0.78 | 0.7303 | 0.0197 / 0.0497 | 0.0000 | **0.0197** (UP) |
| EXECUTABLE (milestone) | D | NEW, W4 replay setting | 19 (MH_OPEN 2, MH_RUNG 13, MH_WW_ADD 4) | MH_OPEN 2 x 1.00, MH_RUNG 8 x 0.55, MH_WW_ADD 4 x 0.61 | 1.05 / 1.11 | 0.4326 / 0.5220 | 1.05 / 0.0477 | 0.06 DOWN / 0.0313 | 1.05 / 1.11 | 1.0336 | 0.0164 / 0.0764 | -0.0328 | **0.0164** (UP) |
| EXECUTABLE (milestone) | D | NEW, largest setting the parameter bounds allow | 14 (MH_OPEN 2, MH_RUNG 8, MH_WW_ADD 4) | MH_OPEN 2 x 1.00, MH_RUNG 7 x 1.50, MH_WW_ADD 4 x 1.62 | 2.00 / 2.12 | 0.4113 / 0.5431 | 2.00 / 0.0912 | 0.12 DOWN / 0.0652 | 2.00 / 2.12 | 1.9740 | 0.0260 / 0.1460 | -0.1900 | **0.0260** (UP) |
| EXECUTABLE (milestone) | D | C103 | 11 (MH_INIT 6, MH_OPEN 2, MH_RUNG 3) | MH_INIT 3 x 1.50, MH_OPEN 2 x 1.00, MH_RUNG 3 x 1.50 | 2.00 / 2.00 | 0.4775 / 0.4950 | 2.00 / 0.0550 | 0.00 / 0.0000 | 2.00 / 2.00 | 1.9450 | 0.0550 / 0.0550 | -0.2150 | **0.0550** (UP) |

### The 5-contract core (gross payout $5 either way): ILLUSTRATIVE ONLY, NOT executable under the approved limits; and its executable scaled-down equivalent

**Executable today:** the core is `open_qty` 0.50 a side = gross payout **$0.50** either way (10% of the $5 target), net +$0.025 at a 0.95 pair. Every executable table in this document is that core.

**5 contracts a side breaks these approved limits (none is changed or proposed here):**

| limit (approved value) | 5-contract core at 49/51 (maker 0.47 / 0.48) | 5-contract core at 30/70 (maker 0.28 / 0.67) |
|---|---|---|
| opening quantity `open_qty` (0.50 a side) | 5.00: 10x | 5.00: 10x |
| per-side cost (1.20) | UP 2.35 (+1.15), DOWN 2.40 (+1.20) | UP 1.40 (+0.20), DOWN 3.35 (+2.15) |
| total exposure (2.00) | 4.75 (+2.75) | 4.75 (+2.75) |
| unmatched / one-leg loss (0.40) while one opening leg has filled alone | up to 2.40 (+2.00) | up to 3.35 (+2.95) |
| window loss (0.50) on the same one-leg state | up to 2.40 (+1.90) | up to 3.35 (+2.85) |
| campaign loss (2.00) | one one-legged opening can exceed it (2.40) | one one-legged opening exceeds it (3.35) |
| daily loss (5.00) | two one-legged openings (4.80) nearly exhaust it | two one-legged openings (6.70) exceed it |
| opening recovery taker max loss (0.10 per order), cycle taker 0.50 qty | a 5-share gap cannot be recovered inside them | same |
| opening band (0.40-0.60) | inside | **outside: no opening at all** |

With the owner's own illustrative prices (5 x 0.30 = $1.50 and 5 x 0.70 = $3.50) the pair costs $5.00 for a $5.00 gross payout: **net $0.00** before any accumulation. The controller's maker opening is 2 ticks under each bid (0.28 / 0.67: $4.75 for $5.00 gross, net +$0.25), if both legs fill.

**Scale-up of the controller-generated paths to a 5-contract core (x10; ILLUSTRATIVE, hand-scaled, NOT a controller run, NOT executable):**

| path | controller | core | incremental quantity filled | final inventory UP / DOWN | GROSS payout if UP / if DOWN | total cost | NET if UP / if DOWN | settles | NET result | no-reversal residual: unmatched quantity and its cost, lost when that side loses |
|---|---|---|---|---|---|---|---|---|---|---|
| C1 | NEW | 5.00 / 5.00 | 1.80 | 5.90 / 5.90 | $5.90 / $5.90 | $5.58 | 0.316 / 0.316 | UP | **0.316** | none |
| C1 | C103 | 5.00 / 5.00 | 10.00 | 10.00 / 10.00 | $10.00 / $10.00 | $9.65 | 0.350 / 0.350 | UP | **0.350** | none |
| C2 | NEW | 5.00 / 5.00 | 0.90 | 5.90 / 5.00 | $5.90 / $5.00 | $4.99 | 0.907 / 0.007 | DOWN | **0.007** | 0.90 UP, cost $0.40 (LOST: UP lost) |
| C2 | C103 | 5.00 / 5.00 | 5.00 | 10.00 / 5.00 | $10.00 / $5.00 | $7.10 | 2.900 / -2.100 | DOWN | **-2.100** | 5.00 UP, cost $2.35 (LOST: UP lost) |
| A (30/70 start, band override) | NEW | 5.00 / 5.00 | 3.20 | 6.40 / 6.80 | $6.40 / $6.80 | $6.35 | 0.054 / 0.454 | UP | **0.054** | 0.40 DOWN, cost $0.28 (LOST: DOWN lost) |
| A (30/70 start, band override) | C103 | 5.00 / 5.00 | 15.00 | 10.00 / 15.00 | $10.00 / $15.00 | $12.50 | -2.500 / 2.500 | UP | **-2.500** | 5.00 DOWN, cost $3.23 (LOST: DOWN lost) |
| B (30/70 start, band override) | NEW | 5.00 / 5.00 | 1.40 | 6.40 / 5.00 | $6.40 / $5.00 | $4.99 | 1.412 / 0.012 | DOWN | **0.012** | 1.40 UP, cost $0.36 (LOST: UP lost) |
| B (30/70 start, band override) | C103 | 5.00 / 5.00 | 5.00 | 10.00 / 5.00 | $10.00 / $5.00 | $6.15 | 3.850 / -1.150 | DOWN | **-1.150** | 5.00 UP, cost $1.40 (LOST: UP lost) |

At 10x the no-reversal loss of the existing C103 controller is $2.10 (C2) and $1.15 (30/70 start) per window; the new controller at its default setting stays at +$0.007 / +$0.012, because its falling-side purchases (0.9 to 1.4 contracts) are sized to what the $0.25 core lock can pay for.

### EXECUTABLE (approved limits unchanged, opening band 0.40-0.60, no override)

#### Path C1: 49/51 -> 30/70 -> 20/80 -> 10/90 -> 40/60 (reversal) -> 70/30

##### NEW controller (planner ON, default params)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-40 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.47)) is 5 ticks under the bid 0.50 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.46)) is 5 ticks under the bid 0.49 > max_depth_ticks 4 |
| 30/70 (40-60 s) | FALLING-SIDE ADD: UP 0.27 x 0.09 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0007 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.66)) is 24 ticks under the bid 0.69 > max_depth_ticks 4<br>UP add sized by FLOOR: floor 0.000000, room above it 0.0250 / price 0.27 x clip_frac 1 = 0.09 shares |
| 20/80 (60-80 s) | REVERSAL PURCHASE (completion): DOWN 0.71 x 0.05 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.67 x 0.04 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.27 x 0.09 | 0.59 / 0.50 | 0.4395 / 0.4800 | 0.50 / 0.0403 | 0.09 UP / 0.0396 | 0.0907 / 0.0007 | 0.0007 | 0.09 / 1.00 = 0.09x | UP add refused FLOOR: floor 0.000000, room above it 0.0007 / price 0.17 = 0.00 shares < venue minimum 0.01 |
| 10/90 (80-100 s) | FALLING-SIDE ADD: UP 0.07 x 0.01 maker (MH_WW_ADD) | none | 0.59 / 0.50 | 0.4395 / 0.4800 | 0.50 / 0.0403 | 0.09 UP / 0.0396 | 0.0907 / 0.0007 | 0.0000 | 0.09 / 1.00 = 0.09x | UP add sized by FLOOR: floor 0.000000, room above it 0.0007 / price 0.07 x clip_frac 1 = 0.01 shares |
| 40/60 (reversal) (100-125 s) | REVERSAL PURCHASE (completion): DOWN 0.59 x 0.04 maker (MH_RUNG) | REVERSAL PURCHASE (completion): DOWN 0.71 x 0.05 | 0.59 / 0.55 | 0.4395 / 0.5009 | 0.55 / 0.0328 | 0.04 UP / 0.0176 | 0.0552 / 0.0152 | 0.0152 | 0.14 / 1.00 = 0.14x | UP add refused NOT_FALLEN: add price 0.24 (= min(bid - 2, side cost key 0.2700 - 3 ticks, pair cap 0.37)) is 16 ticks under the bid 0.40 > max_depth_ticks 4 |
| 70/30 (125-300 s) | FALLING-SIDE ADD: DOWN 0.26 x 0.12 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.59 x 0.04 | 0.59 / 0.59 | 0.4395 / 0.5069 | 0.59 / 0.0316 | 0.00 / 0.0000 | 0.0316 / 0.0316 | 0.0316 | 0.18 / 1.00 = 0.18x | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>DOWN add sized by FLOOR: floor 0.000000, room above it 0.0316 / price 0.26 x clip_frac 1 = 0.12 shares<br>UP add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>UP add refused NOT_FALLEN: add price 0.40 (= min(bid - 2, side cost key 0.4395 - 3 ticks, pair cap 0.67)) is 30 ticks under the bid 0.70 > max_depth_ticks 4 |

Settles UP (MODELED): **0.0316**. Orders sent: 8, post-only: 8, taker: 0, taker fees 0.0000.

##### EXISTING C103 controller (planner switch unset)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-40 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN)<br>C103 FIXED PAIR LEG: UP 0.47 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.48 x 0.50 maker (MH_INIT) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.2150 | 0.00 / 1.00 = 0.00x | none |
| 30/70 (40-60 s) | REVERSAL PURCHASE (completion): DOWN 0.51 x 0.50 maker (MH_RUNG) | C103 FIXED PAIR LEG: UP 0.47 x 0.50 | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | none |
| 20/80 (60-80 s) | none | none | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | LADDER_DOWN@0.20: COMPLETION_UNREACHABLE |
| 10/90 (80-100 s) | none | none | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | LADDER_DOWN@0.10: COMPLETION_UNREACHABLE |
| 40/60 (reversal) (100-125 s) | none | none | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | none |
| 70/30 (125-300 s) | C103 FIXED PAIR LEG: UP 0.68 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.27 x 0.50 maker (MH_INIT) | REVERSAL PURCHASE (completion): DOWN 0.51 x 0.50 | 1.00 / 1.00 | 0.4700 / 0.4950 | 1.00 / 0.0350 | 0.00 / 0.0000 | 0.0350 / 0.0350 | 0.0350 | 1.00 / 1.00 = 1.00x **MILESTONE REACHED** | CYCLE_BLOCKED:CYCLE_PROFIT_GUARD:LATE_WINDOW<br>INIT: CYCLE_PROFIT_GUARD:LATE_WINDOW |

Settles UP (MODELED): **0.0350**. Orders sent: 7, post-only: 7, taker: 0, taker fees 0.0000.

#### Path C2: 49/51 -> 30/70 -> 20/80 -> 10/90 (no reversal, to the close)

##### NEW controller (planner ON, default params)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-40 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.47)) is 5 ticks under the bid 0.50 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.46)) is 5 ticks under the bid 0.49 > max_depth_ticks 4 |
| 30/70 (40-60 s) | FALLING-SIDE ADD: UP 0.27 x 0.09 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0007 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.66)) is 24 ticks under the bid 0.69 > max_depth_ticks 4<br>UP add sized by FLOOR: floor 0.000000, room above it 0.0250 / price 0.27 x clip_frac 1 = 0.09 shares |
| 20/80 (60-80 s) | REVERSAL PURCHASE (completion): DOWN 0.71 x 0.05 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.67 x 0.04 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.27 x 0.09 | 0.59 / 0.50 | 0.4395 / 0.4800 | 0.50 / 0.0403 | 0.09 UP / 0.0396 | 0.0907 / 0.0007 | 0.0007 | 0.09 / 1.00 = 0.09x | UP add refused FLOOR: floor 0.000000, room above it 0.0007 / price 0.17 = 0.00 shares < venue minimum 0.01 |
| 10/90 (no reversal, to the close) (80-300 s) | FALLING-SIDE ADD: UP 0.07 x 0.01 maker (MH_WW_ADD)<br>REVERSAL PURCHASE (completion): DOWN 0.67 x 0.04 maker (MH_RUNG) | none | 0.59 / 0.50 | 0.4395 / 0.4800 | 0.50 / 0.0403 | 0.09 UP / 0.0396 | 0.0907 / 0.0007 | 0.0007 | 0.09 / 1.00 = 0.09x | UP add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>UP add sized by FLOOR: floor 0.000000, room above it 0.0007 / price 0.07 x clip_frac 1 = 0.01 shares |

Settles DOWN (MODELED): **0.0007**. Orders sent: 7, post-only: 7, taker: 0, taker fees 0.0000.

##### EXISTING C103 controller (planner switch unset)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-40 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN)<br>C103 FIXED PAIR LEG: UP 0.47 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.48 x 0.50 maker (MH_INIT) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.2150 | 0.00 / 1.00 = 0.00x | none |
| 30/70 (40-60 s) | REVERSAL PURCHASE (completion): DOWN 0.51 x 0.50 maker (MH_RUNG) | C103 FIXED PAIR LEG: UP 0.47 x 0.50 | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | none |
| 20/80 (60-80 s) | none | none | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | LADDER_DOWN@0.20: COMPLETION_UNREACHABLE |
| 10/90 (no reversal, to the close) (80-300 s) | REVERSAL PURCHASE (completion): DOWN 0.51 x 0.25 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.47 x 0.25 maker (MH_RUNG) | none | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | LADDER_DOWN: CUTOFF_OR_REMAINING_TIME<br>LADDER_DOWN@0.10: COMPLETION_UNREACHABLE |

Settles DOWN (MODELED): **-0.2100**. Orders sent: 7, post-only: 7, taker: 0, taker fees 0.0000.

#### Path A: 30/70 -> 20/80 -> 10/90 -> 40/60 (reversal) -> 70/30

##### NEW controller (planner ON, default params)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND |
| 20/80 (40-60 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND |
| 10/90 (60-85 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND<br>OPEN_PAST_OPEN_BY |
| 40/60 (reversal) (85-115 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPEN_PAST_OPEN_BY |
| 70/30 (115-300 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPEN_PAST_OPEN_BY |

Settles UP (MODELED): **0.0000**. Orders sent: 0, post-only: 0, taker: 0, taker fees 0.0000.

##### EXISTING C103 controller (planner switch unset)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND |
| 20/80 (40-60 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND |
| 10/90 (60-85 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND<br>OPEN_PAST_OPEN_BY |
| 40/60 (reversal) (85-115 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPEN_PAST_OPEN_BY |
| 70/30 (115-300 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPEN_PAST_OPEN_BY |

Settles UP (MODELED): **0.0000**. Orders sent: 0, post-only: 0, taker: 0, taker fees 0.0000.

#### Path B: 30/70 -> 20/80 -> 10/90 (no reversal, to the close)

##### NEW controller (planner ON, default params)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND |
| 20/80 (40-60 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND |
| 10/90 (no reversal, to the close) (60-300 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND<br>OPEN_PAST_OPEN_BY |

Settles DOWN (MODELED): **0.0000**. Orders sent: 0, post-only: 0, taker: 0, taker fees 0.0000.

##### EXISTING C103 controller (planner switch unset)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND |
| 20/80 (40-60 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND |
| 10/90 (no reversal, to the close) (60-300 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | - | OPENING:OUTSIDE_OPEN_BAND<br>OPEN_PAST_OPEN_BY |

Settles DOWN (MODELED): **0.0000**. Orders sent: 0, post-only: 0, taker: 0, taker fees 0.0000.

### ILLUSTRATIVE VARIANT (opening band widened to 0.20-0.80 for the illustration ONLY; not proposed, not approved; every other limit unchanged)

#### Path A: 30/70 -> 20/80 -> 10/90 -> 40/60 (reversal) -> 70/30

##### NEW controller (planner ON, default params)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | CORE: UP 0.28 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.67 x 0.50 maker (MH_OPEN) | CORE: UP 0.28 x 0.50<br>CORE: DOWN 0.67 x 0.50 | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.64 (= min(bid - 2, side cost key 0.6700 - 3 ticks, pair cap 0.66)) is 5 ticks under the bid 0.69 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.25 (= min(bid - 2, side cost key 0.2800 - 3 ticks, pair cap 0.27)) is 5 ticks under the bid 0.30 > max_depth_ticks 4 |
| 20/80 (40-60 s) | FALLING-SIDE ADD: UP 0.17 x 0.14 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0012 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.64 (= min(bid - 2, side cost key 0.6700 - 3 ticks, pair cap 0.76)) is 15 ticks under the bid 0.79 > max_depth_ticks 4<br>UP add sized by FLOOR: floor 0.000000, room above it 0.0250 / price 0.17 x clip_frac 1 = 0.14 shares |
| 10/90 (60-85 s) | REVERSAL PURCHASE (completion): DOWN 0.81 x 0.14 maker (MH_RUNG)<br>FALLING-SIDE ADD: UP 0.07 x 0.01 maker (MH_WW_ADD) | FALLING-SIDE ADD: UP 0.17 x 0.14 | 0.64 / 0.50 | 0.2559 / 0.6700 | 0.50 / 0.0370 | 0.14 UP / 0.0358 | 0.1412 / 0.0012 | 0.0005 | 0.14 / 1.00 = 0.14x | UP add sized by FLOOR: floor 0.000000, room above it 0.0012 / price 0.07 x clip_frac 1 = 0.01 shares |
| 40/60 (reversal) (85-115 s) | FALLING-SIDE ADD: DOWN 0.56 x 0.04 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.81 x 0.14 | 0.64 / 0.64 | 0.2559 / 0.7006 | 0.64 / 0.0278 | 0.00 / 0.0000 | 0.0278 / 0.0278 | 0.0054 | 0.28 / 1.00 = 0.28x | DOWN add sized by FLOOR: floor 0.000000, room above it 0.0278 / price 0.56 x clip_frac 1 = 0.04 shares<br>UP add refused NOT_FALLEN: add price 0.22 (= min(bid - 2, side cost key 0.2559 - 3 ticks, pair cap 0.37)) is 18 ticks under the bid 0.40 > max_depth_ticks 4 |
| 70/30 (115-300 s) | REVERSAL PURCHASE (completion): UP 0.42 x 0.04 maker (MH_RUNG)<br>FALLING-SIDE ADD: DOWN 0.26 x 0.02 maker (MH_WW_ADD)<br>REVERSAL PURCHASE (completion): UP 0.42 x 0.02 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.38 x 0.02 maker (MH_RUNG) | FALLING-SIDE ADD: DOWN 0.56 x 0.04 | 0.64 / 0.68 | 0.2559 / 0.6924 | 0.64 / 0.0331 | 0.04 DOWN / 0.0277 | 0.0054 / 0.0454 | 0.0054 | 0.32 / 1.00 = 0.32x | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>DOWN add sized by FLOOR: floor 0.000000, room above it 0.0054 / price 0.26 x clip_frac 1 = 0.02 shares |

Settles UP (MODELED): **0.0054**. Orders sent: 10, post-only: 10, taker: 0, taker fees 0.0000.

##### EXISTING C103 controller (planner switch unset)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | CORE: UP 0.28 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.67 x 0.50 maker (MH_OPEN)<br>C103 FIXED PAIR LEG: UP 0.28 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.67 x 0.50 maker (MH_INIT) | CORE: UP 0.28 x 0.50<br>CORE: DOWN 0.67 x 0.50 | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.3100 | 0.00 / 1.00 = 0.00x | none |
| 20/80 (40-60 s) | REVERSAL PURCHASE (completion): DOWN 0.70 x 0.50 maker (MH_RUNG) | C103 FIXED PAIR LEG: UP 0.28 x 0.50 | 1.00 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.50 UP / 0.1400 | 0.3850 / -0.1150 | -0.1150 | 0.50 / 1.00 = 0.50x | none |
| 10/90 (60-85 s) | none | none | 1.00 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.50 UP / 0.1400 | 0.3850 / -0.1150 | -0.1150 | 0.50 / 1.00 = 0.50x | none |
| 40/60 (reversal) (85-115 s) | C103 FIXED PAIR LEG: UP 0.38 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.57 x 0.50 maker (MH_INIT) | REVERSAL PURCHASE (completion): DOWN 0.70 x 0.50 | 1.00 / 1.00 | 0.2800 / 0.6850 | 1.00 / 0.0350 | 0.00 / 0.0000 | 0.0350 / 0.0350 | -0.2500 | 1.00 / 1.00 = 1.00x **MILESTONE REACHED** | none |
| 70/30 (115-300 s) | REVERSAL PURCHASE (completion): UP 0.41 x 0.50 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.41 x 0.25 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.37 x 0.25 maker (MH_RUNG) | C103 FIXED PAIR LEG: DOWN 0.57 x 0.50 | 1.00 / 1.50 | 0.2800 / 0.6467 | 1.00 / 0.0733 | 0.50 DOWN / 0.3233 | -0.2500 / 0.2500 | -0.2500 | 1.50 / 1.00 = 1.50x **BEYOND MILESTONE** | LADDER_DOWN: CUTOFF_OR_REMAINING_TIME<br>LADDER_DOWN@0.29: COMPLETION_UNREACHABLE |

Settles UP (MODELED): **-0.2500**. Orders sent: 10, post-only: 10, taker: 0, taker fees 0.0000.

#### Path B: 30/70 -> 20/80 -> 10/90 (no reversal, to the close)

##### NEW controller (planner ON, default params)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | CORE: UP 0.28 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.67 x 0.50 maker (MH_OPEN) | CORE: UP 0.28 x 0.50<br>CORE: DOWN 0.67 x 0.50 | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.64 (= min(bid - 2, side cost key 0.6700 - 3 ticks, pair cap 0.66)) is 5 ticks under the bid 0.69 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.25 (= min(bid - 2, side cost key 0.2800 - 3 ticks, pair cap 0.27)) is 5 ticks under the bid 0.30 > max_depth_ticks 4 |
| 20/80 (40-60 s) | FALLING-SIDE ADD: UP 0.17 x 0.14 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0012 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.64 (= min(bid - 2, side cost key 0.6700 - 3 ticks, pair cap 0.76)) is 15 ticks under the bid 0.79 > max_depth_ticks 4<br>UP add sized by FLOOR: floor 0.000000, room above it 0.0250 / price 0.17 x clip_frac 1 = 0.14 shares |
| 10/90 (no reversal, to the close) (60-300 s) | REVERSAL PURCHASE (completion): DOWN 0.81 x 0.14 maker (MH_RUNG)<br>FALLING-SIDE ADD: UP 0.07 x 0.01 maker (MH_WW_ADD)<br>REVERSAL PURCHASE (completion): DOWN 0.81 x 0.07 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.77 x 0.07 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.17 x 0.14 | 0.64 / 0.50 | 0.2559 / 0.6700 | 0.50 / 0.0370 | 0.14 UP / 0.0358 | 0.1412 / 0.0012 | 0.0012 | 0.14 / 1.00 = 0.14x | UP add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>UP add sized by FLOOR: floor 0.000000, room above it 0.0012 / price 0.07 x clip_frac 1 = 0.01 shares |

Settles DOWN (MODELED): **0.0012**. Orders sent: 7, post-only: 7, taker: 0, taker fees 0.0000.

##### EXISTING C103 controller (planner switch unset)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | CORE: UP 0.28 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.67 x 0.50 maker (MH_OPEN)<br>C103 FIXED PAIR LEG: UP 0.28 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.67 x 0.50 maker (MH_INIT) | CORE: UP 0.28 x 0.50<br>CORE: DOWN 0.67 x 0.50 | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.3100 | 0.00 / 1.00 = 0.00x | none |
| 20/80 (40-60 s) | REVERSAL PURCHASE (completion): DOWN 0.70 x 0.50 maker (MH_RUNG) | C103 FIXED PAIR LEG: UP 0.28 x 0.50 | 1.00 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.50 UP / 0.1400 | 0.3850 / -0.1150 | -0.1150 | 0.50 / 1.00 = 0.50x | none |
| 10/90 (no reversal, to the close) (60-300 s) | REVERSAL PURCHASE (completion): DOWN 0.70 x 0.25 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.66 x 0.25 maker (MH_RUNG) | none | 1.00 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.50 UP / 0.1400 | 0.3850 / -0.1150 | -0.1150 | 0.50 / 1.00 = 0.50x | LADDER_DOWN: CUTOFF_OR_REMAINING_TIME |

Settles DOWN (MODELED): **-0.1150**. Orders sent: 7, post-only: 7, taker: 0, taker fees 0.0000.

### MILESTONE: additional accumulation equal to the core quantity, and beyond (EXECUTABLE path D: 49/51 with repeated reversals; existing C103 limits unchanged; three planner settings)

Core = the opening pair (0.50 + 0.50 shares). The milestone is incremental filled quantity (adds + their completions) equal to the core quantity (1.00x). Path: 49/51 -> 37/63 -> 30/70 -> 49/51 (reversal 1) -> 61/39 -> 68/32 -> 49/51 (reversal 2) -> 37/63 -> 30/70 -> 49/51 (reversal 3) -> 61/39 -> 68/32 -> 49/51 -> 70/30 to the close.

#### Path D, NEW controller, planner setting: default (floor 0: never give back the matched lock)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-30 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.47)) is 5 ticks under the bid 0.50 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.46)) is 5 ticks under the bid 0.49 > max_depth_ticks 4 |
| 37/63 (30-40 s) | FALLING-SIDE ADD: UP 0.34 x 0.07 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0012 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.59)) is 17 ticks under the bid 0.62 > max_depth_ticks 4<br>UP add sized by FLOOR: floor 0.000000, room above it 0.0250 / price 0.34 x clip_frac 1 = 0.07 shares |
| 30/70 (40-50 s) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.04 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.03 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.34 x 0.07 | 0.57 / 0.50 | 0.4540 / 0.4800 | 0.50 / 0.0330 | 0.07 UP / 0.0318 | 0.0712 / 0.0012 | 0.0012 | 0.07 / 1.00 = 0.07x | UP add refused FLOOR: floor 0.000000, room above it 0.0012 / price 0.27 = 0.00 shares < venue minimum 0.01 |
| 49/51 (reversal 1) (50-60 s) | FALLING-SIDE ADD: DOWN 0.46 x 0.06 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.04<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.03 | 0.57 / 0.57 | 0.4540 / 0.4975 | 0.57 / 0.0276 | 0.00 / 0.0000 | 0.0276 / 0.0276 | 0.0000 | 0.14 / 1.00 = 0.14x | DOWN add sized by FLOOR: floor 0.000000, room above it 0.0276 / price 0.46 x clip_frac 1 = 0.06 shares<br>UP add refused NOT_FALLEN: add price 0.42 (= min(bid - 2, side cost key 0.4540 - 3 ticks, pair cap 0.46)) is 7 ticks under the bid 0.49 > max_depth_ticks 4 |
| 61/39 (60-70 s) | REVERSAL PURCHASE (completion): UP 0.52 x 0.03 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.48 x 0.03 maker (MH_RUNG) | FALLING-SIDE ADD: DOWN 0.46 x 0.06 | 0.57 / 0.63 | 0.4540 / 0.4940 | 0.57 / 0.0296 | 0.06 DOWN / 0.0296 | 0.0000 / 0.0600 | 0.0000 | 0.20 / 1.00 = 0.20x | DOWN add refused FLOOR: floor 0.000000, room above it 0.0000 / price 0.35 = 0.00 shares < venue minimum 0.01 |
| 68/32 (70-80 s) | none | none | 0.57 / 0.63 | 0.4540 / 0.4940 | 0.57 / 0.0296 | 0.06 DOWN / 0.0296 | 0.0000 / 0.0600 | 0.0000 | 0.20 / 1.00 = 0.20x | DOWN add refused FLOOR: floor 0.000000, room above it 0.0000 / price 0.28 = 0.00 shares < venue minimum 0.01 |
| 49/51 (reversal 2) (80-90 s) | REVERSAL PURCHASE (completion): UP 0.49 x 0.02 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.48 x 0.01 maker (MH_RUNG) | REVERSAL PURCHASE (completion): UP 0.52 x 0.03 | 0.60 / 0.63 | 0.4573 / 0.4940 | 0.60 / 0.0292 | 0.03 DOWN / 0.0148 | 0.0144 / 0.0444 | 0.0144 | 0.23 / 1.00 = 0.23x | DOWN add refused NOT_FALLEN: add price 0.43 (= min(bid - 2, side cost key 0.4600 - 3 ticks, pair cap 0.47)) is 7 ticks under the bid 0.50 > max_depth_ticks 4 |
| 37/63 (90-100 s) | FALLING-SIDE ADD: UP 0.34 x 0.08 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): UP 0.49 x 0.02<br>REVERSAL PURCHASE (completion): UP 0.48 x 0.01 | 0.63 / 0.63 | 0.4587 / 0.4940 | 0.63 / 0.0298 | 0.00 / 0.0000 | 0.0298 / 0.0298 | 0.0026 | 0.26 / 1.00 = 0.26x | DOWN add refused NOT_FALLEN: add price 0.46 (= min(bid - 2, side cost key 0.4940 - 3 ticks, pair cap 0.59)) is 16 ticks under the bid 0.62 > max_depth_ticks 4<br>UP add sized by FLOOR: floor 0.000000, room above it 0.0298 / price 0.34 x clip_frac 1 = 0.08 shares |
| 30/70 (100-110 s) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.04 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.04 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.34 x 0.08 | 0.71 / 0.63 | 0.4454 / 0.4940 | 0.63 / 0.0382 | 0.08 UP / 0.0356 | 0.0826 / 0.0026 | 0.0026 | 0.34 / 1.00 = 0.34x | UP add refused FLOOR: floor 0.000000, room above it 0.0026 / price 0.27 = 0.00 shares < venue minimum 0.01 |
| 49/51 (reversal 3) (110-120 s) | FALLING-SIDE ADD: DOWN 0.47 x 0.07 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.04<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.04 | 0.71 / 0.71 | 0.4454 / 0.5082 | 0.71 / 0.0330 | 0.00 / 0.0000 | 0.0330 / 0.0330 | 0.0001 | 0.42 / 1.00 = 0.42x | DOWN add sized by FLOOR: floor 0.000000, room above it 0.0330 / price 0.47 x clip_frac 1 = 0.07 shares<br>UP add refused NOT_FALLEN: add price 0.41 (= min(bid - 2, side cost key 0.4454 - 3 ticks, pair cap 0.46)) is 8 ticks under the bid 0.49 > max_depth_ticks 4 |
| 61/39 (120-130 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.04 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.03 maker (MH_RUNG) | FALLING-SIDE ADD: DOWN 0.47 x 0.07 | 0.71 / 0.78 | 0.4454 / 0.5047 | 0.71 / 0.0354 | 0.07 DOWN / 0.0353 | 0.0001 / 0.0701 | 0.0001 | 0.49 / 1.00 = 0.49x | DOWN add refused FLOOR: floor 0.000000, room above it 0.0001 / price 0.35 = 0.00 shares < venue minimum 0.01 |
| 68/32 (130-140 s) | none | none | 0.71 / 0.78 | 0.4454 / 0.5047 | 0.71 / 0.0354 | 0.07 DOWN / 0.0353 | 0.0001 / 0.0701 | 0.0001 | 0.49 / 1.00 = 0.49x | DOWN add refused FLOOR: floor 0.000000, room above it 0.0001 / price 0.28 = 0.00 shares < venue minimum 0.01 |
| 49/51 (140-200 s) | REVERSAL PURCHASE (completion): UP 0.49 x 0.02 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.01 maker (MH_RUNG) | REVERSAL PURCHASE (completion): UP 0.51 x 0.04 | 0.75 / 0.78 | 0.4488 / 0.5047 | 0.75 / 0.0348 | 0.03 DOWN / 0.0151 | 0.0197 / 0.0497 | 0.0197 | 0.53 / 1.00 = 0.53x | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>DOWN add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.47)) is 6 ticks under the bid 0.50 > max_depth_ticks 4 |
| 70/30 to the close (200-300 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.02 maker (MH_RUNG) | none | 0.75 / 0.78 | 0.4488 / 0.5047 | 0.75 / 0.0348 | 0.03 DOWN / 0.0151 | 0.0197 / 0.0497 | 0.0197 | 0.53 / 1.00 = 0.53x | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left |

Settles UP (MODELED): **0.0197**. Orders sent: 19, post-only: 19, taker: 0, taker fees 0.0000.

#### Path D, NEW controller, planner setting: W4 replay setting: risk_budget_usd 0.15, clip_frac 0.34, hold_ticks 3 (NOT proposed)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-30 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.47)) is 5 ticks under the bid 0.50 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.46)) is 5 ticks under the bid 0.49 > max_depth_ticks 4 |
| 37/63 (30-40 s) | FALLING-SIDE ADD: UP 0.34 x 0.17 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.0328 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.59)) is 17 ticks under the bid 0.62 > max_depth_ticks 4<br>UP add sized by FLOOR: floor -0.150000, room above it 0.1750 / price 0.34 x clip_frac 0.34 = 0.17 shares |
| 30/70 (40-50 s) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.09 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.08 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.34 x 0.17 | 0.67 / 0.50 | 0.4370 / 0.4800 | 0.50 / 0.0415 | 0.17 UP / 0.0743 | 0.1372 / -0.0328 | -0.0328 | 0.17 / 1.00 = 0.17x | UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.27 would take the worst case below the retained lock |
| 49/51 (reversal 1) (50-60 s) | FALLING-SIDE ADD: DOWN 0.47 x 0.13 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.09<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.08 | 0.67 / 0.67 | 0.4370 / 0.5158 | 0.67 / 0.0316 | 0.00 / 0.0000 | 0.0316 / 0.0316 | -0.0295 | 0.34 / 1.00 = 0.34x | DOWN add sized by FLOOR: floor -0.150000, room above it 0.1816 / price 0.47 x clip_frac 0.34 = 0.13 shares<br>UP add refused NOT_FALLEN: add price 0.40 (= min(bid - 2, side cost key 0.4370 - 3 ticks, pair cap 0.46)) is 9 ticks under the bid 0.49 > max_depth_ticks 4 |
| 61/39 (60-70 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.07 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.06 maker (MH_RUNG) | FALLING-SIDE ADD: DOWN 0.47 x 0.13 | 0.67 / 0.80 | 0.4370 / 0.5084 | 0.67 / 0.0366 | 0.13 DOWN / 0.0661 | -0.0295 / 0.1005 | -0.0295 | 0.47 / 1.00 = 0.47x | DOWN add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.35 would take the worst case below the retained lock |
| 68/32 (70-80 s) | none | none | 0.67 / 0.80 | 0.4370 / 0.5084 | 0.67 / 0.0366 | 0.13 DOWN / 0.0661 | -0.0295 / 0.1005 | -0.0295 | 0.47 / 1.00 = 0.47x | DOWN add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.28 would take the worst case below the retained lock |
| 49/51 (reversal 2) (80-90 s) | REVERSAL PURCHASE (completion): UP 0.49 x 0.03 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.03 maker (MH_RUNG) | REVERSAL PURCHASE (completion): UP 0.51 x 0.07 | 0.74 / 0.80 | 0.4439 / 0.5084 | 0.74 / 0.0353 | 0.06 DOWN / 0.0305 | 0.0048 / 0.0648 | 0.0048 | 0.54 / 1.00 = 0.54x | DOWN add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.47)) is 6 ticks under the bid 0.50 > max_depth_ticks 4 |
| 37/63 (90-100 s) | FALLING-SIDE ADD: UP 0.34 x 0.18 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): UP 0.49 x 0.03<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.03 | 0.80 / 0.80 | 0.4466 / 0.5084 | 0.80 / 0.0360 | 0.00 / 0.0000 | 0.0360 / 0.0360 | -0.0252 | 0.60 / 1.00 = 0.60x | DOWN add refused NOT_FALLEN: add price 0.47 (= min(bid - 2, side cost key 0.5084 - 3 ticks, pair cap 0.59)) is 15 ticks under the bid 0.62 > max_depth_ticks 4<br>UP add sized by FLOOR: floor -0.150000, room above it 0.1860 / price 0.34 x clip_frac 0.34 = 0.18 shares |
| 30/70 (100-110 s) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.09 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.09 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.34 x 0.18 | 0.98 / 0.80 | 0.4270 / 0.5084 | 0.80 / 0.0517 | 0.18 UP / 0.0769 | 0.1548 / -0.0252 | -0.0252 | 0.78 / 1.00 = 0.78x | UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.27 would take the worst case below the retained lock |
| 49/51 (reversal 3) (110-120 s) | FALLING-SIDE ADD: DOWN 0.47 x 0.13 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.09<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.09 | 0.98 / 0.98 | 0.4270 / 0.5289 | 0.98 / 0.0432 | 0.00 / 0.0000 | 0.0432 / 0.0432 | -0.0179 | 0.96 / 1.00 = 0.96x | DOWN add sized by FLOOR: floor -0.150000, room above it 0.1932 / price 0.47 x clip_frac 0.34 = 0.13 shares<br>UP add refused NOT_FALLEN: add price 0.39 (= min(bid - 2, side cost key 0.4270 - 3 ticks, pair cap 0.46)) is 10 ticks under the bid 0.49 > max_depth_ticks 4 |
| 61/39 (120-130 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.07 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.06 maker (MH_RUNG) | FALLING-SIDE ADD: DOWN 0.47 x 0.13 | 0.98 / 1.11 | 0.4270 / 0.5220 | 0.98 / 0.0500 | 0.13 DOWN / 0.0679 | -0.0179 / 0.1121 | -0.0179 | 1.09 / 1.00 = 1.09x **MILESTONE REACHED** | DOWN add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.35 would take the worst case below the retained lock |
| 68/32 (130-140 s) | none | none | 0.98 / 1.11 | 0.4270 / 0.5220 | 0.98 / 0.0500 | 0.13 DOWN / 0.0679 | -0.0179 / 0.1121 | -0.0179 | 1.09 / 1.00 = 1.09x **BEYOND MILESTONE** | DOWN add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.28 would take the worst case below the retained lock |
| 49/51 (140-200 s) | REVERSAL PURCHASE (completion): UP 0.49 x 0.03 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.03 maker (MH_RUNG) | REVERSAL PURCHASE (completion): UP 0.51 x 0.07 | 1.05 / 1.11 | 0.4326 / 0.5220 | 1.05 / 0.0477 | 0.06 DOWN / 0.0313 | 0.0164 / 0.0764 | 0.0164 | 1.16 / 1.00 = 1.16x **BEYOND MILESTONE** | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>DOWN add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.47)) is 6 ticks under the bid 0.50 > max_depth_ticks 4 |
| 70/30 to the close (200-300 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.03 maker (MH_RUNG) | none | 1.05 / 1.11 | 0.4326 / 0.5220 | 1.05 / 0.0477 | 0.06 DOWN / 0.0313 | 0.0164 / 0.0764 | 0.0164 | 1.16 / 1.00 = 1.16x **BEYOND MILESTONE** | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left |

Settles UP (MODELED): **0.0164**. Orders sent: 19, post-only: 19, taker: 0, taker fees 0.0000.

#### Path D, NEW controller, planner setting: largest setting the parameter bounds allow: risk_budget_usd 0.40 (= the unmatched limit), clip_frac 1, clip_max_qty 0.50, max_adds 20 (NOT proposed)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-30 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.47)) is 5 ticks under the bid 0.50 > max_depth_ticks 4<br>UP add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.46)) is 5 ticks under the bid 0.49 > max_depth_ticks 4 |
| 37/63 (30-40 s) | FALLING-SIDE ADD: UP 0.34 x 0.50 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.1450 | 0.00 / 1.00 = 0.00x | DOWN add refused NOT_FALLEN: add price 0.45 (= min(bid - 2, side cost key 0.4800 - 3 ticks, pair cap 0.59)) is 17 ticks under the bid 0.62 > max_depth_ticks 4<br>UP add at clip_max_qty 0.50 (floor -0.400000, room 0.4250) |
| 30/70 (40-50 s) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.25 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.25 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.34 x 0.50 | 1.00 / 0.50 | 0.4050 / 0.4800 | 0.50 / 0.0575 | 0.50 UP / 0.2025 | 0.3550 / -0.1450 | -0.1450 | 0.50 / 1.00 = 0.50x | UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.27 would take the worst case below the retained lock |
| 49/51 (reversal 1) (50-60 s) | FALLING-SIDE ADD: DOWN 0.47 x 0.50 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.25<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.25 | 1.00 / 1.00 | 0.4050 / 0.5500 | 1.00 / 0.0450 | 0.00 / 0.0000 | 0.0450 / 0.0450 | -0.1900 | 1.00 / 1.00 = 1.00x **MILESTONE REACHED** | DOWN add at clip_max_qty 0.50 (floor -0.400000, room 0.4450)<br>UP add refused NOT_FALLEN: add price 0.37 (= min(bid - 2, side cost key 0.4050 - 3 ticks, pair cap 0.46)) is 12 ticks under the bid 0.49 > max_depth_ticks 4 |
| 61/39 (60-70 s) | REVERSAL PURCHASE (completion): UP 0.51 x 0.25 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.25 maker (MH_RUNG) | FALLING-SIDE ADD: DOWN 0.47 x 0.50 | 1.00 / 1.50 | 0.4050 / 0.5233 | 1.00 / 0.0717 | 0.50 DOWN / 0.2617 | -0.1900 / 0.3100 | -0.1900 | 1.50 / 1.00 = 1.50x **BEYOND MILESTONE** | DOWN add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.35 would take the worst case below the retained lock |
| 68/32 (70-80 s) | none | none | 1.00 / 1.50 | 0.4050 / 0.5233 | 1.00 / 0.0717 | 0.50 DOWN / 0.2617 | -0.1900 / 0.3100 | -0.1900 | 1.50 / 1.00 = 1.50x **BEYOND MILESTONE** | DOWN add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.28 would take the worst case below the retained lock |
| 49/51 (reversal 2) (80-90 s) | REVERSAL PURCHASE (completion): UP 0.49 x 0.13 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.12 maker (MH_RUNG) | REVERSAL PURCHASE (completion): UP 0.51 x 0.25 | 1.25 / 1.50 | 0.4260 / 0.5233 | 1.25 / 0.0633 | 0.25 DOWN / 0.1308 | -0.0675 / 0.1825 | -0.0675 | 1.75 / 1.00 = 1.75x **BEYOND MILESTONE** | DOWN add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.47)) is 6 ticks under the bid 0.50 > max_depth_ticks 4 |
| 37/63 (90-100 s) | FALLING-SIDE ADD: UP 0.34 x 0.50 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): UP 0.49 x 0.13<br>REVERSAL PURCHASE (completion): UP 0.47 x 0.12 | 1.50 / 1.50 | 0.4351 / 0.5233 | 1.50 / 0.0624 | 0.00 / 0.0000 | 0.0624 / 0.0624 | -0.1076 | 2.00 / 1.00 = 2.00x **BEYOND MILESTONE** | DOWN add refused NOT_FALLEN: add price 0.49 (= min(bid - 2, side cost key 0.5233 - 3 ticks, pair cap 0.59)) is 13 ticks under the bid 0.62 > max_depth_ticks 4<br>UP add at clip_max_qty 0.50 (floor -0.400000, room 0.4624) |
| 30/70 (100-110 s) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.25 maker (MH_RUNG)<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.25 maker (MH_RUNG) | FALLING-SIDE ADD: UP 0.34 x 0.50 | 2.00 / 1.50 | 0.4113 / 0.5233 | 1.50 / 0.0981 | 0.50 UP / 0.2056 | 0.3924 / -0.1076 | -0.1076 | 2.50 / 1.00 = 2.50x **BEYOND MILESTONE** | UP add refused by the existing EXTEND_PROFIT_GUARD (PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR): even 0.01 shares at 0.27 would take the worst case below the retained lock |
| 49/51 (reversal 3) (110-120 s) | FALLING-SIDE ADD: DOWN 0.47 x 0.12 maker (MH_WW_ADD) | REVERSAL PURCHASE (completion): DOWN 0.64 x 0.25<br>REVERSAL PURCHASE (completion): DOWN 0.60 x 0.25 | 2.00 / 2.00 | 0.4113 / 0.5475 | 2.00 / 0.0824 | 0.00 / 0.0000 | 0.0824 / 0.0824 | 0.0260 | 3.00 / 1.00 = 3.00x **BEYOND MILESTONE** | DOWN add 0.47 x 0.12 DOWNSIZED from 0.50 by LIMIT:PER_SIDE (existing per-side limit 1.20 USD)<br>UP add refused NOT_FALLEN: add price 0.38 (= min(bid - 2, side cost key 0.4113 - 3 ticks, pair cap 0.46)) is 11 ticks under the bid 0.49 > max_depth_ticks 4 |
| 61/39 (120-130 s) | none | FALLING-SIDE ADD: DOWN 0.47 x 0.12 | 2.00 / 2.12 | 0.4113 / 0.5431 | 2.00 / 0.0912 | 0.12 DOWN / 0.0652 | 0.0260 / 0.1460 | 0.0260 | 3.12 / 1.00 = 3.12x **BEYOND MILESTONE** | DOWN add 0.35 x 0.06 DOWNSIZED from 0.50 by LIMIT:EXPOSURE (existing exposure limit 2.00 USD) |
| 68/32 (130-140 s) | none | none | 2.00 / 2.12 | 0.4113 / 0.5431 | 2.00 / 0.0912 | 0.12 DOWN / 0.0652 | 0.0260 / 0.1460 | 0.0260 | 3.12 / 1.00 = 3.12x **BEYOND MILESTONE** | DOWN add 0.28 x 0.06 DOWNSIZED from 0.50 by LIMIT:EXPOSURE (existing exposure limit 2.00 USD) |
| 49/51 (140-200 s) | none | none | 2.00 / 2.12 | 0.4113 / 0.5431 | 2.00 / 0.0912 | 0.12 DOWN / 0.0652 | 0.0260 / 0.1460 | 0.0260 | 3.12 / 1.00 = 3.12x **BEYOND MILESTONE** | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left<br>DOWN add refused NOT_FALLEN: add price 0.44 (= min(bid - 2, side cost key 0.4700 - 3 ticks, pair cap 0.47)) is 6 ticks under the bid 0.50 > max_depth_ticks 4 |
| 70/30 to the close (200-300 s) | none | none | 2.00 / 2.12 | 0.4113 / 0.5431 | 2.00 / 0.0912 | 0.12 DOWN / 0.0652 | 0.0260 / 0.1460 | 0.0260 | 3.12 / 1.00 = 3.12x **BEYOND MILESTONE** | DOWN add refused CUTOFF_OR_REMAINING_TIME: fewer than min_remaining_s 150 s left |

Settles UP (MODELED): **0.0260**. Orders sent: 14, post-only: 14, taker: 0, taker fees 0.0000.

#### Path D, EXISTING C103 controller

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | incremental qty filled / core qty (milestone 1.00x) | constraint: rule, value, computed quantity |
|---|---|---|---|---|---|---|---|---|---|---|
| 49/51 (20-30 s) | CORE: UP 0.47 x 0.50 maker (MH_OPEN)<br>CORE: DOWN 0.48 x 0.50 maker (MH_OPEN)<br>C103 FIXED PAIR LEG: UP 0.47 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.48 x 0.50 maker (MH_INIT) | CORE: UP 0.47 x 0.50<br>CORE: DOWN 0.48 x 0.50 | 0.50 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | -0.2150 | 0.00 / 1.00 = 0.00x | none |
| 37/63 (30-40 s) | REVERSAL PURCHASE (completion): DOWN 0.51 x 0.50 maker (MH_RUNG) | C103 FIXED PAIR LEG: UP 0.47 x 0.50 | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | none |
| 30/70 (40-50 s) | none | none | 1.00 / 0.50 | 0.4700 / 0.4800 | 0.50 / 0.0250 | 0.50 UP / 0.2350 | 0.2900 / -0.2100 | -0.2100 | 0.50 / 1.00 = 0.50x | none |
| 49/51 (reversal 1) (50-60 s) | C103 FIXED PAIR LEG: UP 0.47 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.48 x 0.50 maker (MH_INIT) | REVERSAL PURCHASE (completion): DOWN 0.51 x 0.50 | 1.00 / 1.00 | 0.4700 / 0.4950 | 1.00 / 0.0350 | 0.00 / 0.0000 | 0.0350 / 0.0350 | -0.2050 | 1.00 / 1.00 = 1.00x **MILESTONE REACHED** | none |
| 61/39 (60-70 s) | REVERSAL PURCHASE (completion): UP 0.50 x 0.50 maker (MH_RUNG) | C103 FIXED PAIR LEG: DOWN 0.48 x 0.50 | 1.00 / 1.50 | 0.4700 / 0.4900 | 1.00 / 0.0400 | 0.50 DOWN / 0.2450 | -0.2050 / 0.2950 | -0.2050 | 1.50 / 1.00 = 1.50x **BEYOND MILESTONE** | none |
| 68/32 (70-80 s) | none | none | 1.00 / 1.50 | 0.4700 / 0.4900 | 1.00 / 0.0400 | 0.50 DOWN / 0.2450 | -0.2050 / 0.2950 | -0.2050 | 1.50 / 1.00 = 1.50x **BEYOND MILESTONE** | none |
| 49/51 (reversal 2) (80-90 s) | C103 FIXED PAIR LEG: UP 0.47 x 0.50 maker (MH_INIT)<br>C103 FIXED PAIR LEG: DOWN 0.48 x 0.50 maker (MH_INIT) | REVERSAL PURCHASE (completion): UP 0.50 x 0.50 | 1.50 / 1.50 | 0.4800 / 0.4900 | 1.50 / 0.0450 | 0.00 / 0.0000 | 0.0450 / 0.0450 | -0.1950 | 2.00 / 1.00 = 2.00x **BEYOND MILESTONE** | none |
| 37/63 (90-100 s) | REVERSAL PURCHASE (completion): DOWN 0.51 x 0.50 maker (MH_RUNG) | C103 FIXED PAIR LEG: UP 0.47 x 0.50 | 2.00 / 1.50 | 0.4775 / 0.4900 | 1.50 / 0.0488 | 0.50 UP / 0.2388 | 0.3100 / -0.1900 | -0.1900 | 2.50 / 1.00 = 2.50x **BEYOND MILESTONE** | none |
| 30/70 (100-110 s) | none | none | 2.00 / 1.50 | 0.4775 / 0.4900 | 1.50 / 0.0488 | 0.50 UP / 0.2388 | 0.3100 / -0.1900 | -0.1900 | 2.50 / 1.00 = 2.50x **BEYOND MILESTONE** | LADDER_DOWN@0.30: COMPLETION_UNREACHABLE |
| 49/51 (reversal 3) (110-120 s) | none | REVERSAL PURCHASE (completion): DOWN 0.51 x 0.50 | 2.00 / 2.00 | 0.4775 / 0.4950 | 2.00 / 0.0550 | 0.00 / 0.0000 | 0.0550 / 0.0550 | 0.0550 | 3.00 / 1.00 = 3.00x **BEYOND MILESTONE** | CYCLE_BLOCKED:PER_SIDE |
| 61/39 (120-130 s) | none | none | 2.00 / 2.00 | 0.4775 / 0.4950 | 2.00 / 0.0550 | 0.00 / 0.0000 | 0.0550 / 0.0550 | 0.0550 | 3.00 / 1.00 = 3.00x **BEYOND MILESTONE** | CYCLE_BLOCKED:PER_SIDE |
| 68/32 (130-140 s) | none | none | 2.00 / 2.00 | 0.4775 / 0.4950 | 2.00 / 0.0550 | 0.00 / 0.0000 | 0.0550 / 0.0550 | 0.0550 | 3.00 / 1.00 = 3.00x **BEYOND MILESTONE** | CYCLE_BLOCKED:PER_SIDE |
| 49/51 (140-200 s) | none | none | 2.00 / 2.00 | 0.4775 / 0.4950 | 2.00 / 0.0550 | 0.00 / 0.0000 | 0.0550 / 0.0550 | 0.0550 | 3.00 / 1.00 = 3.00x **BEYOND MILESTONE** | CYCLE_BLOCKED:PER_SIDE |
| 70/30 to the close (200-300 s) | none | none | 2.00 / 2.00 | 0.4775 / 0.4950 | 2.00 / 0.0550 | 0.00 / 0.0000 | 0.0550 / 0.0550 | 0.0550 | 3.00 / 1.00 = 3.00x **BEYOND MILESTONE** | CYCLE_BLOCKED:PER_SIDE |

Settles UP (MODELED): **0.0550**. Orders sent: 11, post-only: 11, taker: 0, taker fees 0.0000.

Reading (MODELED):

- **C2 (49/51, no reversal):** both controllers open 0.47 / 0.48 (+0.025 locked). C103 then rests a fixed
  0.5-share two-sided pair; the UP leg fills on the fall, its DOWN completion (0.51) never trades: **-0.21**.
  NEW rests one UP bid 0.27 x 0.09 (the largest size whose loss the 0.025 lock covers), it fills and settles
  worthless: **+0.0007**. The next UP add at 10/90 is 0.07 x 0.01.
- **C1 (49/51, reversal to 70/30):** C103's stranded 0.5 UP is completed at the reversal (DOWN 0.51): **+0.035**.
  NEW's 0.09 UP is completed by DOWN rungs at 0.71 and 0.59: **+0.0316**. On the path that suits C103 best, NEW
  earns slightly less; it never carried the -0.21 exposure on the way.
- **Illustrative A (30/70, reversal):** C103's second fixed pair leaves 0.5 DOWN unmatched when the book runs to
  70/30: **-0.25**. NEW: **+0.0054** (a DOWN add at 0.56 x 0.04 after the reversal is left unmatched).
- **Illustrative B (30/70, no reversal):** C103 **-0.115**, NEW **+0.0012**.
- **D (49/51, three reversals), default setting:** adds of 0.06 to 0.08 shares on each fall, each completed at
  the reversal; incremental quantity 0.53x the core; **+0.0197** if UP (a last DOWN add is left unmatched),
  +0.0497 if DOWN. Every further add is refused by `FLOOR` (room 0.0000 to 0.0026 against a price of 0.27 to 0.35).
- **D with a risk budget (not proposed):** 0.15 reaches 1.16x (+0.0164, worst case in the window -0.033); 0.40
  with 0.50 clips reaches 3.12x (+0.0260, worst case -0.19). Between reversals the existing extend-profit guard
  refuses a second add on the heavy side; at 2.00 / 2.12 shares the existing per-side and exposure limits bind.
- **D under C103:** three fixed pairs, all completed by the reversals, 3.00x, **+0.055**, worst case -0.215, then
  `CYCLE_BLOCKED:PER_SIDE`. **On an oscillating path C103 accumulates more and earns more than the new controller
  at any setting**; the new controller's advantage is confined to paths that do not come back (C2, B).
- Lowest worst case after the core balanced: NEW at the default setting 0.0000 or above on every path (the floor); C103 -0.215 to -0.31.

**Late-cycle profit guard and cycle-leg-risk switches.** Verified by test on four paths (A, B illustrative;
C1, C2 executable) with the guard unset, LATE 150, BOTH (RETAIN 0, 150), SINGLE_LEG (RETAIN 0), BOTH (RETAIN 1,
LATE 300) and LATE 150 with `L5_BTC5M_MH_LEG_FILL_LOG=ON`: orders, cancels, per-step open sets and payoffs are
**identical in all six**, and no `CYCLE_PROFIT_GUARD:*` refusal is recorded. The guard is only called when the
plan holds `MH_INIT` legs; with the planner ON there are none, so it neither blocks nor cancels a falling-side add
or a reversal completion. The leg-fill log is telemetry only. The rules that do refuse adds on these paths are the
planner's own `CUTOFF_OR_REMAINING_TIME` (`min_remaining_s` 150) and `FLOOR`, and, with a risk budget, the
separate existing extend-profit guard (`EXTEND_PROFIT_GUARD`, section 4).

## 8. New controller vs C103 on the held-out recordings, and the plain answer (SIMULATED)

Per-window side-by-side for all 46 held-out windows (orders by kind, filled quantity, final inventory, average
cost, matched and residual P&L, settled net, both controllers, both fill models): `HELDOUT_SIDE_BY_SIDE.md`
(generated by `aggregate.py`). Totals:

THROUGH:

| H2 total | orders sent | filled qty | matched P&L | residual qty | residual P&L | settled net |
|---|---|---|---|---|---|---|
| C103 | 573 | 81.25 | +1.768 | 8.49 | -4.132 | **-2.363** |
| NEW (W1_STRICT) | 458 | 36.08 | +0.897 | 4.08 | -2.010 | **-1.112** |

QUEUE:

| H2 total | orders sent | filled qty | matched P&L | residual qty | residual P&L | settled net |
|---|---|---|---|---|---|---|
| C103 | 586 | 81.25 | +1.943 | 8.49 | -4.132 | **-2.189** |
| NEW (W1_STRICT) | 459 | 36.08 | +0.897 | 4.08 | -2.010 | **-1.112** |

| H2 (46 windows), both fill models unless noted | C103 | opening-only | NEW (W1_STRICT) |
|---|---|---|---|
| core (opening) quantity filled | 34.00 | 34.00 | 34.00 |
| incremental add fills / quantity | 65 / 31.87 (QUEUE 64 / 31.37) | 0 / 0 | 19 / 1.08 |
| completion-rung quantity filled | 14.38 | 0 | 0.96 |
| winning / losing windows | 21 / 17 | 30 / 8 | 30 / 8 |
| worst window | -0.332 | -0.285 | -0.285 |
| settled net (THROUGH / QUEUE) | -2.363 / -2.189 | -1.185 / -1.185 | -1.112 / -1.112 |
| NEW minus this arm, windows better / worse / same | 9 / 19 / 18 (+2.006 / -0.755 THROUGH; -0.929 QUEUE) | 13 / 2 / 31 (+0.098 / -0.025) | - |

**Does the new controller accumulate differently, or does it mostly restrict C103?**

- **Mechanically it is a different rule.** It places lone one-sided maker bids only on a side that has fallen
  below that side's own cost (C103 places two-sided fixed 0.5-share pairs at the touch regardless of inventory);
  it sizes each bid from the whole window's payoff vector with every resting order counted filled against it
  (C103 sizes nothing: 0.5 or refuse); it follows the fall with lower, larger-if-affordable clips; after a
  reversal it buys the other side as completion rungs for the unmatched quantity and as new adds once that side is
  below its cost; it never initiates a discrete pair. All of this is exercised through the real execution path
  (section 10).
- **Economically, at the approved limits and the default floor, the difference from C103 is mostly restriction.**
  On the held-out half the planner's own adds filled 19 times for 1.08 shares in total, 3% of the core quantity;
  C103's cycles filled 31.9 shares. NEW is +1.25 / +1.08 better than C103, and +0.073 (se 0.040) better than
  doing nothing after the opening. About 93 to 94% of the improvement over C103 is therefore the removal of the fixed
  cycles, which the existing switch `L5_BTC5M_CYCLE_PROFIT_GUARD_MODE=BOTH` already delivers; the planner's own
  accumulation contributes the remaining few cents, not distinguishable from zero.
- **Why:** one 0.95 core pair locks 0.025. With the floor at zero every incremental share must be paid for out of
  that 0.025, so clips are 0.01 to 0.25 shares. Larger incremental inventory needs a risk budget (W3, W4), and in
  the replay those arms were no better and slightly worse (section 5). The dollar limits are not what binds.
- **On oscillating paths C103 is the better accumulator** (walk-through D: +0.055 against +0.0197): its fixed
  pairs are larger and, when the market comes back, complete. The new controller trades that upside for the
  bounded downside when it does not.
- **On C103's winning windows NEW earns less** (19 of 46 held-out windows worse, by 0.01 to 0.10 each): it gives
  up the completed fixed cycles as well as the stranded ones.

## 9. Opening admission: price band vs cost, liquidity, execution risk and payoff economics (analysis only; SIMULATED)

No admission code, band or default was changed. Scripts: `opening_admission_eval.py` (opening-only model of
`open_admission_v2/study.py`, unchanged; results in `opening_admission_results.json`) and the admission arms of
`replay_ww.py` (full controller, the existing default-OFF admission switches). 91 recorded windows, one night.
Earlier evidence on the same recordings (open_admission_v2 REPORT sections 3 and 4) already found wider bands
worse under the then controller; what is new here is the feature analysis, the opening-only and planner
controllers, and held-out scoring.

**9.1 Does any feature observable at placement separate good openings from bad?**

#### Opening outcome by feature at placement, THROUGH fill model (SIMULATED; 1066 openings placed at every 5th second of 1-60 s in 91 windows; se = window bootstrap)

| feature | bucket | placed (windows) | any fill | P(complete given a fill) | of which by the approved taker | mean one-leg P&L | **mean P&L per placed opening (se)** |
|---|---|---|---|---|---|---|---|
| abs(UP mid - 0.5) | 0.00-0.10 (inside 0.40-0.60) | 455 (73) | 455 | 0.846 | 0.015 | -0.2384 | **-0.0140 (0.0073)** |
| abs(UP mid - 0.5) | 0.10-0.20 | 332 (86) | 332 | 0.837 | 0.012 | -0.2188 | **-0.0134 (0.0063)** |
| abs(UP mid - 0.5) | 0.20-0.30 | 189 (52) | 189 | 0.810 | 0.042 | -0.1785 | **-0.0133 (0.0099)** |
| abs(UP mid - 0.5) | 0.30-0.50 | 90 (21) | 89 | 0.753 | 0.090 | -0.1648 | **-0.0227 (0.0188)** |
| fitted maker pair cost (cents) | <= 93 | 61 (50) | 61 | 0.869 | 0.197 | -0.2200 | **+0.0004 (0.0116)** |
| fitted maker pair cost (cents) | 94 | 222 (78) | 222 | 0.779 | 0.014 | -0.2136 | **-0.0240 (0.0093)** |
| fitted maker pair cost (cents) | 95 | 783 (91) | 782 | 0.840 | 0.015 | -0.2106 | **-0.0129 (0.0044)** |
| fitted maker pair cost (cents) | 96 | 0 (0) | 0 | - | - | - | **- (-)** |
| UP book spread (ticks) | 1 | 783 (91) | 782 | 0.840 | 0.015 | -0.2106 | **-0.0129 (0.0044)** |
| UP book spread (ticks) | 2 | 222 (78) | 222 | 0.779 | 0.014 | -0.2136 | **-0.0240 (0.0093)** |
| UP book spread (ticks) | >= 3 | 61 (50) | 61 | 0.869 | 0.197 | -0.2200 | **+0.0004 (0.0116)** |
| smaller top-of-book size (shares) | < 5 | 107 (63) | 107 | 0.822 | 0.028 | -0.2029 | **-0.0148 (0.0098)** |
| smaller top-of-book size (shares) | 5-20 | 110 (68) | 110 | 0.845 | 0.055 | -0.2256 | **-0.0127 (0.0095)** |
| smaller top-of-book size (shares) | 20-100 | 257 (86) | 257 | 0.840 | 0.012 | -0.2312 | **-0.0154 (0.0078)** |
| smaller top-of-book size (shares) | >= 100 | 592 (91) | 591 | 0.822 | 0.025 | -0.2036 | **-0.0143 (0.0057)** |
| smaller 5-level depth (shares) | < 50 | 3 (3) | 3 | 1.000 | 0.333 | - | **+0.0267 (0.0071)** |
| smaller 5-level depth (shares) | 50-200 | 22 (20) | 22 | 0.818 | 0.182 | -0.2600 | **-0.0234 (0.0223)** |
| smaller 5-level depth (shares) | 200-1000 | 34 (19) | 34 | 0.794 | 0.147 | -0.1993 | **-0.0200 (0.0214)** |
| smaller 5-level depth (shares) | >= 1000 | 1007 (91) | 1006 | 0.830 | 0.017 | -0.2112 | **-0.0142 (0.0048)** |
| abs mid move over the prior 10 s | <= 1 tick | 130 (75) | 129 | 0.798 | 0.016 | -0.2273 | **-0.0251 (0.0131)** |
| abs mid move over the prior 10 s | 2-3 ticks | 164 (80) | 164 | 0.787 | 0.000 | -0.1849 | **-0.0188 (0.0087)** |
| abs mid move over the prior 10 s | 4-6 ticks | 237 (90) | 237 | 0.861 | 0.030 | -0.2088 | **-0.0072 (0.0065)** |
| abs mid move over the prior 10 s | > 6 ticks | 353 (89) | 353 | 0.827 | 0.014 | -0.2177 | **-0.0161 (0.0058)** |
| public volume traded in the prior 10 s (shares) | 0 | 25 (25) | 25 | 0.840 | 0.160 | -0.1888 | **-0.0014 (0.0173)** |
| public volume traded in the prior 10 s (shares) | < 20 | 37 (35) | 37 | 0.865 | 0.162 | -0.2110 | **-0.0028 (0.0135)** |
| public volume traded in the prior 10 s (shares) | 20-200 | 61 (51) | 61 | 0.836 | 0.049 | -0.2500 | **-0.0190 (0.0147)** |
| public volume traded in the prior 10 s (shares) | >= 200 | 943 (91) | 942 | 0.827 | 0.015 | -0.2101 | **-0.0149 (0.0050)** |
| placement second | 1-20 | 341 (91) | 341 | 0.836 | 0.044 | -0.2271 | **-0.0147 (0.0074)** |
| placement second | 21-40 | 363 (91) | 363 | 0.824 | 0.011 | -0.2108 | **-0.0158 (0.0066)** |
| placement second | 41-60 | 362 (91) | 361 | 0.828 | 0.022 | -0.1991 | **-0.0128 (0.0072)** |

(The QUEUE table is the same to within 0.001 in every row; it is in `opening_admission_results.json`.)

- **Price level itself is not the driver.** Mean P&L per placed opening is -0.013 to -0.014 at every skew up to
  0.30 and -0.023 beyond; none differs from another by one standard error. Away from 50/50 the one-leg loss is
  smaller (the cheap leg is the one that fills alone) and completion is less likely (0.85 -> 0.75); the two cancel.
- **Break-even.** A 0.95 pair locks 0.025 on 0.5 shares; a one-leg ends about -0.21. Break-even needs
  P(complete) of about 0.89. It is 0.75 to 0.87 in every bucket of every feature (one 3-observation cell aside).
- **Liquidity / depth does not bind at this size.** The smaller 5-level depth is at least 1,000 shares in 94% of
  placements against an order of 0.5; top-of-book size shows no gradient.
- **Execution-risk proxies** (recent mid move, recent volume, placement time within 1-60 s) show no usable
  gradient; a calm book is, if anything, worse (-0.025).
- **Combined cost is the one feature with a visible effect:** when the fitted pair is 0.93 or less (spread of 3
  ticks or more; lock 0.035 or more) the mean is +0.000 (se 0.012), against -0.013 at 0.95. 61 placements.

**9.2 Admission rules, opening-only model (one opening per window; rules R0 to R6 fixed before the results)**

#### Admission rules, one opening per window at the first admitted second in 1-60 s, THROUGH fill model (SIMULATED; opening only, no later accumulation)

| rule | opened /91 | complete | one-leg | no fill | **net /91 (se)** | net H1 (45) | **net H2 (46, held out) (se)** | H2 opened / one-leg | worst window |
|---|---|---|---|---|---|---|---|---|---|
| R0 band 0.40-0.60 (live) | 75 | 66 | 9 | 0 | **+0.015 (0.744)** | -0.675 | **+0.690 (0.347)** | 39 / 2 | -0.270 |
| R1 pair cost only (fitted pair <= 0.96; any price) | 91 | 78 | 13 | 0 | **-0.285 (0.816)** | -0.250 | **-0.035 (0.550)** | 46 / 6 | -0.265 |
| R2 band 0.30-0.70 | 90 | 76 | 14 | 0 | **-0.510 (0.825)** | -0.450 | **-0.060 (0.550)** | 45 / 6 | -0.265 |
| R3 calm book: any price, spread <= 2 ticks, mid moved <= 1 tick in 10 s | 90 | 74 | 16 | 0 | **-1.400 (0.895)** | -1.255 | **-0.145 (0.518)** | 46 / 6 | -0.355 |
| R4 one-leg payoff cap: dear leg <= 0.60 (worst one-leg loss <= 0.30) and calm book | 62 | 53 | 9 | 0 | **-0.810 (0.743)** | -0.685 | **-0.125 (0.485)** | 35 / 4 | -0.300 |
| R5 band 0.40-0.60 and calm book | 57 | 49 | 8 | 0 | **-0.670 (0.707)** | -0.680 | **+0.010 (0.447)** | 32 / 3 | -0.285 |
| R6 payoff EV > 0 (table by skew x recent move, fitted on H1) | 59 | 47 | 12 | 0 | **-0.255 (0.606)** | -0.330 | **+0.075 (0.386)** | 28 / 5 | -0.265 |
| R7 POST-HOC lock size: fitted pair <= 0.93, any price | 61 | 53 | 8 | 0 | **-0.010 (0.668)** | +0.080 | **-0.090 (0.514)** | 30 / 4 | -0.310 |
| R8 POST-HOC lock size: fitted pair <= 0.93 inside band 0.40-0.60 | 37 | 32 | 5 | 0 | **+0.095 (0.519)** | -0.310 | **+0.405 (0.237)** | 17 / 1 | -0.275 |

#### Admission rules, one opening per window at the first admitted second in 1-60 s, QUEUE fill model (SIMULATED; opening only, no later accumulation)

| rule | opened /91 | complete | one-leg | no fill | **net /91 (se)** | net H1 (45) | **net H2 (46, held out) (se)** | H2 opened / one-leg | worst window |
|---|---|---|---|---|---|---|---|---|---|
| R0 band 0.40-0.60 (live) | 75 | 66 | 9 | 0 | **+0.015 (0.744)** | -0.675 | **+0.690 (0.347)** | 39 / 2 | -0.270 |
| R1 pair cost only (fitted pair <= 0.96; any price) | 91 | 78 | 13 | 0 | **-0.240 (0.818)** | -0.205 | **-0.035 (0.550)** | 46 / 6 | -0.265 |
| R2 band 0.30-0.70 | 90 | 76 | 14 | 0 | **-0.465 (0.827)** | -0.405 | **-0.060 (0.550)** | 45 / 6 | -0.265 |
| R3 calm book: any price, spread <= 2 ticks, mid moved <= 1 tick in 10 s | 90 | 74 | 16 | 0 | **-1.400 (0.895)** | -1.255 | **-0.145 (0.518)** | 46 / 6 | -0.355 |
| R4 one-leg payoff cap: dear leg <= 0.60 (worst one-leg loss <= 0.30) and calm book | 62 | 53 | 9 | 0 | **-0.810 (0.743)** | -0.685 | **-0.125 (0.485)** | 35 / 4 | -0.300 |
| R5 band 0.40-0.60 and calm book | 57 | 49 | 8 | 0 | **-0.670 (0.707)** | -0.680 | **+0.010 (0.447)** | 32 / 3 | -0.285 |
| R6 payoff EV > 0 (table by skew x recent move, fitted on H1) | 60 | 48 | 12 | 0 | **-0.245 (0.606)** | -0.330 | **+0.085 (0.386)** | 29 / 5 | -0.265 |
| R7 POST-HOC lock size: fitted pair <= 0.93, any price | 61 | 53 | 8 | 0 | **+0.060 (0.672)** | +0.125 | **-0.065 (0.516)** | 30 / 4 | -0.310 |
| R8 POST-HOC lock size: fitted pair <= 0.93 inside band 0.40-0.60 | 37 | 32 | 5 | 0 | **+0.095 (0.519)** | -0.310 | **+0.405 (0.237)** | 17 / 1 | -0.275 |

**9.3 Admission x controller, full-controller replay (existing switches; open_by_s 60)**

#### Admission x controller, THROUGH fill model (SIMULATED)

| controller | admission | opened | opening complete | one-leg | newly opened vs 0.40-0.60 (one-leg) | net of the newly opened windows | **net /91 (se)** | diff vs 0.40-0.60, same controller (se) | diff H1 / H2 |
|---|---|---|---|---|---|---|---|---|---|
| A_C103_LATE150 | band 0.40-0.60 (live) | 71 | 57 | 14 | 0 (0) | +0.000 | **-4.293 (1.249)** | +0.000 (0.000) | +0.000 / +0.000 |
| A_C103_LATE150 | band 0.30-0.70 | 88 | 70 | 18 | 17 (7) | -0.660 | **-4.867 (1.375)** | -0.573 (0.766) | -0.607 / +0.033 |
| A_C103_LATE150 | band 0.20-0.80 | 91 | 71 | 20 | 20 (8) | -0.526 | **-4.947 (1.417)** | -0.654 (0.783) | -0.525 / -0.129 |
| A_C103_LATE150 | PAIR_COST (embedded EV table, in-sample) | 8 | 5 | 3 | 1 (1) | -0.110 | **-0.560 (0.432)** | +3.733 (1.254) | +1.580 / +2.153 |
| B_OPENING_ONLY | band 0.40-0.60 (live) | 71 | 57 | 14 | 0 (0) | +0.000 | **-1.980 (0.945)** | +0.000 (0.000) | +0.000 / +0.000 |
| B_OPENING_ONLY | band 0.30-0.70 | 88 | 70 | 18 | 17 (7) | -0.900 | **-2.260 (0.999)** | -0.280 (0.788) | -0.495 / +0.215 |
| B_OPENING_ONLY | band 0.20-0.80 | 91 | 71 | 20 | 20 (8) | -0.915 | **-2.720 (1.064)** | -0.740 (0.741) | -0.735 / -0.005 |
| B_OPENING_ONLY | PAIR_COST (embedded EV table, in-sample) | 8 | 5 | 3 | 1 (1) | -0.110 | **-0.320 (0.310)** | +1.660 (0.959) | +0.705 / +0.955 |
| W1_STRICT | band 0.40-0.60 (live) | 71 | 57 | 14 | 0 (0) | +0.000 | **-1.889 (0.955)** | +0.000 (0.000) | +0.000 / +0.000 |
| W1_STRICT | band 0.30-0.70 | 88 | 70 | 18 | 17 (7) | -0.864 | **-2.181 (1.008)** | -0.293 (0.777) | -0.490 / +0.197 |
| W1_STRICT | band 0.20-0.80 | 91 | 71 | 20 | 20 (8) | -0.883 | **-2.647 (1.073)** | -0.758 (0.727) | -0.731 / -0.027 |
| W1_STRICT | PAIR_COST (embedded EV table, in-sample) | 8 | 5 | 3 | 1 (1) | -0.110 | **-0.286 (0.315)** | +1.603 (0.966) | +0.720 / +0.882 |

#### Admission x controller, QUEUE fill model (SIMULATED)

| controller | admission | opened | opening complete | one-leg | newly opened vs 0.40-0.60 (one-leg) | net of the newly opened windows | **net /91 (se)** | diff vs 0.40-0.60, same controller (se) | diff H1 / H2 |
|---|---|---|---|---|---|---|---|---|---|
| A_C103_LATE150 | band 0.40-0.60 (live) | 71 | 58 | 13 | 0 (0) | +0.000 | **-4.031 (1.271)** | +0.000 (0.000) | +0.000 / +0.000 |
| A_C103_LATE150 | band 0.30-0.70 | 88 | 70 | 18 | 17 (7) | -0.610 | **-4.803 (1.388)** | -0.771 (0.774) | -0.710 / -0.062 |
| A_C103_LATE150 | band 0.20-0.80 | 91 | 71 | 20 | 20 (8) | -0.476 | **-4.883 (1.430)** | -0.852 (0.798) | -0.628 / -0.224 |
| A_C103_LATE150 | PAIR_COST (embedded EV table, in-sample) | 8 | 6 | 2 | 1 (1) | -0.110 | **-0.228 (0.400)** | +3.803 (1.219) | +1.824 / +1.979 |
| B_OPENING_ONLY | band 0.40-0.60 (live) | 71 | 58 | 13 | 0 (0) | +0.000 | **-1.740 (0.924)** | +0.000 (0.000) | +0.000 / +0.000 |
| B_OPENING_ONLY | band 0.30-0.70 | 88 | 70 | 18 | 17 (7) | -0.900 | **-2.260 (0.999)** | -0.520 (0.844) | -0.735 / +0.215 |
| B_OPENING_ONLY | band 0.20-0.80 | 91 | 71 | 20 | 20 (8) | -0.915 | **-2.720 (1.064)** | -0.980 (0.814) | -0.975 / -0.005 |
| B_OPENING_ONLY | PAIR_COST (embedded EV table, in-sample) | 8 | 6 | 2 | 1 (1) | -0.110 | **-0.080 (0.233)** | +1.660 (0.890) | +0.705 / +0.955 |
| W1_STRICT | band 0.40-0.60 (live) | 71 | 58 | 13 | 0 (0) | +0.000 | **-1.631 (0.934)** | +0.000 (0.000) | +0.000 / +0.000 |
| W1_STRICT | band 0.30-0.70 | 88 | 70 | 18 | 17 (7) | -0.855 | **-2.155 (1.009)** | -0.524 (0.836) | -0.733 / +0.209 |
| W1_STRICT | band 0.20-0.80 | 91 | 71 | 20 | 20 (8) | -0.874 | **-2.620 (1.074)** | -0.989 (0.804) | -0.974 / -0.015 |
| W1_STRICT | PAIR_COST (embedded EV table, in-sample) | 8 | 6 | 2 | 1 (1) | -0.110 | **-0.037 (0.241)** | +1.594 (0.897) | +0.712 / +0.882 |

What the data supports:

- **No tested rule beats the band.** Opening-only model: band +0.015; pair-cost-only -0.29 / -0.24; 0.30-0.70
  -0.51 / -0.47; calm-book and one-leg-cap rules -0.67 to -1.40; EV table -0.26 / -0.25. Standard errors are 0.6 to
  0.9, so none is distinguishable from the band either.
- **Full controller:** widening to 0.30-0.70 or 0.20-0.80 opens 17 to 20 more windows, 7 to 8 of them one-legged,
  and those windows net -0.5 to -0.9 under all three controllers; the total moves by -0.3 to -1.0 (se about 0.8).
  The loss is in H1; H2 is about flat. Consistent with open_admission_v2.
- **The planner does not change this.** Under W1_STRICT the newly opened windows net -0.86 to -0.88, the same as
  opening-only: the falling-side adds do not pay for the extra one-legged openings.
- **PAIR_COST with its embedded EV table** opens 8 of 91 at open_by_s 60 and loses least (-0.04 to -0.56). That is
  sitting out, on a table fitted on these same windows; not out-of-sample evidence.

What the data does not support:

- That a per-side price band is the right variable: per opening, economics are the same at 0.30-0.70 as at
  0.40-0.60. The band's advantage in the window-level replays is within noise.
- That replacing it with cost, depth, execution-risk or payoff terms improves anything: every such rule tested is
  equal or worse.
- Any statement about live fills: this is one night, public tape, no live parity; the live opening record is
  five completed openings in nine C103 windows.

**Candidate rule, for owner decision only (not implemented, not recommended for activation on this evidence):**

> Admit an opening pair only when **all** hold: (1) fitted maker pair all-in <= 0.96 (as now); (2) **payoff
> test:** P(complete) x q x (1 - pair) > (1 - P(complete)) x expected one-leg loss, with P(complete) and the
> one-leg loss taken from a table by skew that is refitted on out-of-sample settled windows of our own account;
> (3) **one-leg worst case** q x dearer leg price <= the existing unmatched limit; (4) **time:** at least 240 s
> remaining (as now, open_by_s 60); (5) **depth:** smaller 5-level depth >= 100 shares; and no per-side band.

- With today's opening pricing (bid - 2 ticks, pair about 0.95) the payoff test refuses almost every opening,
  because measured completion (0.75 to 0.87) is below the 0.89 break-even. The rule then mostly admits pairs of
  0.93 or less. Tested post hoc as R7 / R8: -0.01 / +0.06 without a band, +0.095 with it (H1 -0.31, H2 +0.41), se
  0.5 to 0.7. Exploratory, chosen after seeing the tables.
- It is the existing default-OFF `L5_BTC5M_MH_OPEN_ADMISSION=PAIR_COST` switch with an out-of-sample table and
  two extra terms; no new mechanism is needed to shadow it.
- **Recommendation: keep the 0.40-0.60 band.** If the owner wants this pursued, the next evidence should be the
  candidate's verdict logged in shadow beside the live band, scored on settled windows, before any change.

## 10. End-to-end evidence per element of the owner's direction

"Real path" = the test drives the production runner, controller, executor and maker-hybrid step on the e2e
harness and asserts on the orders actually sent. Line numbers at this commit.

| element | code | proof through the real execution path | not wired / limits of the proof |
|---|---|---|---|
| balanced core at justified complementary prices | the unchanged opening: `MH.opening` / `opening_prices_for` (pair <= 0.96, band), state machine; the planner runs only in `ST_ACCUM` (`l5_btc5m_execution.py` `_ww_inventory` ~7279, `_ww_core` 7355) | `test_executable_49_51_paths_new_vs_c103` (0.47 / 0.48 opening, then adds); `test_6_completion_safety_one_legged_opening_is_handled_identically` (no add until balanced; 12 cases); `test_fail_closed_without_the_opening_state_machine` | "justified" is the existing pair ceiling and band only. No expected-value justification of the opening is wired (section 9). |
| core vs incremental inventory tracking | `_ww_core` latches the balanced inventory on the opening ledger rows; `WWI.split` (`l5_btc5m_ww_inventory.py` 179) on every step line | `test_trace_carries_candidates_economics_and_core_split_on_the_step_line`; replay columns core / incremental | reporting only, by design; no decision reads it. Not carried into the settlement audit or any dashboard. |
| all-in costs | inventory cost from `_profit_lock_state` (fills + venue fees, as the existing guards); planner `fee` in the price cap (`pair_ceiling - 2 fee - opposite bid`) and in every `stay` tuple (`_ww_inventory` ~7300) | every e2e scenario asserts payoffs from the ledger costs; `test_vectors_match_the_existing_guards_convention` (pure) | the harness maker fee is 0, so the fee > 0 branch of the planner is proven at pure-function level only. Rewards and rebates are not counted (correctly: none credited). |
| outstanding / uncertain orders | `stay` = pending + cancel-in-flight + kept + newly planned legs (`_ww_inventory` ~7286-7312); `WWI.worst_vector` (147) | `_assert_limits` on every step of scenarios 1 to 5 (worst case with all outstanding orders >= -budget; subset-risk passes); `test_2_partial_fill_...`; walk-through tests (worst case >= 0 on every step) | cancel-in-flight is exercised by the harness's one-read cancel lag but has no dedicated assertion; pure test `test_every_outstanding_order_is_counted_filled_adversely_in_the_room`. |
| both settlement payoffs, globally | `WWI.payoff` (141), `worst_vector`, `matched_locked` (163), `floor_of` (173), admission in `WWI.plan` (213); unchanged `risk_fn` on the whole set | `test_1_trending_no_reversal_1830z_loss_is_bounded_by_the_floor` (4 settings); `test_3_1855z_...`; `test_executable_49_51_paths_new_vs_c103`; property test | per window (one market), as the controller is. No cross-window or cross-market portfolio. |
| falling-side dynamically sized maker accumulation | `WWI.plan`: price `min(bid - add_ticks, key - ladder_step, ceiling cap)`, size from floor room, halved to fit `risk_fn` / extend guard; called from `_mh_propose` (~7538) | C1 / C2 and illustrative A / B (adds 0.27 x 0.09, 0.17 x 0.14, 0.07 x 0.01, post-only); `test_3_1855z_...`; replay census | sizes are small at the default floor (section 4). Live cancel/replace churn not measured. |
| reversal acquisition on marginal economics | opposite side of an unmatched add: the existing completion rungs (`MH_RUNG`, pair <= 0.96, relief 0.98), kept by `_ww_inventory`; once balanced again, the newly fallen side gets its own adds, capped at `pair_ceiling - opposite bid` | `test_4_repeated_reversals_accumulate_on_both_sides_without_new_pair_initiations`; C1 (DOWN rungs 0.71, 0.59 fill at the reversal); `test_6_completion_rungs_of_an_unmatched_add_are_the_cycle_planners_own` | there is no separate reversal order type: while unmatched, the opposite side is bought only up to balance (completion), never beyond it. |
| core quantity as milestone, not cap or quota | no gate on quantity anywhere in `plan`; `split` reports `milestone_multiple` | `test_milestone_path_d_incremental_quantity_vs_core` (0.53x at the default floor; > 1x and > 2x with a budget; then `LIMIT:PER_SIDE` / `LIMIT:EXPOSURE`); `test_4_...` | at the default setting the milestone is not reached in one window: the floor, not the core size, caps incremental quantity (0.53x on a three-reversal script; about 3 to 7% of the core in the replay). |
| no discrete pair initiation per add | `_ww_inventory.strip` removes every `MH_INIT` leg; `cycle_plan(no_same_side="WW_INVENTORY")` turns ladder-down off | walk-through tests assert no `MH_INIT` order on any path; `test_4_...`; OFF parity against `d21f04d7` (`test_l5_btc5m_ww_inventory_parity.py`) | - |

## 10A. Owner clarification of 2026-12-15 20:52Z (5-contract equal core): minimal change, removable layers, blockers

- **Desired core:** equal quantities, gross payout at least $5 either way = 5 contracts a side. The controller
  already opens an EQUAL two-sided core; its size is one existing parameter (`open_qty`, 0.50). **The minimal
  change for a 5-contract core is that parameter plus the limits it breaks** (table in section 7: per side
  1.20, exposure 2.00, unmatched 0.40, window loss 0.50, taker terms, campaign and daily loss). No code change is
  needed for the core itself. **Not authorized, not changed, not proposed here.** Executable equivalent today:
  0.50 a side, gross $0.50, net +$0.025.
- **Gross vs net:** $5 gross at the owner's illustrative 0.30 / 0.70 costs $5.00: net zero. Net comes only from
  buying the pair under $1 (maker 0.28 + 0.67 = 0.95: +$0.25 on 5 contracts, if both legs fill).
- **No-reversal residual losses, explicit (section 7):** per window at the executable size, C103 -$0.21 (49/51)
  and -$0.115 (30/70); the new controller +$0.0007 / +$0.0012 at the default floor. At 10x: -$2.10 / -$1.15
  against +$0.007 / +$0.012.
- **What was built beyond the minimum, and what could be removed:** the diff is one pure module (347 lines) and
  about 200 lines of glue in the existing controller; no new service or controller.
  - Needed for the owner's behaviour: strip the fixed pair, one falling-side maker bid sized from the payoff
    vector, all outstanding orders counted, existing completion rungs for the reversal, fail-closed switch.
  - **Removable without changing the default behaviour** (each is OFF or neutral at the proposed setting):
    `hold_ticks`, `retain`, `clip_frac`, `risk_budget_usd` (replay does not support a budget), the core latch
    `_ww_core` / `split` (reporting only), and the order-slot reservation replan (about 25 lines; without it adds
    simply wait while two completion rungs rest). Removing them would cut roughly a third of the module and of the
    glue. Not done here, to keep the tested artifact stable; it is a mechanical follow-up if the owner prefers the
    smaller diff.
  - **Smallest possible alternative:** no new code at all. `L5_BTC5M_CYCLE_PROFIT_GUARD_MODE=BOTH` with RETAIN 0
    (already in the release) removes the fixed cycles, which is where 93 to 94% of the modeled improvement over
    C103 comes from. It does no falling-side accumulation.
- **Actual remaining blockers:**
  1. No owner approval for an exact SHA; nothing is armed.
  2. No evidence the accumulation itself earns anything: replay +0.07 to +0.11 per 91 windows against
     opening-only, within noise; replay has no live parity.
  3. At the approved limits and a 0.50 core, the default floor keeps adds to 0.01 to 0.25 shares. Meaningful
     accumulation needs a larger core (limits) or a risk budget (replay: no better, slightly worse).
  4. One-legged openings remain the largest modeled loss source and are untouched.
  5. A 30/70 start is not opened at all (band), and no tested admission rule beats the band.
  6. This branch is not merged with the fee-booking fix or any release branch; the full test suite was not run.
- **Next bounded validation package (for owner decision; needs approval for an exact SHA):** C103 terms and
  limits unchanged, `L5_BTC5M_WW_INVENTORY=ON` with default params (section 3), one market, maker-only adds, a
  fixed number of windows, settlement audit per window split into core, incremental matched and residual, and
  the planner's per-step trace kept as evidence. Pass/fail on: no window with a completed core settles below
  zero, add fills and their completions counted, cancel/replace volume within the request budget. It measures
  execution and the bound, not profit.

## 11. Tests run

| run | result |
|---|---|
| `tests/test_l5_btc5m_ww_inventory.py` (new: params, payoff-vector admission, scenarios 1-7) | 73 passed |
| `tests/test_l5_btc5m_ww_inventory_parity.py` (new: OFF vs base `d21f04d7`, 26 e2e runs + 6 sim scenarios) | 8 passed |
| `tests/test_l5_btc5m_ww_inventory_walkthrough.py` (new: pinned document, band refusal, C1 / C2 new vs C103, milestone path D, guard interaction on 4 paths) | 10 passed |
| the three files above + `test_l5_btc5m_open_admission_v2.py`, `test_l5_btc5m_cycle_leg_risk.py`, dockerfile import closure, image deps, e2e acceptance, maker hybrid (one run, final code) | 276 passed |
| `tests/test_l5_btc5m_cycle_profit_guard*.py` (5 files, incl. base-commit parity) | 372 passed |
| replay, 6 study arms x 2 fill models x 91 windows, run three times (third run with 9 admission arms added) | 1,092 items, 0 errors, identical tables each time; 2,730 items in the third run, 0 errors, 0 reservation violations |
| `opening_admission_eval.py` (opening-only model, deterministic) | run twice, same output |

**The full test suite was not run.**

## 12. Caveats and what is unverified

- One night, 91 windows, no live parity for this replay; 5 s wakes, fills inferred from public prints. Adverse
  selection on a resting falling-side bid is exactly what such a fill model can get wrong.
- The planner's economic contribution is unmeasurable here. The case for it is the bounded worst case and the
  owner's direction, not a demonstrated edge.
- The strict setting makes accumulation very small (clips of 0.04 to 0.25 shares). Meaningful size needs either
  more locked profit or a risk budget, and the replay does not support a budget.
- Filled volume falls sharply against C103 (about 69 vs 137 shares per 91 windows). No reward or rebate is counted.
- One-legged openings, the larger loss source in the replay, are untouched.
- The walk-through paths are scripted with instantaneous jumps and a fill-on-touch rule; they show what the code
  does on a path, not how often such paths occur or whether the bids would fill live.
- Opening admission analysis: one night, in-sample feature tables, overlapping placements within a window
  (window bootstrap used); R7 / R8 are post hoc. The opening-only model and the full controller differ (71 vs 75
  windows opened at the band) because the model places at 1 s resolution and the controller on 5 s wakes.
- The planner's fee > 0 branch is proven by pure-function tests only (harness maker fee is 0).
- The harness reproduces live prices, not live timing. Live reaction of the cancel/replace churn (the add is
  re-priced as the bid moves) on authorization claims and request budget was not measured.
- `hold_ticks` > 0 lets a held bid fill at a marginal pair cost above 0.96 against the then opposite bid (reported
  per step); it is not in the proposed setting.
- CLAUDE.md lists "freeze at first Win-Win" and "floor guard as a profit rule" as not distinguishable from noise.
  The strict setting is close to those; this result is consistent with that record, not a new accumulation rule.

## Files

- `src/l5_btc5m_ww_inventory.py` (new), `src/l5_btc5m_execution.py` (glue), `deploy/l5_btc5m_live/Dockerfile` (COPY).
- `tests/test_l5_btc5m_ww_inventory.py`, `tests/test_l5_btc5m_ww_inventory_parity.py`,
  `tests/test_l5_btc5m_ww_inventory_walkthrough.py`.
- `analysis/l5/btc5m/winwin_inventory/`: `replay_ww.py`, `aggregate.py`, `replay_results.json`, `walkthrough.py`,
  `WALKTHROUGH.md`, `HELDOUT_SIDE_BY_SIDE.md`, `opening_admission_eval.py`, `opening_admission_results.json`,
  this report.
