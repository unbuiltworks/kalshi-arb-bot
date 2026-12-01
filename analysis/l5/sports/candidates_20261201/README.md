# PMUS_L5_BRAIN_CANDIDATES — adaptive candidate generation (default OFF)

Issue #251 (Grok's design, 1 Dec 2026). Baseline: `e215a3c49` (source of release `3e2c7ccbd`, Route B).
Not deployed, not armed. Activation needs separate owner authorization.

## What changed
- `src/pmus_rn1_adaptive_size.py`: two pure helpers, `candidate_universe` and `candidate_joint_ok`.
- `src/pmus_sports_two_sided.py`: flags `PMUS_L5_BRAIN_CANDIDATES` (default 0) and
  `PMUS_L5_BRAIN_CANDIDATE_DEPTHS` (default `0,1,2`); `_l5_candidates`, `_l5_candidates_valid`;
  `l5_brain_act` takes an optional `fallback` and `joint_ok`.
- `tests/test_l5_brain_candidates.py`: 20 tests, 16 of them on the real engine path.

## Behaviour
Before: the acting brain could only drop or shrink the additions the ladder's greedy pass admitted.
With the flag (and `PMUS_L5_BRAIN=1`, `PMUS_L5_BRAIN_ACT=1`, scope `plan`): the brain chooses among
every price `touch − k ticks` (k in the depths) on either side that passes the same admission on
its own (`_bb_ok_px`: price band, no cross, `best_bid_admit`), at any whole size up to the engine's
own. The existing scorer (`choose_plan` / `act_evaluate`) picks the plan; the empty plan (no action)
is always a candidate.

Unchanged, and checked on the whole plan: levels per side, pair cap between the sides, per-market
and campaign caps with resting and unresolved orders counted (`RN1.committed`). Never decided here:
safety blocks, pauses, the submission lock, the policy overlay's limits, pairing bids, markets left
to settle. A candidate is never a price already resting and nothing is cancelled to move an order,
so queue position is kept. Every order still goes through `place()` / `final_gate`. Any error, an
invalid plan or the time budget sends the engine's own additions.

Not included (deliberately): taker execution, sizes above the engine's limit, cancelling resting
orders to re-price them, any new service or second brain.

## Regression parity
Full suite, baseline `e215a3c49` vs this branch: 225 failed / 11 errors on both, the same 236 test
ids; passes 7,634 -> 7,654 (the 20 new tests). The pre-existing failures are not from this change.

## Comparative replay (`replay.py`, `replay_results.json`)
Historical replay only. Real engine, flag off vs on, identical recorded inputs: 14 markets from the
30 Nov campaign that have recorded fair values, best bid/ask events and a settlement. Conservative
maker fill rule (a bid fills only when the touch moves below it). Sizes as in production that day
(1 contract, $1.50 a market, pair cap 0.98); admission parameters are the test world's, not
production's.

| Engine ladder | Net, flag off | Net, flag on | Markets that differ |
|---|---|---|---|
| Levels 0–3 (Config D) | −$0.63 | −$0.63 | 0 of 14 |
| Touch only (level 0) | −$0.35 | −$0.80 | 9 of 14 |

- With the production ladder the candidate set equals what the engine already admits, so nothing
  changes.
- With a touch-only ladder the brain rests bids behind the touch. On this sample that was worse by
  $0.45, driven by which single legs happened to settle as winners.
- The sample is small and biased: 11 of the 14 markets were collected because they ended one-sided.
  Price events are a log series, not a full tape.

**This is not evidence that the extension improves settled economics.** It shows the mechanism
works and stays inside the limits. A fair test needs the production tape across all markets.
