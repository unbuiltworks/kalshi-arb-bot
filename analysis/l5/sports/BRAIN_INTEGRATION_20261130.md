# L5 brain on the D ladder: integration and gate audit (30 Nov 2026)

Branch `dev/l5-brain-integrated` (shared with PR #254's author). Development
only: nothing here is deployed; every flag is off by default.

## Flags

| Flag | Default | Effect |
|---|---|---|
| `PMUS_REWARD_LEDGER` | off | reward measurement (see `REWARD_LEDGER_ACCESSOR_20261130.md`) |
| `PMUS_L5_BRAIN` | off | PR #254: `strategy_action` + `choose_plan` restrict the additions the ladder admitted; this branch adds the decision log, outcomes and learning (logs only) |
| `PMUS_L5_BRAIN_ACT` | off | needs `PMUS_L5_BRAIN`: the brain's wider choice is executed (sub-plans of the admitted set, discretionary cancels, hold, early release) and learned facts reach the PR's policy |
| `PMUS_L5_BRAIN_LEARN` | on when the brain is on | 0 = priors only |

## Call order (where the brain sits)

1. `Engine.run` loop: account read, `safety_check`, latch / `enforce_lock`.
2. `select()`: slate -> cheap screen (price band 0.20-0.80 of the select
   screen, `MAX_SPREAD_TICKS`, exclusions incl. cricket, scope / sports
   list) -> intl-guard token -> reward rank / activity rank / `rank_net` ->
   slots (`MAX_MARKETS`, `MAX_TRACKED`, rotation, open pace).
3. `step_market(slug)`: refresh own orders, fills, markouts.
4. `_rn1_step`: computes `new_block` / `account_block` / pause
   (`not_enabled`, `submission_lock`, `shared_halt`, `halt_new_exposure`,
   audit, pilot / daily / campaign loss stops, `account_risk`, scope,
   `kickoff_unconfirmed`, `late`, `total_cap`, `vol_pause`, `jump_pause`,
   `max_markets`, `net_not_positive`, `open_ev_gate`).
5. `_rn1_best_bid`: per side safety (`bb_no_fair`, pin, market type, depth,
   intl guard), admission at the touch; **reward ledger measurement hook**.
6. `_rn1_best_bid_ladder`:
   a. resting orders: `safety:*` -> `level_excess` -> admission at own
      price -> (progressive step) -> **brain keep / discretionary cancel
      (ACT)**; cancels are sent first;
   b. candidates per side: pause / safety -> price band and crossing ->
      **the one admission inequality** -> pair-cap precheck -> size that
      fits per-market and campaign caps;
   c. **PR #254 block**: `strategy_action` overlay, `choose_plan` over
      subsets; `act_valid` invariant;
   d. **`l5_brain_act`** (shadow; executed only with ACT): sub-plans of
      what is left, scored;
   e. `L5_BRAIN_DECISION` (visibility);
   f. `place()` for each order -> `final_gate` (caps, joint worst case,
      loss stops, pair cost, size maximum, reservations) -> submission
      lock / writer lease / request budget / pace -> venue;
   g. `l5_brain_track` (bookkeeping after the last order).
7. `report()` (heartbeat, outside the order path): `l5_brain_outcomes`
   (measure, adapt), `L5_BRAIN_OUTCOME`, `L5_BRAIN_TACTIC`.

## Gates that run before the brain

HARD SAFETY stays above the brain and is never routed to it. TACTICAL
ECONOMIC gates hide an alternative; the brain sees it in the decision log.

| Gate | Where | Class | Brain sees it? | Routed to the brain with ACT? |
|---|---|---|---|---|
| submission lock / window, writer lease, shared halt, latch | `_rn1_step`, `place` | HARD | as `blocks` | no |
| loss stops (pilot, daily, campaign, portfolio), account risk, audit | `_rn1_step`, `final_gate` | HARD | capital / blocks | no |
| per-market, one-sided, campaign spend, total unpaired caps; joint worst case | ladder, `final_gate` | HARD | `capital`, `fits_caps` | no (plans are checked against them) |
| fair value required, intl guard (not cheap / stale), market type, pin, depth | `_rn1_best_bid` | HARD | refused side, class | no |
| vol / jump pause | `_rn1_step` | HARD (owner 30 Nov) | refused side | no |
| pair cap precheck | ladder, `final_gate` | HARD (final_gate enforces it) | refused level | no |
| would cross / post-only | ladder | HARD | refused level | no |
| open pace, request budget | `place` | HARD | `request_cost` | no |
| cricket and other exclusions, 2-contract cap | select, `best_bid_qty`, `final_gate` | HARD | - | no |
| admission inequality at the level's price | ladder | required of every order | refused level with its (negative) edge | no: a price that fails it is never sent |
| price band 0.20-0.92 (`RN1.PX_MIN/MAX`) | ladder | TACTICAL | refused level | left in place (also bounds the worst one-leg loss) |
| fixed level set `PMUS_BEST_BID_LEVELS` | ladder | TACTICAL | - | **yes**: widened to 0..3 |
| "every admitted level at the largest size" | ladder | TACTICAL | options | **yes**: any subset, sizes 1..admitted |
| `level_excess` (more orders than levels) | ladder | TACTICAL | cancel class | left in place (bounds order count and the joint worst-case enumeration) |
| market ranking and slots (`MAX_MARKETS`), select band, `MAX_SPREAD_TICKS`, `net_not_positive`, `open_ev_gate` | select, `_rn1_step` | TACTICAL | `alternatives` (ranked candidates without a slot) | partly: the brain can only give a FLAT, EMPTY slot back sooner; selection and its gates choose the next market |
| 120 s idle before a flat market is released | ladder | TACTICAL | - | **yes**: `PMUS_L5_BRAIN_RELEASE_S` when a ranked candidate has a positive estimate |

## Connected inputs

| Input | Source |
|---|---|
| inventory and cost, other markets' inventory | book state (`mk["pos"]`, `mk["cost"]`) |
| pending exposure (resting + reserved), joint worst case | `RN1.committed`, `RN1.joint_worst`, `reserved_orders` |
| room under per-market / one-sided / campaign / unpaired caps | `RN1` caps, `rn1_campaign_exposure` |
| loss capacity, account room, lane cap, drawdown | `_pilot`, `_acct_risk` (last readings; no request) |
| adverse selection | learned from own fill markouts (`_l5_brain_learn`), else `PMUS_BEST_BID_AS_USD` |
| fill rate | ledger's own fills / resting contract-hours (`l5_brain_fill_rate`), else prior |
| reward | `reward_ledger_plan_value` (marginal, minimum scope, calibration); the only reward calculation |
| competitiveness | ticks behind the best bid, size at the level from the ledger's cached book |
| alternatives | `_rank_watch` / `_rank_cache` of the selection |
| request cost | closed-unfilled orders per order, signed budget counters |
| economic scorecard | settled results per sport + PAID rewards (`l5_brain_econ`) |

## What ACT can change, and what bounds it

- It can only LEAVE OUT or SHRINK additions the ladder admitted, cancel a
  resting order whose edge is below the LEARNED adverse-selection cost by
  more than `PMUS_L5_BRAIN_CANCEL_HYST_USD`, hold, or release a flat empty
  slot sooner. `act_valid` refuses any plan that is not a sub-plan of the
  admitted set; every order still goes through `place()` / `final_gate`.
- With `PMUS_BEST_BID_LEVELS` narrower than 0..3 it adds the missing levels
  as candidates (each still has to pass admission and every gate).
- Reward is 0 in the score until the ledger is calibrated.
- Learned values are clamped on every read; a cost below the configured
  allowance needs `PMUS_L5_BRAIN_DOWN_MIN_N` effective observations.

## Relative to PR #254's code

- Kept as written: `choose_plan`, `strategy_action`, `supervise`,
  `fill_economics`, the ladder block. `fill_economics` and `supervise` are
  not wired; estimates come from the one learned store.
- Added to the PR's block: `act_valid` after `choose_plan` (a plan that is
  not a sub-plan of the admitted set is not sent); with ACT, three TRUE
  facts from the learned store are passed to `strategy_action`.
