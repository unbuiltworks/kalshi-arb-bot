# Completion payoff correction (offline, default OFF)

Base `a6ab58251585c57347afdc7c2eff9a2406967d6c` (dev/l5-btc5m-c104). Branch `dev/l5-btc5m-completion-payoff`.
Two default-OFF switches: the maker completion payoff rule (sections 1-6) and the opening taker recovery
(section 7). **Offline code and SIMULATED replays only.** Nothing was deployed, armed or changed on any campaign. Every table is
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
  Above-budget completion is impossible by this rule; it never sends a taker (the separate opening taker recovery is section 7).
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

## 7. Opening taker recovery for the SEED controller (second switch, default OFF)

Owner direction: maker where possible, a price-protected marketable order when necessary to establish the
initial balanced core; the initial pair may cost more than $1; reuse the existing opening taker functionality.

### 7.1 What already existed, and what the SEED controller could reach

| mechanism | switch(es) | what it does | reachable on the reference lane (SEED + C6, M off)? |
|---|---|---|---|
| taker pair completion | `L5_BTC5M_TAKER_COMPLETION=YES` + probe grant + envelope `taker_allowed` + `L5_BTC5M_TAKER_COMPLETION_MAX_USD` | crosses a `STRADDLE_COMPLETION` only when the pair locks >= 1c **profit** after fee and slippage (`completion_taker_fault`) | No: the Win-Win set step owns placement and only proposes post-only orders; and its economics gate forbids a pair above $1 by construction |
| `TAKER_NEVER_SENT` | none | `_order_fault` refuses every non-post-only order unless one of the named exceptions passed its own gate | always in force |
| envelope `taker_allowed` | `L5_PERSISTENT_ENVELOPE` | `may_submit` refuses any crossing order without it; reference lane has `false` | always in force |
| taker opening pair (H1) | `L5_BTC5M_TAKER_OPEN=YES` + params | buys BOTH opening legs as takers on a flat window (pair cap 0.90..1.06) | reachable, but it replaces the maker opening instead of recovering it |
| **M's opening taker fallback** | `L5_BTC5M_MAKER_HYBRID=YES` + `L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK=YES` (+ `L5_BTC5M_MH_OPEN_STATES=ON`, `_MH_OPEN_RECOVERY_PAIR_CAP` <= 1.12, `_MAX_LOSS_USD` <= 0.10) | `_mh_fallback_step`: one-legged two-sided opening -> cancel the resting light leg by exact id, confirm terminal, ONE capped marketable limit for the gap (walked 0.25-haircut depth, limit <= ask + slippage ticks, all-in pair incl. worst fee <= cap, opening loss <= allowance and <= window room, any-subset window risk, shared reservation), remainder cancelled | **No**: dispatched only with M on, and M on replaces the SEED proposal with the hybrid's (a different placement owner) |
| core-open (branch `dev/l5-btc5m-core-open`, b2885674, unreleased) | `L5_BTC5M_MH_OPEN_CORE_TAKER=ON`, `_WAIT_S`, `_PAIR_CAP` (<= 1.31) | a wait before M's fallback and a higher cap | No: hybrid-only, same reason; not merged here |

So the exact mechanism asked for exists (M's fallback) and already operates on the seed's own two-sided opening
rows (`WW.REASON` + `open_pair`); the only thing missing was a way to run it without switching the placement
owner to M.

### 7.2 The wiring (no new execution machinery)

`L5_BTC5M_WW_OPEN_TAKER_RECOVERY` (exact `ON`; unset = one env read, nothing else) runs the same
`_mh_fallback_step` / `_mh_fallback_place_fault` before the Win-Win set step while M is off. Every existing gate
is kept: envelope `taker_allowed` true, this step's probe verdict ok, book age <= 3 s, no unrelated residual, no
uncertain order, no same-side order of ours open at POST, planner-priced leg only (single use), `may_submit`,
pre-send and reservation checks. Changes to the reused code are three lines of configuration source plus:

* the trigger does not use M's "rapid recovery": it is **wait OR move** (`MH.fallback_trigger`);
* "move" is measured from the light side's best bid **when the opening was first seen resting** (stamped once
  on the durable opening row), not from our resting price: the seed's opening rests several ticks under the bid
  by design, so the hybrid's measure would fire on every one-legged opening at once (00:50Z: it would have paid
  a -0.01 taker pair 10 s before the maker leg filled for +0.05).
* once the window's inventory has been balanced with both sides held, the opening is latched complete
  (`mh_open_complete`) and the taker is never used again in that window; accumulation and complements stay
  maker-only (section 3).

Terms (env). The first two have **no default**: missing or out of range = `REFUSED:PARAMS_INVALID`, no taker.

