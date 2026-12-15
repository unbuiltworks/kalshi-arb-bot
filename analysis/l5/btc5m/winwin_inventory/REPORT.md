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

## 7. Scripted walk-through: 30/70 paths (MODELED, not live)

Script `walkthrough.py`, document `WALKTHROUGH.md`, pinned by `tests/test_l5_btc5m_ww_inventory_walkthrough.py`.

**With the approved limits the controller does not open at 30/70.** The binding constraint is the opening band
(`open_band` 0.40-0.60: both mids must be inside; refusal `OUTSIDE_OPEN_BAND`), and on path A, by the time the
book is back inside the band, the opening deadline (`open_by_s` 60; `OPEN_PAST_OPEN_BY`). Neither was changed. The
illustrative variant widens only the band, through the existing override, so the accumulation is visible; it is
not a proposal.

Generated by `analysis/l5/btc5m/winwin_inventory/walkthrough.py` through the real controller code on the e2e harness; pinned by `tests/test_l5_btc5m_ww_inventory_walkthrough.py`. Prices UP/DOWN in cents, one-tick UP book. Planner at its default params (`L5_BTC5M_WW_INVENTORY_PARAMS={}`), live C103 switches otherwise.

**Fill assumption (MODELED):** both opening legs fill in full on the first step after they rest; any other resting maker bid fills in full at its own price on the first 5 s step at which the scripted book has reached or traded through it, never otherwise. Maker fee 0. No taker order is sent on these paths. All dollar figures are per window at the live quantities.

### EXECUTABLE (approved limits unchanged, opening band 0.40-0.60)