- Suggested back to the PR: read the flag once per pass instead of
  `os.getenv` in the block; trim `planned` when a plan is reduced; the
  policy's `reward_increment_verified` should come from
  `reward_ledger_plan_value(...)["payable_usd"] > 0`.

## Market allocation (`PMUS_L5_BRAIN_ALLOC`, default off; added 30 Nov)

Development only. Tests: `tests/test_l5_brain_allocation.py` (real
`Engine.select()` / `step_market` / ladder / `place` / `final_gate` on a
fake venue with one book per market, `tests/l5_alloc_world.py`).

| Flags | Effect |
|---|---|
| none | nothing below is reached (byte-identical to `33c88f338` in the 4 equivalence configurations) |
| `PMUS_L5_BRAIN=1` | ranking COMPUTED and LOGGED (`L5_BRAIN_ALLOCATION`), one-off `L5_BRAIN_HISTORY`, era-weighted estimates; order / cancel / selection streams identical to `6647823bb` brain-on |
| `+ PMUS_L5_BRAIN_ALLOC_OBSERVE_SELECT=1` | still observe-only; the selection pass also runs while every slot is held (its public reads) so the log ranks CURRENT candidates. Without it, while slots are full and no existing flag runs selection, the log ranks the candidates of the last selection pass (`candidates_source`, `candidates_as_of_s`) |
| `PMUS_L5_BRAIN=1` + `PMUS_L5_BRAIN_ACT=1` + `PMUS_L5_BRAIN_ALLOC=1` | allocation acts (below) |

