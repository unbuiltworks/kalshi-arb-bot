# Completion payoff correction (offline, default OFF)

Base `a6ab58251585c57347afdc7c2eff9a2406967d6c` (dev/l5-btc5m-c104). Branch `dev/l5-btc5m-completion-payoff`.
**Offline code and SIMULATED replays only.** Nothing was deployed, armed or changed on any campaign. Every table is
a replayed *decision*: not a fill, not a settlement, not profit. Whether any re-priced maker order would have
FILLED at the venue is **unknown**.

## 1. What actually decided the incidents

The reference lane runs `L5_BTC5M_WINWIN_SEED=ON` (two_sided_open) with `L5_BTC5M_C6_INTEGRATED=ON`. There:

* **Adaptive completion (`src/l5_btc5m_adaptive_completion.py`) is advisory.** With C6 integrated the executor
  drops every core order op (`src/l5_btc5m_execution.py`, "C6 INTEGRATED ... the core's ops are a trace",
  `c6_core_ops_advisory`, `todo = []`) and the Win-Win mode owns every placement (`WINWIN_MODE_OWNS_PLACEMENT`).
  Its `HOLD_BETTER` / `EV_BETTER` lines never held or sent anything (live 01:15Z 122 s: it logged
  `CANCEL_TO_REPRICE`; nothing was cancelled or placed).
* **The placement owner is `WW.propose_set` through `DI.engine`.** Its light-side completion price is
  `min(side bid, T(t) - fee - heavy-side AVERAGE lot cost)` plus patience on an admissible resting price.

That pair-cost cap is the gap:

| | filled inventory | cap applied | market | what the portfolio payoff says |
|---|---|---|---|---|
| 00:50Z 85.7 s | UP 0.62 (0.5@0.41 + 0.12@0.13), DOWN 0.5@0.49 | T 0.93 - UP avg 0.356 = **0.57** | DOWN bid 0.88 | UP +0.1544 / DOWN +0.0344 now; 0.12 DOWN at 0.87 gives +0.05 / +0.05, at 0.88 +0.0488 / +0.0488 |
| 01:15Z 18.7 s | DOWN 0.5@0.50 | T 0.90 - 0.50 = **0.40** (leg at 0.39) | UP bid 0.56, then 0.66+ | hold -0.25 / +0.25; completion at <= 0.60 locks >= -0.05 (the existing budget) |

The 0.12 add is asked to carry the whole heavy average (dominated by the opening lot, already paired at 0.49), so
its complement can never reach the market. The placement owner has no bounded-loss completion path at all.

Fill probability: the engine's `fill_prob` is a three-step table (0.75 / 0.5 / 0.25 / 0) of training-tape
price-drop quantiles by time left. It is not constant in code (01:15Z UP 0.39: 0.5 at 18.7 s, 0.25 from 41.8 s,
0 from 144.7 s; 00:50Z DOWN 0.57: 0.25, then 0 from 104 s) but is flat inside each step and blind to price level.
It did not cause the holds: rest scoring only cancels on a negative value and a deep bid always scores positive.

## 2. Existing switches: neither fixes either incident

Both live in one block of `propose_set` guarded by `if _rp == "OFF" or est0 or not qty[o] > qty[s]: continue`
(`est0` = initial pair established), and both keep the same cap.

* `L5_BTC5M_WINWIN_COMPLETION_REPRICE` (unset = C4, or `DYNAMIC`): only before the initial pair; removes the
  patience so the leg tracks `min(bid, T - fee - heavy avg)` upward (DYNAMIC: expected-net price under that cap).
* `L5_BTC5M_WW_COMPLETION_CONTINUOUS=ON`: the same tracking while REPRICE=OFF, pair cost also capped at 0.96.

Replayed through the real runner/executor/engine (`test_existing_switches_do_not_address_either_incident`):

| switch | 00:50Z (post-pair complement) | 01:15Z (one-legged opening) |
|---|---|---|
| reference (REPRICE=OFF) | DOWN complement 0.57 .. 0.61 | UP 0.39 until the late phase, then 0.48 (5 order events) |
| REPRICE unset (C4) | identical order sequence | UP 0.41, 0.43, 0.44, 0.46, 0.48 (13 events); market 0.56-0.98 |
| REPRICE=DYNAMIC | identical | same ladder (13 events) |
| WW_COMPLETION_CONTINUOUS=ON | identical | same ladder, <= 0.48 |

## 3. The correction

Switch **`L5_BTC5M_WW_COMPLETION_PAYOFF`**: unset / anything else = unchanged; exactly `ON` = both classes;
exactly `ACCUMULATION` = the profitable class only. It is an additional cap inside the existing light-side
completion pricing of `propose_set` (no new controller/layer), so cap room, any-subset limits, reserve, retention,
pre-send, reservation and the post-only guard all still run on the result.

