# Simplified favorite acquisition profile (2 Dec 2026, development only)

Scope: issue #251, the owner's request after the 1 Dec NBA run
(aec-nba-ind-cle-2026-12-01: about 5 h, 1 order, 0 fills; nearly every pass
refused with `bb_negative_edge`), and the follow-up comments 7330440008,
7330486203 and 7331143485. This is a simplification of the existing favorite
mode. It adds no new controller and no new architecture, and every new flag is
default off. Nothing was deployed. No Railway service, production setting,
release branch, PR or GitHub comment was touched.

**Branch.** `dev/l5-favorite-simple` =
- `dev/l5-favorite-behaviour` (b3a7c37bb, which includes the depth and hedge-depth flags);
- merged with `dev/l5-cbb-name-match` (c761815e7, college intl name matching);
- plus this change.

**Line references.**
- `N:` = this branch.
- Both are in `src/pmus_sports_two_sided.py` unless another file is named.

**Labels.**
- Every economic figure below is **SIMULATED** (a replay of recorded books) or **ILLUSTRATIVE** (a synthetic path).
- No figure is realized P&L.

## 1. Gates on the favorite-mode order path: safety vs economics

Classes:
- **A**: mandatory safety. Untouched by this change.
- **B**: economic restriction. A candidate for relaxation.
- **A+B**: both safety and economics.

| Gate | Where (N:) | Class | Changed here? |
|---|---|---|---|
| no fair → `bb_no_fair`, no new exposure | 17612; `best_bid_admit` 13647 | A | no |
| market selection blocks (`new_block`: max markets, campaign stop, account block, pauses) | step_market ~12841, passed into 17612 | A | no |
| pin (`pinned_other_side`) | 17616 | A | no |
| market-type hook (`market_type:`) | 17621 | A | no |
| minimum touch depth (`depth:`) | 17623; place 8750 | A | no |
| intl guard, **no-fresh-intl leg** (stale, missing or unmatched intl book) | 17625; pull at `_intl_check` 5089 | A | no |
| intl guard, **"not cheap" leg** (`intl/kalshi_says_not_cheap`) | 17625; pull 5089 | **A+B** (see below) | only behind `PMUS_BEST_BID_ACQ_SKIP_NOT_CHEAP=1` (default 0) |
| price band `px_min`/`px_max` and no cross (`bb_price_band`) | 17648 | A | no |
| reservation pending (`bb_reservation_pending`) | 17728 | A | no |
| vol / jump pause (`bb_pause:`) | 17734; react() 5125 | A | no |
| `best_bid_qty`: $12 per market and **$1 joint residual** over filled + resting + planned | 17558 (new fractional version: `best_bid_qty_frac` 17996) | A | sizing step only (0.01), same caps |
| campaign spend / unmatched caps (`rn1_campaign_caps`) | 17778 → 11690 | A | no |
| place(): shutdown, writer lease, safety latch, book load, stale account, account risk (daily / lifetime / drawdown), combined exposure, at-risk budget, submission lock/window, depth, scope, shared halt | 8667–8770 | A | no |
| final_gate: book_load_failed, order_unreadable, taker_not_authorized, size_above_maximum | 10307–10323 | A | no |
| final_gate: campaign loss stop, daily stop, **$3 stop counting resting**, per_market_spend, per_market_unpaired ($1), reservation_unresolved_after_restart, joint exposure | 10374–10425 | A | no |
| final_gate `pair_cost_above_cap` (0.97) | 10341 | **B, enforced in an A location** | no; the simple profile can only TIGHTEN its own hedge pricing (`PMUS_BEST_BID_ACQ_PAIR_CAP` ≤ RN1 cap) |
| maker-only (post_only) | place / final_gate | A | no |
| watchdog, reconciliation, ownership | outside this path | A | no |
| EV admission: conservative fair (band lo/hi) − px − fee − **AS 0.01** ≥ **min_edge 0.01** | `best_bid_admit` 13653-13654 | B | only behind `PMUS_BEST_BID_ACQ_FRESH_FAIR=1` / `PMUS_BEST_BID_ACQ_MIN_EDGE` (defaults = production) |
| conservative-fair haircut (fair_for conservative=True) | `pmus_directional_alloc.py:125` | B | as above |
| favourite hysteresis 0.02 | `favorite_side`, 17850 | B | no |
| pre-check `bb_pair_cap` for new favoured bids | 17752 | B (mirrors final_gate) | no |
| touch-only candidate (a refused touch rests nothing) | 17730ff | B | the simple profile implies the existing DEPTH logic |
| whole-contract sizing (`best_bid_qty` ceil/floor, `int()` clip, `_bb_unpaired` floor) | 17558, 2187, 17978 | B (and an operational crash on a fractional clip) | fractional only under the simple profile; never crashes |
| refill cooldown | not on the best-bid path (RN1 path only) | B | n/a |