### Score (USD per slot-hour, THEORETICAL)

`trading - adverse - execution - inventory + learned + payable reward`

- trading / adverse: per admitted ladder level, `qty x fill rate x edge`
  and `qty x fill rate x learned adverse selection` (level decay
  `PMUS_L5_BRAIN_FILL_DECAY`). Fill rate: sport (ledger counters, shrunk),
  and a held market's own record shrunk to it. NOT split by phase or level
  beyond the decay (the ledger keeps no such counters).
- execution: learned MANDATORY cancels per slot-hour (market -> sport ->
  prior 60/h) x 2 requests x `PMUS_L5_BRAIN_ALLOC_REQ_COST_USD` (0.0005).
- inventory: `PMUS_L5_BRAIN_ALLOC_RISK_COST_PER_USD_H` (0.002) x worst-case
  unpaired dollars (inventory held included) x
  `1 + PMUS_L5_BRAIN_ALLOC_SCARCITY_K (4) x (1 - loss room / stop)`; the
  plan is trimmed to the per-market, one-sided, campaign and loss-stop room.
- learned: the sport's loss per settled GAME (one observation per game,
  era-weighted, k = 30, min n 8, steps of $0.05, bounds +-$2; a profit or a
  PAID-reward credit needs 40 current-strategy games), / 2 h.
- reward: `reward_ledger_slot_value` (measured rate of a held market; the
  ladder on an already-cached public book for a candidate; competing depth
  ex-own) -> `RA.marginal_payable` over the SET of markets held, on top of
  what each minimum group has accrued today. 0 below the minimum, 0 until
  calibrated. Two markets of one programme-period group can therefore be
  preferred together where each alone is worth nothing.

### What acting changes, and its bounds

1. ORDER + VETO supplied to `select()`: only candidates `select()` admitted
   (exclusions, band, scope, intl-guard token, market type ...) are
   reordered; nothing is added; `_try_select`, `slot_gate`, `place`,
   `final_gate` unchanged. Vetoed: a market the brain released
   (`PMUS_L5_BRAIN_ALLOC_REENTRY_S`, 1800) and a candidate whose every bid
   the campaign stop would refuse.
2. ONE release per decision, only when all hold: dwell
   (`_DWELL_S` 900), gain >= switching cost (requests of cancel + re-place
   x request cost + `_QUEUE_USD` 0.01, over `_AMORT_H` 1) + `_MARGIN_USD_H`
   0.02, persistence `_PERSIST_S` 120, `_GAP_S` 600, `_MAX_PER_H` 2;
   nothing may be blocked account-wide (`rn1_rotate_block`: lock, latch,
   stops, halts, audit, stale account), request budget not cooling, the
   candidate selectable and confirmed on its live book.
   - flat holder: bids cancelled (logged `brain:allocation_release`,
     discretionary), read back closed, then released as a rotation does;
   - one-sided inventory (needs `PMUS_RN1_SLOTS_COUNT_INVENTORY=0`,
     `PMUS_L5_BRAIN_ALLOC_SETTLE=1`): bids cancelled the same way, the
     market stays tracked / stepped / reconciled / counted in every cap,
     adds nothing (`brain:allocation_settle`) and settles on the existing
     path. Never released: in-flight or uncertain order, unconfirmed fill,
     partial fill, open completion, kickoff hold, paired inventory.
3. Ladder (in `l5_brain_act`, ACT + ALLOC): additions the campaign stop
   would refuse are left out, and below `_LOSS_ROOM_FRAC` (0.25) of the
   stop the side already held is not replenished. Only removes orders.

### Controller era of learned observations