| key | range | default | meaning |
|---|---|---|---|
| `L5_BTC5M_WW_OPEN_TAKER_RECOVERY` | `ON` | unset | the switch |
| `L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP` | 0.80..1.20, cent | none | heavy ACTUAL average (incl. fees) + light limit + worst taker fee per share <= cap |
| `L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD` | (0, 0.10], cent | none | opening priced on actual fills + this leg at its limit + fee may lose at most this (and at most the window's remaining loss / unmatched room) |
| `L5_BTC5M_WW_OPEN_TAKER_WAIT_S` | 0..240 | 20 | seconds after the heavy fill is first seen |
| `L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS` | 1..20 | 3 | or the light bid this many ticks above its level at opening |
| `L5_BTC5M_WW_OPEN_TAKER_DEADLINE_S` | 0..240 | 120 | no taker after this window time |
| `L5_BTC5M_WW_OPEN_TAKER_MAX_ORDERS` | 1..2 | 1 | taker orders per window |

Fee: coefficient max(venue-reported, `L5_BTC5M_TAKER_FEE_COEF_FLOOR`, 0.11) x qty x p(1-p) at the worst price
between the walked vwap and the limit, **rounded up to the cent per order** (on a 0.5-share order the fee is
0.01-0.02, i.e. 2-4c per share), counted once in the all-in cost. Slippage: limit = min(dearest walked level +
`L5_BTC5M_TAKER_SLIPPAGE_TICKS` (1), cap price); the cost checks are made at the limit, not at the quote.

**Which limit binds.** This is NOT inside the adaptive-completion budget: `L5_BTC5M_AC_LOSS_BUDGET_USD` (0.05)
is read only by the advisory core and by the maker RECOVERY of section 3. The taker recovery has its own
allowance, `..._MAX_LOSS_USD`, which the owner must set; no existing budget or limit is raised or read
differently. On the 0.5-share core:

| pair cap (all-in) | worst opening loss per window | x 24 windows | relation to today's 0.05 |
|---|---|---|---|
| 1.05 | 0.025 | 0.60 | inside |
| 1.10 | 0.05 | 1.20 | equal |
| 1.15 | 0.075 | 1.80 | above: needs explicit authorization |
| 1.20 | 0.10 | 2.40 | above; equals the code ceiling of the allowance |

(the allowance, not the cap, is the dollar bound if the gap is larger than 0.5). Unchanged and still binding
above it: window loss 0.50, unmatched 0.40, per-side 1.20, the per-window stop 0.15, the campaign loss halt
(2.00 in the reference documents: 24 worst-case recoveries at cap 1.20 would exceed it, so the halt stops the
campaign first) and the envelope aggregates. The locked opening loss replaces the one-legged exposure
(-0.25 and -0.14 in the two incidents); it is not added to it.

### 7.3 Replays (SIMULATED)

Same rig as section 4, envelope with `taker_allowed` true, probe gate stubbed ok (the fixture carries no
campaign document), allowance 0.10. A marketable limit is filled only if the recorded offer of that step is at
or under its limit, and then at its limit (the worse price). "payoff" is under either outcome, incl. the fee.
Depth is the simulated book's; real depth, latency and the venue's IOC behaviour are not modelled.

| incident (live result) | cap | default trigger (wait 20 s / move 3) | wait 0 |
|---|---|---|---|
| 01:15Z, DOWN 0.5@0.50 (live -0.25) | 1.05 | no cross (UP ask 0.57 > cap price 0.55): unchanged | same |
| | 1.10 | no cross: ask 0.57 + 1 tick + fee = 1.12 all-in > 1.10, then the ask left: unchanged | same |
| | 1.15 / 1.20 | live 18.7 s (UP bid 11 ticks above its opening level): cancel UP 0.39, BUY UP 0.5 limit 0.58 (ask 0.57), fee 0.02 -> **-0.06 / -0.06** | same |
| 01:40Z, UP 0.5@0.28 (live -0.14) | 1.05 | no cross (wait expires at ask 0.81): unchanged | live 30.8 s: DOWN limit 0.72 (ask 0.71) -> **-0.02 / -0.02** |
| | 1.10 | no cross (0.81 + tick + fee = 1.12 > 1.10): unchanged | live 24.0 s: DOWN limit 0.74 (ask 0.73) -> **-0.03 / -0.03** |
| | 1.15 / 1.20 | live 48.1 s: DOWN limit 0.82 (ask 0.81), fee 0.01 -> **-0.06 / -0.06** | -0.03 / -0.03 as above |
| 00:50Z (second maker leg filled 10 s later, +0.05 pair) | any | no taker; identical to the unchanged controller | UP taker 0.49 -> -0.01 pair instead of the +0.05 maker pair |

Reading: a short wait protects the cheap maker opening (00:50Z) but costs in a fast one-way move (01:40Z);
wait 0 is the reverse. In 01:15Z the light side jumped 11 ticks in the same step the heavy leg filled, so only
a cap >= 1.15 completes it. 02:00Z (same shape) was not replayed. These are three windows, not a distribution:
the wait and the cap are owner parameters, not established optima.

After the taker fill every later order in the replays is post-only (asserted).

## 8. Not verified

* No venue fill evidence for any re-priced order; no settled result; no claim about economics.
* The replay is a simulated venue with a 5 s cadence; 00:50Z fidelity is partial (see section 4).
* 01:35Z is covered by a rule-level test on the ledger state, not an end-to-end replay (its step traces lack a fill); 01:40Z / 02:00Z not replayed.
* The taker recovery was not run on the nine parity paths; the readiness gate and the arming-package generator
  do not know the new switch (a package with `taker_allowed` true and these keys cannot be generated yet).
* Only the focused suites were run (see the hand-off message for results); the full suite was not.