For a completion of `g` light-side shares at `px`:
`worst_after(px) = qty[light] + g - cost[UP] - cost[DOWN] - g*(px + fee)` (the payoff under either outcome when
`g` is the whole gap). Only filled inventory is counted; other outstanding orders are covered by the unchanged
any-subset risk check.

* **ACCUMULATION (profitable complement).** Highest `px` with
  `worst_after >= max(matched*(1-T), worst_now + max(0.002, g*(1-T)), 0.002, locked high-water)`:
  the whole matched inventory still costs <= the same pair target `T(t)`; the minimum payoff rises by at least
  the pair margin on the completed shares (never bought above `T - fee`; near-$1 completion stays locked);
  and **profit protection**: the completion restores at least the highest floor the filled inventory already
  locked (`WW.high_water`), so an add plus its complement never surrender accumulated locked profit. No
  expected-value tie-break. Never locks a loss.
* **RECOVERY (loss-reducing).** Mode `ON` only; only while the initial pair is not established, the worst
  case is negative, and a completion *at the side's bid* would itself lock a loss (until then the opening leg
  keeps its unchanged patience). Highest `px` with `worst_after >= max(-budget, worst_now + 0.002)`; `budget`
  is the existing `L5_BTC5M_AC_LOSS_BUDGET_USD` (0.05), honoured only with `L5_BTC5M_ADAPTIVE_COMPLETION=ON`,
  else 0. No budget or limit is raised.
* Price = `min(side bid, cap)`: post-only, never above the bid, never crosses; it only ever raises the price the
  unchanged rules give. Sizes unchanged; with a ladder the payoff completion alone at the whole gap is tried
  before any scaled-down set (a scale would shrink the complement while still extending the heavy side).
* **Market beyond the cap** (01:15Z after 30 s; 00:50Z after 100 s): the bid **rests at the cap** and is never
  moved above it. If the market never trades back, nothing completes and the window settles as it did live.
  Above-budget completion is impossible by any path; there is no taker path.
* **Churn.** An own resting completion is kept within 1 tick of the target (or leading the bid inside the cap);
  re-priced up only when the target moved >= 2 ticks and it has rested the existing dwell
  (`L5_BTC5M_AC_MIN_DWELL_S`, 20 s; unknown age = keep); withdrawn at once if above the cap. Cancel-first replace
  is unchanged. Rest scoring does not withdraw a payoff completion on the single order's directional edge, and
  the engine's 1-tick hysteresis cannot hold it above its cap.
* **Fill probability.** `DI.fill_prob_distance` reads the same table continuously in the distance from the
  touch (the piecewise-linear model `WW.dynamic_completion_price` already uses) and is logged per resting order
  as `p_fill_distance` + `ticks_from_touch`. **Trace only.** Feeding it into rest scoring changed unrelated
  cancels on 2 of 9 parity paths (one lost fill), and it does not lower the figure for far orders because the
  table is price-level blind. Completion decisions no longer use
  a fill probability. A better table needs fill evidence; none was invented.

Files: `src/l5_btc5m_winwin_seed.py` (switch, `payoff_completion_cap`, `payoff_completion_quote`,
`_payoff_late`, block (3a) + plan order in `propose_set`), `src/l5_btc5m_dynamic_inventory.py` (`own_age`
pass-through, rest-scoring exemption, hysteresis guard, `fill_prob_distance` trace),
`src/l5_btc5m_execution.py` (`_winwin_own_age`, passed only with the switch set), `src/l5_btc5m_runner.py`
(one trace key). `src/l5_btc5m_adaptive_completion.py` is untouched.

## 4. Incident replays (SIMULATED decisions)

Method: production runner + executor + engine on the fix2 simulated venue, reference-lane strategy configuration,
the book and `p_up` of each live step, and **only the recorded live fills** as fills. Sim step k (5 s cadence)
carries live step k, so the controller clock runs about 13% slow against the live one (pair target `T(t)`,
dwell and the late phase are reached a few steps later than live). Rows without activity are omitted.
"payoff IF FILLED" is conditional; no fill is assumed. Fidelity with the switch unset: 01:15Z reproduces the live
order sequence (prices, sizes; the late 0.48 re-price lands later on the slow clock); 00:50Z reproduces the
opening pair, the 0.12@0.13 add and the 0.57-0.62 complement cap, but places heavy-side UP extend bids
(0.01-0.07) earlier than live and scales the first complement to 0.03 (live 0.12).

#### 0050z