**Why the intl guard's "not cheap" leg is A+B.**
- *Economic side.* It refuses any price above intl_mid − 1 tick, which is an edge test.
- *Safety side.* It is the only independent cross-check of OUR fair against the intl book at that moment. It catches a fair that is stale or wrongly matched relative to intl.
- *What stays in force regardless.* The no-fresh-intl leg is the staleness protection, and no fair still blocks.
- *Where it acts.* It refuses at quote time (17625), and on every intl tick it can pull a flat market's resting bids through `drain_intl_events` → `_intl_check` (5089). The live 0.55 order was cancelled after 6 s by the pull path.
- *Under `PMUS_BEST_BID_ACQ_SKIP_NOT_CHEAP=1`.* Both the refusal and the pull ignore exactly `intl_says_not_cheap` and `kalshi_says_not_cheap`. `no_fresh_intl` and every other verdict still refuse and pull.
- *Visibility.* A counter `guard.stats["simple_not_cheap_ignored"]` records each case.

## 2. Code changes (all default off)

| Flag | Default | Effect |
|---|---|---|
| `PMUS_BEST_BID_ACQ_SIMPLE` | 0 | the profile. Only with `PMUS_BEST_BID_ACQ=favorite`, `LEVELS=0`, not progressive (`_bb_simple()`, N:2314) |
| `PMUS_BEST_BID_ACQ_CLIP` | 1 | contract clip. Under the profile, 0.01 steps (e.g. 0.2). An invalid value fails closed. Outside the profile, whole contracts as before, but it **no longer crashes** on a fractional or invalid value |
| `PMUS_BEST_BID_ACQ_CLIP_USD` | unset | notional clip ($0.10 / $0.20): qty = floor(usd/px, 0.01) |
| `PMUS_BEST_BID_ACQ_MIN_EDGE` | = `PMUS_BEST_BID_MIN_EDGE_USD` (0.01) | the admission minimum under the profile |
| `PMUS_BEST_BID_ACQ_FRESH_FAIR` | 0 | OFFLINE measurement only: fresh band p, no AS allowance |
| `PMUS_BEST_BID_ACQ_SKIP_NOT_CHEAP` | 0 | OFFLINE measurement only: the guard's not-cheap leg neither refuses nor pulls |
| `PMUS_BEST_BID_ACQ_PAIR_CAP` | = `PMUS_RN1_PAIR_CAP` (0.97), clamped ≤ it | the profile's hedge pricing cap |

**What the profile does.** This is the owner's simplified objective. **With its defaults, the production fair-value gates are unchanged**; a test checks equality with `best_bid_admit` at every price.
1. **Identify the favourite.** `favorite_side` is unchanged.
2. **Rest a small maker bid at or below the best bid.**
   - The bid goes at the touch if it is admissible.
   - Otherwise it goes at the highest admissible tick below the touch: `_bb_acq_depth` is implied, with at most `PMUS_BEST_BID_ACQ_DEPTH_MAX_TICKS` (10) ticks.
   - **Adaptive price:** a resting favoured bid below the current admissible price is re-posted at it (`acq_simple:reprice_up`, `_bb_simple_raise` N:18055), but only if the higher bid passes the pair-cost pre-check and sizes to at least the venue minimum.
   - A resting bid above the admissible price is cancelled (`acq_depth:above_admissible`).
3. **Repeat after each fill.** Replenishment is unchanged.
4. **Economical hedge.** The HEDGE_DEPTH logic is implied (it needs `PAIR_ADMIT=1`).
   - The opposite-side bid is sized at most to the held **fractional** unpaired quantity.
   - It is priced so that price + max(held average, resting favoured bid) ≤ the pair cap.

**Reason codes in `BEST_BID_QUOTE`.** "Price admission refused" is now separate from "no cheaper candidate could be generated":

| Code | Meaning |
|---|---|
| `bb_price_admission_refused` | the touch and every generated cheaper price failed the admission (`admission.<side>.depth_tried` = number tried) |
| `bb_no_cheaper_candidate` | the touch failed and no cheaper price could be generated (price band / cross / tick limit; `depth_tried` = 0) |
| `bb_acq_config_invalid` | the clip or notional configuration is invalid |
| `bb_notional_below_min` | the notional is below the venue minimum at this price |
| `bb_clip_below_min` | the contract clip is below the venue minimum |