#### Path A: 30/70 -> 20/80 -> 10/90 -> 40/60 (reversal) -> 70/30

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | refused / downsized (binding rule) |
|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | OPENING:OUTSIDE_OPEN_BAND |
| 20/80 (40-60 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | OPENING:OUTSIDE_OPEN_BAND |
| 10/90 (60-85 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | OPENING:OUTSIDE_OPEN_BAND<br>OPEN_PAST_OPEN_BY |
| 40/60 (reversal) (85-115 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | OPEN_PAST_OPEN_BY |
| 70/30 (115-300 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | OPEN_PAST_OPEN_BY |

Settles UP (MODELED): **0.0000**. Orders sent: 0, all post-only: True.

#### Path B: 30/70 -> 20/80 -> 10/90 (no reversal, to the close)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | refused / downsized (binding rule) |
|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | OPENING:OUTSIDE_OPEN_BAND |
| 20/80 (40-60 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | OPENING:OUTSIDE_OPEN_BAND |
| 10/90 (no reversal, to the close) (60-300 s) | none | none | 0.00 / 0.00 | - / - | 0.00 / 0.0000 | 0.00 / 0.0000 | 0.0000 / 0.0000 | 0.0000 | OPENING:OUTSIDE_OPEN_BAND<br>OPEN_PAST_OPEN_BY |

Settles DOWN (MODELED): **0.0000**. Orders sent: 0, all post-only: True.

### ILLUSTRATIVE VARIANT (opening band widened to 0.20-0.80 for the illustration ONLY; not proposed, not approved; every other limit unchanged)

#### Path A: 30/70 -> 20/80 -> 10/90 -> 40/60 (reversal) -> 70/30

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | refused / downsized (binding rule) |
|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | UP 0.28 x 0.50 maker (MH_OPEN)<br>DOWN 0.67 x 0.50 maker (MH_OPEN) | UP 0.28 x 0.50<br>DOWN 0.67 x 0.50 | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | DOWN add refused: NOT_FALLEN<br>UP add refused: NOT_FALLEN |
| 20/80 (40-60 s) | UP 0.17 x 0.14 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0012 | DOWN add refused: NOT_FALLEN<br>UP add sized by FLOOR room 0.0250 |
| 10/90 (60-85 s) | DOWN 0.81 x 0.14 maker (MH_RUNG)<br>UP 0.07 x 0.01 maker (MH_WW_ADD) | UP 0.17 x 0.14 | 0.64 / 0.50 | 0.2559 / 0.6700 | 0.50 / 0.0370 | 0.14 UP / 0.0358 | 0.1412 / 0.0012 | 0.0005 | UP add sized by FLOOR room 0.0012 |
| 40/60 (reversal) (85-115 s) | DOWN 0.56 x 0.04 maker (MH_WW_ADD) | DOWN 0.81 x 0.14 | 0.64 / 0.64 | 0.2559 / 0.7006 | 0.64 / 0.0278 | 0.00 / 0.0000 | 0.0278 / 0.0278 | 0.0054 | DOWN add sized by FLOOR room 0.0278<br>UP add refused: NOT_FALLEN |
| 70/30 (115-300 s) | UP 0.42 x 0.04 maker (MH_RUNG)<br>DOWN 0.26 x 0.02 maker (MH_WW_ADD)<br>UP 0.42 x 0.02 maker (MH_RUNG)<br>UP 0.38 x 0.02 maker (MH_RUNG) | DOWN 0.56 x 0.04 | 0.64 / 0.68 | 0.2559 / 0.6924 | 0.64 / 0.0331 | 0.04 DOWN / 0.0277 | 0.0054 / 0.0454 | 0.0054 | DOWN add refused: CUTOFF_OR_REMAINING_TIME<br>DOWN add sized by FLOOR room 0.0054 |

Settles UP (MODELED): **0.0054**. Orders sent: 10, all post-only: True.

#### Path B: 30/70 -> 20/80 -> 10/90 (no reversal, to the close)

| stage (window s) | orders placed: side price x qty maker/taker (kind) | fills assumed | inventory UP / DOWN | avg all-in cost UP / DOWN | matched qty / locked matched profit | residual qty / residual exposure (its cost at the side average; lost if that side loses) | payoff if UP wins / if DOWN wins | worst case incl. every resting order | refused / downsized (binding rule) |
|---|---|---|---|---|---|---|---|---|---|
| 30/70 (20-40 s) | UP 0.28 x 0.50 maker (MH_OPEN)<br>DOWN 0.67 x 0.50 maker (MH_OPEN) | UP 0.28 x 0.50<br>DOWN 0.67 x 0.50 | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0250 | DOWN add refused: NOT_FALLEN<br>UP add refused: NOT_FALLEN |
| 20/80 (40-60 s) | UP 0.17 x 0.14 maker (MH_WW_ADD) | none | 0.50 / 0.50 | 0.2800 / 0.6700 | 0.50 / 0.0250 | 0.00 / 0.0000 | 0.0250 / 0.0250 | 0.0012 | DOWN add refused: NOT_FALLEN<br>UP add sized by FLOOR room 0.0250 |
| 10/90 (no reversal, to the close) (60-300 s) | DOWN 0.81 x 0.14 maker (MH_RUNG)<br>UP 0.07 x 0.01 maker (MH_WW_ADD)<br>DOWN 0.81 x 0.07 maker (MH_RUNG)<br>DOWN 0.77 x 0.07 maker (MH_RUNG) | UP 0.17 x 0.14 | 0.64 / 0.50 | 0.2559 / 0.6700 | 0.50 / 0.0370 | 0.14 UP / 0.0358 | 0.1412 / 0.0012 | 0.0012 | UP add refused: CUTOFF_OR_REMAINING_TIME<br>UP add sized by FLOOR room 0.0012 |

Settles DOWN (MODELED): **0.0012**. Orders sent: 7, all post-only: True.

Reading of the illustrative variant:

- Path B (no reversal): the UP add at 0.17 is filled as UP falls to 0.10 and settles worthless; the window ends
  +0.0012 instead of the core's +0.025. Bounded, not avoided.
- Path A (reversal): the DOWN rung completes the UP add at 0.81 (pair 0.98, +0.0028). The move on to 70/30 then
  fills a DOWN add at 0.56 whose UP completion (0.42) never trades; the window ends +0.0054 if UP. A two-way
  swing cost most of the lock here. Still not below zero.
- At 10/90 the next UP add is 0.07 x 0.01: the floor room left is 0.0012.

**Late-cycle profit guard and cycle-leg-risk switches.** Verified by test on both paths with the guard unset,
LATE 150, BOTH (RETAIN 0, 150), SINGLE_LEG (RETAIN 0), BOTH (RETAIN 1, LATE 300) and LATE 150 with
`L5_BTC5M_MH_LEG_FILL_LOG=ON`: orders, cancels, per-step open sets and payoffs are **identical in all six**, and no
`CYCLE_PROFIT_GUARD:*` refusal is recorded. The guard is only called when the plan holds `MH_INIT` legs; with the
planner ON there are none, so it neither blocks nor cancels a falling-side add or a reversal completion. The
leg-fill log is telemetry only. The rules that do refuse adds on these paths are the planner's own
`CUTOFF_OR_REMAINING_TIME` (`min_remaining_s` 150) and `FLOOR`, and, with a risk budget, the separate existing
extend-profit guard (`EXTEND_PROFIT_GUARD`, section 4).

## 8. Tests run

| run | result |
|---|---|
| `tests/test_l5_btc5m_ww_inventory.py` (new: params, payoff-vector admission, scenarios 1-7) | 73 passed |
| `tests/test_l5_btc5m_ww_inventory_parity.py` (new: OFF vs base `d21f04d7`, 26 e2e runs + 6 sim scenarios) | 8 passed |
| `tests/test_l5_btc5m_ww_inventory_walkthrough.py` (new) | 6 passed |
| `test_l5_btc5m_open_admission_v2.py`, `test_l5_btc5m_cycle_leg_risk.py`, dockerfile import closure, image deps, e2e acceptance, maker hybrid | 185 passed (266 with the first two rows, one run) |
| `tests/test_l5_btc5m_cycle_profit_guard*.py` (5 files, incl. base-commit parity) | 372 passed |
| replay, 6 arms x 2 fill models x 91 windows, run twice | 1,092 items each, 0 errors |

**The full test suite was not run.**

## 9. Caveats and what is unverified

- One night, 91 windows, no live parity for this replay; 5 s wakes, fills inferred from public prints. Adverse
  selection on a resting falling-side bid is exactly what such a fill model can get wrong.
- The planner's economic contribution is unmeasurable here. The case for it is the bounded worst case and the
  owner's direction, not a demonstrated edge.
- The strict setting makes accumulation very small (clips of 0.04 to 0.25 shares). Meaningful size needs either
  more locked profit or a risk budget, and the replay does not support a budget.
- Filled volume falls sharply against C103 (about 69 vs 137 shares per 91 windows). No reward or rebate is counted.
- One-legged openings, the larger loss source in the replay, are untouched.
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
  `WALKTHROUGH.md`, this report.