| live t (s) | UP bid/ask | LIVE orders (recorded) | replay, switch unset | replay, switch ON | rule (class / why / price) | payoff now UP / DOWN | payoff IF FILLED UP / DOWN |
|---|---|---|---|---|---|---|---|
| 6.7 | 0.45/0.47 | place UP 0.41 x0.50; place DOWN 0.49 x0.50 | place UP 0.41 x0.50; place DOWN 0.49 x0.50 | place UP 0.41 x0.50; place DOWN 0.49 x0.50 |  |  |  |
| 57.0 | 0.17/0.18 | place UP 0.13 x0.12 | place UP 0.13 x0.12 | place UP 0.13 x0.12 |  |  |  |
| 85.7 | 0.11/0.12 | place DOWN 0.57 x0.12 | place UP 0.07 x0.12; place DOWN 0.57 x0.03 | place DOWN 0.87 x0.12 | ACCUMULATION / PLACE / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 104.0 | 0.04/0.05 | cancel x1 | cancel UP 0.07 | place UP 0.01 x0.50 | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 109.9 | 0.03/0.04 | place DOWN 0.58 x0.12 | place UP 0.03 x0.25 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 116.1 | 0.03/0.04 | cancel x1 | cancel UP 0.03 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 122.0 | 0.03/0.04 | place DOWN 0.59 x0.12 | place UP 0.03 x0.25 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 128.3 | 0.03/0.04 | cancel x1 | cancel UP 0.03 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 134.2 | 0.02/0.03 | place DOWN 0.59 x0.12 | place UP 0.02 x0.25 | cancel UP 0.01 | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 140.4 | 0.02/0.03 | cancel x1 | cancel UP 0.02 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 146.4 | 0.03/0.04 | place UP 0.01 x0.50; place DOWN 0.59 x0.12 | place UP 0.03 x0.25 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 153.2 | 0.02/0.03 | cancel x1 | cancel UP 0.03 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 159.7 | 0.02/0.03 | cancel x1 | place UP 0.02 x0.25 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 165.6 | 0.02/0.03 | place DOWN 0.6 x0.12 | cancel UP 0.02 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 171.8 | 0.01/0.02 | place UP 0.01 x0.50 | place UP 0.01 x0.50 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 178.8 | 0.01/0.02 | cancel x1 | cancel UP 0.01 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 185.3 | 0.01/0.02 | - | place UP 0.01 x0.50 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 219.8 | 0.02/0.03 | place DOWN 0.62 x0.12 | place DOWN 0.61 x0.12 | place DOWN 0.87 x0.12 | ACCUMULATION / PLACE / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 225.7 | 0.01/0.02 | - | place UP 0.01 x0.50 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |
| 231.4 | 0.01/0.02 | - | cancel UP 0.01 | - | ACCUMULATION / KEEP_HYSTERESIS / 0.87 | +0.1544 / +0.0344 | +0.0500 / +0.0500 |

Order events in the window: switch unset 25, switch ON 9.


#### 0115z

| live t (s) | UP bid/ask | LIVE orders (recorded) | replay, switch unset | replay, switch ON | rule (class / why / price) | payoff now UP / DOWN | payoff IF FILLED UP / DOWN |
|---|---|---|---|---|---|---|---|
| 4.2 | 0.44/0.45 | place UP 0.39 x0.50; place DOWN 0.5 x0.50 | place UP 0.39 x0.50; place DOWN 0.5 x0.50 | place UP 0.39 x0.50; place DOWN 0.5 x0.50 |  |  |  |
| 18.7 | 0.56/0.57 | - | - | - | KEEP_DWELL | -0.2500 / +0.2500 |  |
| 24.5 | 0.56/0.58 | - | - | - | KEEP_DWELL | -0.2500 / +0.2500 |  |
| 30.6 | 0.66/0.68 | - | - | cancel UP 0.39 | RECOVERY / REPRICE_TARGET_MOVED / 0.6 | -0.2500 / +0.2500 | -0.0500 / -0.0500 |
| 36.2 | 0.71/0.72 | - | - | place UP 0.6 x0.50 | RECOVERY / PLACE / 0.6 | -0.2500 / +0.2500 | -0.0500 / -0.0500 |
| 213.3 | 0.71/0.73 | cancel x1 | - | - | RECOVERY / KEEP_HYSTERESIS / 0.6 | -0.2500 / +0.2500 | -0.0500 / -0.0500 |
| 219.1 | 0.62/0.65 | place UP 0.48 x0.50 | - | - | RECOVERY / KEEP_HYSTERESIS / 0.6 | -0.2500 / +0.2500 | -0.0500 / -0.0500 |
| 247.6 | 0.96/0.97 | - | cancel UP 0.39 | - | RECOVERY / KEEP_HYSTERESIS / 0.6 | -0.2500 / +0.2500 | -0.0500 / -0.0500 |
| 253.2 | 0.89/0.91 | - | place UP 0.48 x0.50 | - | RECOVERY / KEEP_HYSTERESIS / 0.6 | -0.2500 / +0.2500 | -0.0500 / -0.0500 |