The `acq.simple` block logs min_edge, clip, clip_usd, fresh_fair, skip_not_cheap and pair_cap.

**Fail-closed configuration.**
- Invalid values are non-numeric, zero, negative, NaN or Inf, or a contract clip that rounds to 0.
- Such a value is parsed without raising, and an import-time `BEST_BID_ACQ_CONFIG_INVALID` line is logged.
- Every new-exposure quote of the profile is then refused (`bb_acq_config_invalid`).
- A notional below the venue `minimumTradeQty` at the bid's price refuses that quote.
- Nothing crashes mid-loop.

**Functions.**
- In `src/pmus_sports_two_sided.py`:
  - flags and parsers `_bb_acq_clip`, `_bb_acq_usd`, `_bb_pos_dec` (N:2129-2222);
  - `_bb_simple`, `_bb_unp_min` (N:2314);
  - `_intl_check` skip (N:5075);
  - `best_bid_admit_simple`, `_bb_admit` (N:13658);
  - hooks in `_rn1_best_bid` (guard 17625, depth 17661, reconcile 17683-17693, sizing 17751);
  - `_bb_acq_depth` reason codes;
  - `_bb_unpaired` (fractional under the profile), `_bb_pair_cap`, `best_bid_qty_frac` (bisection; both worst-case figures are monotone in size, and a test cross-checks against a linear scan), `_bb_clip_qty`, `_bb_simple_raise` (N:17978-18080).
- With the flags off, every touched expression reduces to the production one.

**Replay model** (`src/pmus_directional_backtest.py`):
- New policy keys: `bb_acq_depth`, `bb_acq_hedge_depth`, `bb_acq_depth_ticks`, `bb_simple`, `bb_acq_min_edge`, `bb_acq_fresh_fair`, `bb_acq_skip_not_cheap`, `bb_acq_clip` (fractional), `bb_acq_clip_usd`, `bb_acq_pair_cap`.
- Fractional queue fills apply under `bb_simple`.
- New sim key `loss_stop_usd`: the campaign stop counting resting bids.
- This closes the gap the previous audit noted: the replay did not mirror the depth flags.

## 3. Accounting: average cost and netting with fractional fills

Tests in `tests/test_pmus_best_bid_acq_simple.py`:
- **Average cost.** YES fills of 0.2 @0.55, 0.53 and 0.57 average 0.55. The engine book (`_record_fill`) keeps Decimal quantity and cost.
- **Partial hedge.** NO 0.25 @0.40 realizes pair cash of 0.25 × (1 − 0.55 − 0.40) = 0.0125 at pairing. The 0.35 residual carries the 0.55 average (0.1925).
- **Settlement.**
  - YES wins: gross = 0.0125 + 0.1575.
  - NO wins: gross = 0.0125 − 0.1925.
  - In both cases realized_net = gross.
- **Venue position check.** A venue net ≠ 0.35 gives `position_unconfirmed`, which fails closed.
- **Re-split caveat.** A later YES 0.2 @0.45 moves the average to 0.525 and restates the pair cash to 0.01875. The total moves only by the new lot's cost. The split between "realized" pair cash and residual can therefore move after the fact.

## 4. Fractional order SUBMISSION vs fractional FILLS

These are verified separately.

**Submission:**
- **Exact rounding.** Notional / px is floored to 0.01, and qty × px ≤ notional. For example $0.20 @0.55 → 0.36 and @0.57 → 0.35.
- **Order body.** `l5_order_body.build` and `pmus_micro_executor._body` send exactly 0.36 / 0.01 / 1.81 as a JSON number, with post-only set.
- **Reservations.** After a lost answer for a 0.36 order, the Decimal reservation is counted in the joint worst case and is not re-sent.
- **Restart.** A new Engine on the durable book keeps the 0.36 position and the 0.36 resting order, sends no duplicate, and stays inside $1. Replenishment continues after a restart fill.
- **Fail closed.** Config errors are covered by the parametrized tests above and by subprocess import tests.

**Fills:**
- **Partial fills.** A fractional partial-fill stress (3 seeds) holds the joint residual at ≤ $1 and spend at ≤ $12, with maker-only orders.
- **Hedge sizing.**
  - A 0.60 unpaired position gets a 0.60 hedge at 0.45.
  - After a 0.25 partial fill, 0.35 remains resting, equal to the unpaired quantity.
