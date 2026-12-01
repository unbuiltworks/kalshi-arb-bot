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
Full suite, baseline `e215a3c49` vs this branch, on a COMPLETE checkout:

| Checkout | Baseline | This branch | Failing ids |
|---|---|---|---|
| Complete (all 1,819 files) | 12 failed, 8,001 passed | 12 failed, 8,021 passed | identical |
| Sparse (828 files; first run) | 225 failed + 11 errors, 7,634 passed | 225 failed + 11 errors, 7,654 passed | identical |

- **The 236 was an artefact of my working copy.** It was a sparse checkout (only `src/`, `tests/`,
  `scripts/`, `analysis/sports/`, `deploy/pmus_spring_l5/`), so 224 tests could not find the files
  they read (`analysis/l5`, other `deploy/` folders, `.github/workflows`, `data/`, `config`).
- **On a complete checkout 12 tests fail**, none in the sports engine or the brain:
  `test_pmus_spring_probe_readiness` (6), `test_shutdown_settlement_liveness` (2),
  `test_deploy_fallthrough_guard` (2), `test_probe_image_completeness` (1),
  `test_pmus_spring_l5_deploy` (1).
- **The 26 reported in `L5_STATUS.md`** was measured by the production session on `33c88f338` in its
  own environment. I do not have its list of failing ids, so I cannot say which 14 differ; a
  different commit and environment are the likely causes. Not reconciled.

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

## Why the nine touch-only markets differed (`diagnose.py`, `diagnose_output.txt`)
Same replay, logs kept; no new inputs.

In all nine the first divergence is the same: the engine's touch failed admission, so it added
nothing, and the brain rested a bid one or two ticks behind the touch that passed. From there the
two arms hold different orders at different times.

What the brain's choice was based on at those decisions:

| Input | Value used | Market-specific? |
|---|---|---|
| Fill probability | Configured prior: 0.1 per contract-hour x 3 h, halved per tick behind the touch | No |
| Adverse selection | Configured allowance, $0.01 per contract | No (no learned sample) |
| Inventory valuation | Not involved: every first divergence was from a flat position | — |
| Reward | Not in the choice (ledger off; payable 0) | — |
| Edge | Fair minus price: $0.025 at the first admitted level | Yes (the recorded fair) |

So the brain always took the admitted level nearest the touch (0.15 x $0.015 beats 0.075 x $0.025).
It had no information about whether the other side would fill.

Where the $0.45 came from (flag on minus off):

| Source | Amount | Markets |
|---|---|---|
| Pair edge | −$0.15 | Worse pair prices in alvmez (−0.11), darkho (−0.12), sea-lec (−0.06); better in lal (+0.06), den-tor (+0.04), fedcar (+0.02), willei (+0.02) |
| Settlement of single legs | −$0.30 | Off-arm lone legs that won, paired in the on-arm: fedcar (−0.26), lal (−0.27). Off-arm lone leg that lost, paired in the on-arm: den-tor (+0.59). On-arm lone leg that lost: darkho (−0.35). jesflo (−0.01) |

Two thirds of the difference is which single legs won at settlement, on five markets. The rest is
entry timing. Neither is a judgement the brain made with information: its fill and adverse-selection
inputs were defaults. Better candidates do not help until those estimates carry market information.