Order events in the window: switch unset 5, switch ON 5.


00:50Z: the complement is placed at 0.87 (bid 0.88) for the full 0.12 and then rests there; one order instead of
the live seven re-pegs between 0.57 and 0.62. From 92.8 s the DOWN bid was 0.87-0.99, i.e. at or above the
order; the recorded DOWN ask touched 0.88 once (98.5 s) and never 0.87. **No evidence that it would have filled.**

01:15Z: the 0.39 leg is kept by the 20 s dwell on the two steps where UP was bid 0.56 (in live timing the dwell
would have expired at the 24.5 s step), withdrawn, and re-placed at the budget cap 0.60 when UP is already
0.66-0.71; it rests there to the end, one re-price in the window. The recorded UP ask came back to 0.58 once
(122.2 s), below the resting 0.60: in the simulated what-if where that fills, the pair locks -0.05 instead of the
live -0.25. That is a what-if, not a result. If it had not filled, the outcome equals live.

## 5. 01:35Z and 01:40Z

**01:35Z (positive case).** Three complete add + complement cycles: DOWN adds 0.12 at 0.17 / 0.28 / 0.30, UP
complements 0.12 at 0.54 / 0.57 / 0.60, final UP 0.86 / DOWN 0.86, floor +0.1148 (venue-settled per the session
report). The step traces miss the fill of the third add (the lane ledger shows it between 181 s and 195 s: held
DOWN 0.74 -> 0.86, own exposure +0.036); step `fills` lists must be treated as incomplete. The UP 0.60 complement
was the unchanged rule (T 0.966 - DOWN avg 0.366) and nothing was surrendered.
The correction does not suppress any of these complements: it can only *raise* a completion price, never remove
or lower one. What it changes for this shape, with the switch set: when the light side's bid is above the
unchanged price, the complement is bid higher, up to the price that restores the previously locked floor. At the
third cycle (UP bid 0.82) that is UP 0.70 instead of 0.60: if filled, floor +0.1028 (the prior lock) instead of
the +0.1148 the patient 0.60 achieved when UP pulled back. So on this window the corrected rule would have
traded up to 0.012 of locked profit for not depending on the pull-back; it is the same trade that fixes 00:50Z.
Without the high-water term it would have chased the 0.82 bid (`test_0135z_complement_never_surrenders_locked_profit`).
A balanced inventory is never touched; the small falling-side add is left to the unchanged accumulation policy.

**01:40Z** (UP 0.5@0.28 filled, DOWN leg 0.61 never filled, -0.14). Same shape as 01:15Z; covered by RECOVERY.
Break-even for DOWN is 0.72, the budget cap 0.82. Evaluating the rule on the recorded book: patience until the
DOWN bid passes 0.72 (about 48 s), then join the bid (0.80 at 53.8 s) subject to dwell/cancel-first, then rest
at 0.82 while DOWN ran to 0.91-0.98. Not replayed end to end; whether 0.80-0.82 would have filled is unknown.

## 6. Side effects on the nine synthetic parity paths (reference configuration; SIMULATED)

| path | unset: sends/cancels/fills | ACCUMULATION | ON |
|---|---|---|---|
| oscillating | 8/6/2 | identical | 8/5/3 |
| one_way | 4/3/1 | identical | 6/5/1 |
| flat50 | 13/11/2 | identical | identical |
| low_osc | 10/9/1 | identical | 8/4/4 |
| high_osc | 7/5/2 | identical | identical |
| up_trend | 4/3/1 | identical | 16/12/4 |
| reversal | 4/3/1 | identical | 12/7/5 |
| fast_osc | 2/0/2 | identical | identical |
| drop_recover | 8/6/2 | identical | identical |

`ACCUMULATION` changes nothing on these paths. `ON` changes five of nine, all through RECOVERY of a one-legged
opening once the touch is beyond break-even (e.g. `oscillating`: completes at a locked -0.005 where the unchanged
controller stayed one-legged; the later orders are the unchanged post-pair accumulation). On a path that reverses recovery gives up a later profitable completion for
a small certain loss: that trade-off is inherent to the rule and is an owner decision.
Orders per window with `ON`: incidents 9 and 5 events (25 and 5 unset); parity paths at most 16 sends
(`up_trend`; the pair completes early and the unchanged post-pair accumulation then runs).

## 7. Not verified

* No venue fill evidence for any re-priced order; no settled result; no claim about economics.
* The replay is a simulated venue with a 5 s cadence; 00:50Z fidelity is partial (see section 4).
* 01:35Z is covered by a rule-level test on the ledger state, not an end-to-end replay (its step traces lack a fill); 01:40Z / 02:00Z not replayed.
* Only the focused suites were run (see the hand-off message for results); the full suite was not.