Current strategy = an order the brain tagged, or a fill at/after
`PMUS_L5_BRAIN_ERA_START` (2026-11-30T16:30Z) in a market the best-bid
ladder quoted. Anything else counts `PMUS_L5_BRAIN_ERA_DISCOUNT` (0.2) of
an observation and can never alone move an estimate to the loosening side
of its prior. Recency: `PMUS_L5_BRAIN_HALF_LIFE_H` (168), applied when a
new observation arrives. A store written before eras is rebuilt once from
the stored fills (`L5_BRAIN_REBUILD`). Raw and effective n per bucket:
`L5_BRAIN_DECISION.learned`, heartbeat `l5_brain.buckets`,
`L5_BRAIN_HISTORY`. Price bucket is in the breakdown only, not a bucket of
the estimates.

### Not done / limits

- Fill rate is not learned per phase or level; PAID rewards are by sport,
  not by programme.
- One switch per decision: a two-market swap into one reward group is found
  only when slots are free (set search) or a holder is already in the group.
- A market left to settle keeps no completion bid until a slot is free and
  no candidate waits (`L5_BRAIN_ALLOC_RESUME`).
- Shadow prices (request cost, risk cost, queue value) are owner settings,
  not measured.

## Ready to act (30 Nov, later; all flags still off by default)

Tests: `tests/test_l5_brain_act_ready.py`. Counterfactual on the day's
tape: `BRAIN_COUNTERFACTUAL_20261130.md`.

| Flag | Default | Effect |
|---|---|---|
| `PMUS_L5_BRAIN_ACT_SCOPE` | unset = all | comma list of `plan, cancel, release, alloc, inventory`: the parts of ACT that are executed (the rest is logged as a shadow). A list with no known word executes nothing |
| `PMUS_L5_BRAIN_SWEEP` | on with the brain | sweep risk in the SCORE: a level's adverse selection is a mixture of normal flow and a jump that fills every level it passes (`AS.sweep_adverse`); jump sizes and jumps per observed hour come from the engine's own `jump_pause` record (market, then sport and phase), stored in the book key `l5_brain.jumps`. No gate reads it |
| `PMUS_L5_BRAIN_SWEEP_LEVEL_K` | 0.25 | extra cost per further level of the side one jump fills |
| `PMUS_L5_BRAIN_PAIR_MAX` | 1 | markets left to settle that may rest ONE pairing bid |
| `PMUS_L5_BRAIN_ALLOC_OBSERVE_S` | 60 | with `_OBSERVE_SELECT`: the selection pass (public reads) runs at most this often while the slots are full |
| `PMUS_L5_BRAIN_ALLOC_REQ_COST_USD` | 0.00002 (was 0.0005) | measured, see the counterfactual note |

- Replace / resize: the venue path has no amend request, so a replace is
  cancel -> read back closed and unfilled -> place through `place()` /
  `final_gate`, all in ONE pass, logged as one `L5_BRAIN_REPLACE`. A fill
  that races the cancel, or a cancel still pending, ends the pass before
  anything is placed; a reserved submission occupies its level.
- One-sided inventory (`AS.inventory_action`, scope `inventory`):
  COMPLETE, HOLD and ADD are compared on the same marginal economics and
  the best is sent; HOLD wins when neither bid is worth its cost. Nothing
  is forced and there is no timer.
- A market left to settle may rest one pairing bid on the side it does not
  hold (never more than the unpaired quantity): an ordinary best-bid
  order through admission, the pair cap, caps and `final_gate`. It is
  tagged `brain_pair`, holds no slot, and `max_markets` is lifted for that
  side only.

## Inventory selection (30 Nov, evening; all flags off by default)

Evidence, tables and verdict: `INVENTORY_SELECTION_20261130.md`. Tests:
`tests/test_l5_brain_inventory_selection.py`.

| Flag | Default | Effect |
|---|---|---|
| `PMUS_L5_BRAIN_PRICE_SCORE` | off | settled loss per contract by sport x price range (lt35 / 35to65 / gt65), one observation per game and range, prior 0, bounds +-5c; subtracted from a level's edge in the brain's score. Book key `l5_brain.px` |
| `PMUS_L5_BRAIN_SIDE_STATE` | off | side strengthening / stable / deteriorating from the fair ring (memory) and the markout mid history; learned adverse-selection cost by state (`st|<state>` against `st|all` in `l5_brain.as`); `brain:side_<state>` discretionary cancel (scope `cancel`) |
| `PMUS_L5_BRAIN_ACCUMULATE` | off | one-sided inventory: ADD next to COMPLETE when each is positive after costs (scope `inventory`) |
| `PMUS_L5_BRAIN_STATE_AS_USD` | 0 | prior cost of a deteriorating side; 0 because the history does not establish one |

None of them is read by admission, the fair-value guard, `final_gate`, a
cap or a limit. With `PMUS_L5_BRAIN=1` and none of them, the order /
cancel / selection streams and the logs are those of `275f5b074`.
