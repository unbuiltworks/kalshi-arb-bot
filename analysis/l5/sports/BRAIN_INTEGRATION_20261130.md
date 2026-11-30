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