- **Sizing up to the cap.** A 0.2 clip at 0.55 replenishes up to 1.81 contracts ($0.9955 < $1).
- **Venue minimum.** A 0.2 clip with venue minimum 1 refuses (`bb_clip_below_min`).
- **$1 joint cap.** The Route B stress (simultaneous fills, lost answer, crash mid-send) passes with the profile and a 0.2 clip.

## 5. Economic comparison (SIMULATED)

**Inputs.**
- The same tapes as `favorite_accumulation_replay.py`: 21 Nov + 28 Nov, 9.5 h, US book refresh about 27 s.
- Queue-position fills.
- $1 joint residual, $12 per market, pair cap 0.97, 2-contract ceiling.
- **$3 campaign stop counting resting bids** (new in the replay).
- $60 campaign, pauses, 3 opens/min.
- Maker fee 0. Rewards 0 (none verified).

**Method.**
- Settled = the simulated inventory valued at the venue's settlement of each market.
- 90% bootstrap CIs by market.
- "vs fav" = paired difference by market against unchanged production favorite.

**Reproducibility.**
- Script: `throughput/favorite_simple_replay.py`.
- Result: `favorite_simple_replay_result.json`.
- Flag-off check: `favorite_accumulation_replay.py` re-run with the changed replay model is **byte-identical** to its published result JSON.
- The production row on the single-level model equals the ladder-model row exactly.

**Row definitions.**
- "simple" rows keep the production gates.
- "relaxed" rows = FRESH_FAIR + SKIP_NOT_CHEAP + MIN_EDGE x. These rows are **offline only**.

**1 slot (the live configuration):**

| Row | Mkts | Fills | Fill rate | Contracts | Pairs | Unpaired | Settled [90%] | vs fav [90%] | Max DD | Avg cost / settle value |
|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 3 | 11 | 0.054 | 17.00 | 7.00 | 3.00 | +2.02 [+0.88, +3.16] | +1.08 [-0.90, +3.59] | 0.00 | 0.470 / 0.588 |
| favorite (production) | 4 | 12 | 0.097 | 12.00 | 5.00 | 2.00 | +0.93 [+0.67, +1.21] | 0 | 0.00 | 0.506 / 0.583 |
| favorite + depth + hedge depth | 0 | 0 | 0.000 | 0 | 0 | 0 | 0.00 | -0.93 [-1.21, -0.67] | 0.00 | - |
| simple, clip 1 | 1 | 2 | 0.013 | 2.00 | 1.00 | 0.00 | +0.05 | -0.88 [-1.11, -0.65] | 0.00 | 0.475 / 0.500 |
| simple, clip 0.2 | 1 | 2 | 0.013 | 0.40 | 0.20 | 0.00 | +0.01 | -0.92 [-1.19, -0.67] | 0.00 | 0.475 / 0.500 |
| simple, $0.20 notional | 1 | 2 | 0.013 | 0.54 | 0.27 | 0.00 | +0.01 | -0.92 [-1.18, -0.67] | 0.00 | 0.475 / 0.500 |
| relaxed, min edge 0.01 | 1 | 1 | 0.004 | 1.00 | 0.00 | 1.00 | -0.49 | -1.42 [-1.91, -0.94] | -0.49 | 0.490 / 0.000 |
| relaxed, min edge 0.005 | 3 | 7 | 0.038 | 5.47 | 1.00 | 3.47 | -0.79 [-2.05, +0.47] | -1.72 [-3.45, -0.30] | -1.09 | 0.724 / 0.580 |
| relaxed, min edge 0 | 5 | 21 | 0.102 | 20.17 | 7.41 | 5.35 | -0.28 [-1.60, +1.01] | -1.21 [-2.50, +0.18] | -0.91 | 0.547 / 0.534 |
| relaxed, min edge 0.01, clip 0.2 | 1 | 1 | 0.004 | 0.20 | 0.00 | 0.20 | -0.10 | -1.03 [-1.39, -0.70] | -0.10 | 0.490 / 0.000 |
| relaxed, min edge 0, clip 0.2 | 5 | 24 | 0.086 | 5.00 | 1.60 | 1.80 | +0.05 [-0.31, +0.42] | -0.88 [-1.61, -0.13] | -0.18 | 0.590 / 0.600 |

**3 slots:**

| Row | Mkts | Fills | Fill rate | Contracts | Pairs | Unpaired | Settled [90%] | vs fav [90%] | Max DD | Avg cost / settle value |
|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 7 | 35 | 0.062 | 55.00 | 26.00 | 3.00 | +3.22 [+1.94, +4.91] | +2.49 [-0.27, +6.04] | 0.00 | 0.469 / 0.527 |
| favorite (production) | 7 | 18 | 0.044 | 18.00 | 7.00 | 4.00 | +0.73 [-1.07, +1.96] | 0 | -0.71 | 0.515 / 0.556 |
| favorite + depth + hedge depth | 1 | 1 | 0.002 | 1.00 | 0.00 | 1.00 | +0.16 | -0.57 [-1.93, +1.10] | 0.00 | 0.840 / 1.000 |
| simple, clip 1 | 2 | 3 | 0.006 | 3.00 | 1.00 | 1.00 | +0.19 [+0.06, +0.32] | -0.54 [-1.91, +1.07] | 0.00 | 0.603 / 0.667 |
| simple, clip 0.2 | 2 | 3 | 0.006 | 0.60 | 0.20 | 0.20 | +0.04 [+0.01, +0.06] | -0.69 [-1.97, +0.91] | 0.00 | 0.603 / 0.667 |
| simple, $0.20 notional | 2 | 3 | 0.006 | 0.99 | 0.38 | 0.23 | +0.05 [+0.02, +0.07] | -0.68 [-1.97, +0.92] | 0.00 | 0.568 / 0.616 |
| relaxed, min edge 0.01 | 5 | 12 | 0.019 | 11.35 | 4.00 | 3.35 | +0.03 [-1.79, +1.20] | -0.70 [-2.75, +1.37] | -0.77 | 0.557 / 0.560 |
| relaxed, min edge 0.005 | 8 | 15 | 0.037 | 12.47 | 2.00 | 8.47 | **-3.54 [-5.85, -1.17]** | -4.27 [-7.32, -1.19] | -3.54 | 0.641 / 0.358 |
| relaxed, min edge 0 | 11 | 35 | 0.101 | 30.59 | 8.77 | 13.05 | **-3.68 [-6.58, -0.69]** | -4.41 [-7.69, -1.19] | -3.68 | 0.601 / 0.480 |
| relaxed, min edge 0.01, clip 0.2 | 5 | 10 | 0.015 | 2.20 | 0.60 | 1.00 | +0.10 [-0.28, +0.39] | -0.64 [-2.02, +1.02] | -0.15 | 0.593 / 0.636 |
| relaxed, min edge 0, clip 0.2 | 11 | 61 | 0.109 | 12.61 | 2.40 | 7.81 | -1.53 [-4.00, +0.70] | -2.26 [-4.97, +0.39] | -1.64 | 0.644 / 0.523 |

**The $3 stop.** It bound in the 3-slot relaxed rows with min edge 0.005 and min edge 0 (693 and 58,487 stopped steps). It did not bind in any other row.

**Reading.**
- **Removing min_edge loses money in simulation.**
  - With 3 slots, relaxed min edge 0 settles -$3.68 [-6.58, -0.69] and min edge 0.005 settles -$3.54 [-5.85, -1.17]. Both are significantly below zero and significantly below production (-$4.4 / -$4.3 paired, with CIs excluding 0). Both hit the $3 stop.
  - The mechanism: they fill more (30.6 contracts against 18), but they buy at an average of 0.60-0.64 where the contracts settle at 0.36-0.48. This is adverse selection that the conservative fair and the AS allowance were filtering out.
  - With 1 slot the losses are smaller and not significant.
- **Fractional clips do not change the economics; they scale them.**
  - Clip 0.2 and $0.20 notional trade the same markets at the same prices as clip 1, with about 1/5 of the size. P&L and drawdown shrink proportionally. For example, relaxed min 0 at 3 slots: -$1.53 against -$3.68, the same -12c per contract.
  - Their value is risk control and finer averaging inside the $1 cap, not edge.
- **The below-touch depth (with or without the simple profile) fills almost nothing and does worse than production.**
  - The decision counters show the mechanism. Depth bids rest 1-10 ticks under the touch and rarely fill (consistent with the measured 0.65/h at 1 tick and 0 at 2-3 ticks). Meanwhile the market holding such a bid keeps its slot, so `no_slot` refusals rise (1 slot: 284k against 255k).
  - Settled P&L is about -$0.5 to -$0.9 against production, with CIs around zero or below it.
- **Settled P&L ranking.** Nothing beats unchanged production favorite. Route B remains the best row.
- **Sample.** 1-11 markets with fills per row; small samples.

**Illustrative only: tonight's NBA decisions.**
- Source: `throughput/favorite_simple_nba_illustrative.py`.
- Inputs: a synthetic 600-pass path built from the reported pattern (conservative NO fair 0.515-0.685, touch 0.53-0.73, assumed 1c fresh-vs-conservative haircut). The intl guard is not modelled.
- Output: decisions only, with no fills.

| Profile | Rests at touch | Rests below touch (median ticks) | None |
|---|---|---|---|
| production favorite | 0 | 0 | 600 |
| simple, gates unchanged | 0 | 600 (5) | 0 |
| relaxed min edge 0.01 | 0 | 600 (3) | 0 |
| relaxed min edge 0.005 | 45 | 555 (3) | 0 |
| relaxed min edge 0 | 114 | 486 (3) | 0 |

**Reading.** The simple profile would have kept a bid resting all night, 3-5 ticks under the touch. On the replay evidence above, such bids mostly do not fill.

## 6. Regression

**Flag-off harness** (`flag_off_equivalence.py`):
- Compared against a clean worktree at `9c9a1446a`, same day.
- **Byte-identical in 4 configurations**: "AB_SLOTS=3" 68,805; "AB_SLOTS=4 AB_PD=1 AB_ROT=1" 101,625; "AB_SLOTS=2 AB_PS=1 AB_ROT=2 AB_SAFETY=1" 63,238; "AB_SLOTS=3 AB_PILOT=6.5 AB_REPORT=1" 77,634 bytes.

**Route B harness** (`AB_STRESS_ROUTE_B=1 flags_on_runtime.py`, 400 steps):
- Exit 0 in both trees.
- The order/cancel/fill stream is identical (7,870 bytes), and stdout is identical.
- The raw AB_OUT log differs in wall-clock fields. It also differs base-vs-base, so it is not a parity signal.

**Full suite** (sequential, `python3 -m pytest -q tests`):
- Baseline (clean `9c9a1446a` worktree): **26 failed / 8,014 passed**.
- This branch: **26 failed / 8,101 passed**.
- **The failing set is identical.**
- The +87 passed are the new simple (47), depth (17) and cbb name-match tests.

**Targeted tests.**
- simple 47/47;
- depth / acquisition / pair-admit / best-bid / cbb / backtest 220/220.

## 7. A future single-market run (only if the owner decides; nothing here authorizes it)

**Settings:**
```
PMUS_BEST_BID_MODE=1  PMUS_BEST_BID_LEVELS=0  PMUS_BEST_BID_PAIR_ADMIT=1
PMUS_BEST_BID_ACQ=favorite  PMUS_BEST_BID_ACQ_HYST=0.02
PMUS_BEST_BID_ACQ_SIMPLE=1
PMUS_BEST_BID_ACQ_CLIP_USD=0.20          # or PMUS_BEST_BID_ACQ_CLIP=0.2
# fair-value gates unchanged (defaults): FRESH_FAIR=0, SKIP_NOT_CHEAP=0,
# MIN_EDGE=0.01, PAIR_CAP=0.97
# unchanged safety: $1 residual, $12/market, $3 stop counting resting,
# maker-only, strict sports scope + pin, submission lock/window
```

**Notes:**
- The relaxed switches (`FRESH_FAIR`, `SKIP_NOT_CHEAP`, `MIN_EDGE<0.01`) are for offline measurement only. The simulation says they lose money.

## 8. Remaining blockers / caveats

1. **No economic case.** No profile beats unchanged production favorite on settled P&L in simulation, and Route B remains better. Relaxing the fair-value gates loses money.
2. **Depth bids fill rarely and hold the slot.** A slot-release or activity rule for unfilled below-touch bids would be needed before depth adds value. That would be a separate change.
3. **Replay limits.**
   - The US book refreshes about every 27 s.
   - There is no queue competition from our own size.
   - Fractional fills (0.01) are modelled only for profile rows, so whole-contract rows floor partial fills.
   - The $3 stop is judged before the new bid, so it is looser by at most one bid.
4. **NBA reconstruction.** It is synthetic. The raw `BEST_BID_QUOTE` rows from the run are needed for a real replay of the 1 Dec decisions, including the intl mid.
5. **Venue quantity increment.** It is assumed to be 0.01 (minimumTradeQty 0.01, live 0.42 order accepted). No venue rejection test with a fractional *resting* GTC order exists beyond the earlier live 0.42 order.
6. **Re-split caveat.** Realized pair cash can be restated by later fills at a different price. The total is unaffected.
