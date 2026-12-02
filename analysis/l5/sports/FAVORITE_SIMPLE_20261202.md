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

## 5. Economic comparison (SIMULATED; rewards THEORETICAL)

**Updated 2 Dec, second pass.**
- The replay's campaign stop now counts the new bid (§5a). This changed four 3-slot rows; every other row is unchanged.
- Full economic columns were added.
- The single-level model of production favorite equals the ladder-model row exactly, so it is not repeated below.

**Inputs.**
- Recorded books of 21 Nov + 28 Nov, 9.5 h, with the US book refreshing about every 27 s.
- Queue-position fills.
- $1 joint residual, $12 per market, pair cap 0.97, 2-contract ceiling.
- $3 campaign stop counting resting bids, **one stop per tape (per day / campaign)**.
- $60 campaign, pauses, 3 opens per minute.

**Column definitions.**
- **Settled:** the simulated inventory valued at each market's venue settlement.
- **CIs:** 90% bootstrap by market.
- **vs fav:** paired difference by market against unchanged production favorite.
- **Pair edge:** matched × (1 − avgYES − avgNO).
- **Residual:** the unpaired contracts at settlement minus their average cost.
- **Resting c-s:** contract-seconds our simulated bids rested, split between at the touch and below it.
- **Programme / qualifying c-s:**
  - Source: the liquidity programmes in the repo snapshot `data/pmus/incentives_2026-11-27/active_programs.json.gz`, which covers 44 of the 84 markets of 28 Nov and **none of 21 Nov**.
  - Scored with `src/pmus_sports_rewards.paying_period` + `resting_qualification` on the recorded book, with our orders added.
  - THEORETICAL reward = the pool rate × our share. In brackets: × the default `PMUS_RN1_RANK_REWARD_HAIRCUT` 0.5 calibration.
  - Not applied: the venue's $1.00 minimum payout.
- **PAID:** the confirmed reward rows (`data/sports_evidence/account/reward_rows.csv` on `data/l5-sports-evidence`, 85 rows, 11.81 USD PAID in total). **None exist for any of these markets or days**; our account did not trade them.
- **Rebates:** none credited (no rebate rows).
- **Fees:** maker fee 0.
- **Markout:** the recorded intl fair at +30 s / +5 min after each simulated fill minus its price, in cents per contract, quantity-weighted; positive = bought below the later fair. Small samples.
- **Net:** trading + PAID only. THEORETICAL rewards are shown separately.

**1 slot — trading:**

| Row | Fills | Fill rate | Contracts | Pairs | Unpaired | Pair edge | Residual | Settled [90%] | 21 / 28 Nov | vs fav [90%] | Max DD | Avg cost / settle value |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 11 | 0.054 | 17.00 | 7.00 | 3.00 | +0.67 | +1.34 | +2.02 [+0.88, +3.16] | +1.78 / +0.23 | +1.08 [-0.90, +3.59] | +0.00 | 0.4697 / 0.5882 |
| favorite (production) | 12 | 0.097 | 12.00 | 5.00 | 2.00 | +0.33 | +0.60 | +0.93 [+0.67, +1.21] | +0.55 / +0.38 | +0.00 [+0.00, +0.00] | +0.00 | 0.5058 / 0.5833 |
| favorite + depth + hedge depth | 0 | 0.0 | 0.00 | 0.00 | 0.00 | +0.00 | +0.00 | +0.00 | +0.00 / +0.00 | -0.93 [-1.21, -0.67] | +0.00 | None / None |
| simple, clip 1 | 2 | 0.013 | 2.00 | 1.00 | 0.00 | +0.05 | +0.00 | +0.05 | +0.00 / +0.05 | -0.88 [-1.11, -0.65] | +0.00 | 0.475 / 0.5 |
| simple, clip 0.2 | 2 | 0.013 | 0.40 | 0.20 | 0.00 | +0.01 | +0.00 | +0.01 | +0.00 / +0.01 | -0.92 [-1.19, -0.67] | +0.00 | 0.475 / 0.5 |
| simple, $0.20 notional | 2 | 0.013 | 0.54 | 0.27 | 0.00 | +0.01 | +0.00 | +0.01 | +0.00 / +0.01 | -0.92 [-1.18, -0.67] | +0.00 | 0.475 / 0.5 |
| relaxed, min edge 0.01 | 1 | 0.004 | 1.00 | 0.00 | 1.00 | +0.00 | -0.49 | -0.49 | +0.00 / -0.49 | -1.42 [-1.91, -0.94] | -0.49 | 0.49 / 0.0 |
| relaxed, min edge 0.005 | 7 | 0.038 | 5.47 | 1.00 | 3.47 | -0.10 | -0.69 | -0.79 [-2.05, +0.47] | +0.00 / -0.79 | -1.72 [-3.45, -0.30] | -1.09 | 0.7237 / 0.5795 |
| relaxed, min edge 0 | 21 | 0.102 | 20.17 | 7.41 | 5.35 | +0.11 | -0.38 | -0.28 [-1.60, +1.01] | -0.49 / +0.21 | -1.21 [-2.50, +0.18] | -0.91 | 0.5471 / 0.5335 |
| relaxed, min edge 0.01, clip 0.2 | 1 | 0.004 | 0.20 | 0.00 | 0.20 | +0.00 | -0.10 | -0.10 | +0.00 / -0.10 | -1.03 [-1.39, -0.70] | -0.10 | 0.49 / 0.0 |
| relaxed, min edge 0, clip 0.2 | 24 | 0.086 | 5.00 | 1.60 | 1.80 | +0.01 | +0.04 | +0.05 [-0.31, +0.42] | -0.10 / +0.15 | -0.88 [-1.61, -0.13] | -0.18 | 0.5898 / 0.6 |

**1 slot — liquidity, rewards, costs:**

| Row | Resting c-s (touch / below) | In paying programme c-s | Qualifying c-s | THEORETICAL reward raw (x0.5) | PAID | Rebates | Fees | Orders / cancels | Markout +30 s / +5 min (c/contract) | Net = trading + PAID |
|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 13471 (7333 / 6138) | 1973 | 42 | $0.000 ($0.000) | $0 | $0 | $0 | 203 / 191 | 1.62 / 2.82 | +2.02 |
| favorite (production) | 4181 (2093 / 2088) | 775 | 0 | $0.000 ($0.000) | $0 | $0 | $0 | 124 / 112 | 1.79 / 0.62 | +0.93 |
| favorite + depth + hedge depth | 28483 (330 / 28153) | 11830 | 180 | $0.000 ($0.000) | $0 | $0 | $0 | 114 / 109 | None / None | +0.00 |
| simple, clip 1 | 26635 (2664 / 23971) | 10216 | 285 | $0.009 ($0.005) | $0 | $0 | $0 | 156 / 151 | 0.5 / -1.25 | +0.05 |
| simple, clip 0.2 | 5343 (548 / 4795) | 2059 | 57 | $0.002 ($0.001) | $0 | $0 | $0 | 156 / 151 | 0.5 / -1.25 | +0.01 |
| simple, $0.20 notional | 7109 (824 / 6286) | 3038 | 67 | $0.002 ($0.001) | $0 | $0 | $0 | 156 / 151 | 0.5 / -1.25 | +0.01 |
| relaxed, min edge 0.01 | 24497 (3478 / 21019) | 5437 | 738 | $0.000 ($0.000) | $0 | $0 | $0 | 233 / 226 | 4.0 / -3.5 | -0.49 |
| relaxed, min edge 0.005 | 20865 (14353 / 6512) | 3651 | 255 | $0.000 ($0.000) | $0 | $0 | $0 | 184 / 173 | -0.63 / -0.92 | -0.79 |
| relaxed, min edge 0 | 15700 (11385 / 4315) | 6536 | 3020 | $0.000 ($0.000) | $0 | $0 | $0 | 206 / 183 | -0.67 / 0.7 | -0.28 |
| relaxed, min edge 0.01, clip 0.2 | 4899 (696 / 4204) | 1087 | 148 | $0.000 ($0.000) | $0 | $0 | $0 | 233 / 226 | 4.0 / -3.5 | -0.10 |
| relaxed, min edge 0, clip 0.2 | 3751 (2608 / 1143) | 1517 | 613 | $0.000 ($0.000) | $0 | $0 | $0 | 280 / 255 | -0.66 / 0.85 | +0.05 |

**3 slots — trading:**

| Row | Fills | Fill rate | Contracts | Pairs | Unpaired | Pair edge | Residual | Settled [90%] | 21 / 28 Nov | vs fav [90%] | Max DD | Avg cost / settle value |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 35 | 0.062 | 55.00 | 26.00 | 3.00 | +1.81 | +1.41 | +3.22 [+1.94, +4.91] | +2.60 / +0.62 | +2.49 [-0.27, +6.04] | +0.00 | 0.4687 / 0.5273 |
| favorite (production) | 18 | 0.044 | 18.00 | 7.00 | 4.00 | +0.49 | +0.24 | +0.73 [-1.07, +1.96] | +0.01 / +0.72 | +0.00 [+0.00, +0.00] | -0.71 | 0.515 / 0.5556 |
| favorite + depth + hedge depth | 1 | 0.002 | 1.00 | 0.00 | 1.00 | +0.00 | +0.16 | +0.16 | +0.16 / +0.00 | -0.57 [-1.93, +1.10] | +0.00 | 0.84 / 1.0 |
| simple, clip 1 | 3 | 0.006 | 3.00 | 1.00 | 1.00 | +0.03 | +0.16 | +0.19 [+0.06, +0.32] | +0.16 / +0.03 | -0.54 [-1.91, +1.07] | +0.00 | 0.6033 / 0.6667 |
| simple, clip 0.2 | 3 | 0.006 | 0.60 | 0.20 | 0.20 | +0.01 | +0.03 | +0.04 [+0.01, +0.06] | +0.03 / +0.01 | -0.69 [-1.97, +0.91] | +0.00 | 0.6033 / 0.6667 |
| simple, $0.20 notional | 3 | 0.006 | 0.99 | 0.38 | 0.23 | +0.01 | +0.04 | +0.05 [+0.02, +0.07] | +0.04 / +0.01 | -0.68 [-1.97, +0.92] | +0.00 | 0.5675 / 0.6162 |
| relaxed, min edge 0.01 | 12 | 0.02 | 11.35 | 4.00 | 3.35 | +0.24 | -0.21 | +0.03 [-1.79, +1.20] | +0.00 / +0.03 | -0.70 [-2.75, +1.37] | -0.77 | 0.5572 / 0.5595 |
| relaxed, min edge 0.005 | 24 | 0.049 | 21.43 | 7.00 | 7.43 | +0.02 | -1.27 | -1.25 [-3.68, +1.17] | -1.00 / -0.25 | -1.98 [-4.90, +0.66] | -1.43 | 0.588 / 0.5296 |
| relaxed, min edge 0 | 40 | 0.102 | 35.55 | 10.80 | 13.95 | +0.12 | -2.20 | -2.09 [-4.91, +0.53] | -1.99 / -0.10 | -2.82 [-5.88, +0.21] | -2.41 | 0.5865 / 0.5277 |
| relaxed, min edge 0.01, clip 0.2 | 10 | 0.015 | 2.20 | 0.60 | 1.00 | +0.02 | +0.07 | +0.10 [-0.28, +0.39] | +0.00 / +0.10 | -0.64 [-2.02, +1.02] | -0.15 | 0.5932 / 0.6364 |
| relaxed, min edge 0, clip 0.2 | 61 | 0.109 | 12.61 | 2.40 | 7.81 | +0.06 | -1.60 | -1.53 [-4.00, +0.70] | -1.02 / -0.52 | -2.26 [-4.97, +0.39] | -1.64 | 0.6443 / 0.5226 |

**3 slots — liquidity, rewards, costs:**

| Row | Resting c-s (touch / below) | In paying programme c-s | Qualifying c-s | THEORETICAL reward raw (x0.5) | PAID | Rebates | Fees | Orders / cancels | Markout +30 s / +5 min (c/contract) | Net = trading + PAID |
|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 35004 (19357 / 15647) | 11799 | 450 | $0.009 ($0.005) | $0 | $0 | $0 | 561 / 526 | 1.28 / 2.55 | +3.22 |
| favorite (production) | 16071 (8671 / 7400) | 4909 | 9 | $0.000 ($0.000) | $0 | $0 | $0 | 409 / 391 | 2.97 / 0.89 | +0.73 |
| favorite + depth + hedge depth | 77078 (774 / 76303) | 32757 | 1095 | $0.000 ($0.000) | $0 | $0 | $0 | 405 / 392 | 5.5 / 6.0 | +0.16 |
| simple, clip 1 | 75379 (2320 / 73059) | 30476 | 867 | $0.000 ($0.000) | $0 | $0 | $0 | 469 / 455 | 1.17 / -6.0 | +0.19 |
| simple, clip 0.2 | 15111 (472 / 14640) | 6099 | 173 | $0.000 ($0.000) | $0 | $0 | $0 | 479 / 466 | 1.17 / -6.0 | +0.04 |
| simple, $0.20 notional | 20423 (719 / 19704) | 8921 | 260 | $0.000 ($0.000) | $0 | $0 | $0 | 479 / 466 | 0.51 / -7.82 | +0.05 |
| relaxed, min edge 0.01 | 71548 (14079 / 57469) | 26177 | 3635 | $0.000 ($0.000) | $0 | $0 | $0 | 609 / 588 | 0.74 / -0.69 | +0.03 |
| relaxed, min edge 0.005 | 73321 (42259 / 31062) | 23316 | 7407 | $0.000 ($0.000) | $0 | $0 | $0 | 493 / 462 | -0.37 / 0.04 | -1.25 |
| relaxed, min edge 0 | 61758 (45361 / 16397) | 20562 | 9218 | $0.000 ($0.000) | $0 | $0 | $0 | 392 / 343 | -0.52 / 0.01 | -2.09 |
| relaxed, min edge 0.01, clip 0.2 | 15577 (2917 / 12660) | 6286 | 898 | $0.000 ($0.000) | $0 | $0 | $0 | 672 / 652 | 0.45 / -0.0 | +0.10 |
| relaxed, min edge 0, clip 0.2 | 15022 (10668 / 4355) | 4883 | 2251 | $0.000 ($0.000) | $0 | $0 | $0 | 562 / 499 | 0.14 / -0.88 | -1.53 |

**What the columns support.**
- **Rewards change nothing.**
  - THEORETICAL rewards are at most about $0.01 for any row, because our 0.2-2 contracts are tiny against the programmes' target sizes (4,500-86,000 contracts).
  - No PAID rewards or rebates exist for these markets.
  - So net = trading P&L.
- **No profile beats unchanged production favorite on settled P&L.** Route B is the highest row in both slot counts.
- **Below-touch bids rest a lot and rarely fill.**
  - The depth / simple rows rest 5-7× more contract-seconds than production, almost all below the touch.
  - They fill 0-3 times.
- **Relaxing the fair-value gates** (relaxed min edge 0.005 / 0):
  - they fill more and pair more;
  - their point estimates are negative (3 slots: -1.25 and -2.09; paired vs production -1.98 and -2.82);
  - the 90% CIs now include zero (after the stop fix);
  - the residual leg carries the loss (-1.27 / -2.20);
  - markouts at +30 s are slightly negative (-0.4 to -0.5c), against +3c for production.
  - **The evidence does not support removing min_edge.** A loss is likely but not statistically established on these 9.5 h.
- **Fractional clip 0.2 / $0.20 notional** scale size and P&L by about 1/5 with the same per-contract result. The value is risk granularity, not edge.

### 5a. Why "relaxed min edge 0" showed -3.68 with a $3 stop (first pass), and the fix

**How the replay enforces the stop** (`run()` in `src/pmus_directional_backtest.py`):
- The worst case = settled results of games whose recording ended + for every open market: min(YES, NO) − cost (**unsettled filled inventory at its worst: unpaired contracts worthless**) − `RN1.resting_loss_add` of its resting bids.
- At or below −$3, no new bid (opening, extension or pairing) is placed.
- Resting bids are not cancelled, the same as the engine.

**Why the total passed $3:** it was **the sum of two independent campaigns**.
- Each tape is a separate run with its own $3 stop.
- Per tape, first pass:
  - min edge 0: 21 Nov -1.40, 28 Nov -2.28;
  - min edge 0.005: -1.00 / -2.54.
- **Neither tape went below -$3.**
- Markets settling after the stop latched cannot push below the stop either: settlement ≥ the worst case already counted.

**A real (smaller) replay error.**
- The first pass judged the stop **before** the new bid. A bid could therefore take the worst case past -$3 by up to its own worst add (≤ about $1).
- Production judges it **with** the bid: `final_gate`, `PMUS_RN1_LOSS_STOP_COUNTS_RESTING=1`, `PP.book_worst_case − own_resting_worst(extra=this order) ≤ −stop` → refuse.
- Fixed: `Market._stop_refuses` judges room − the new bid's add ≤ 0. Also applied on the ladder model.
- Test: `test_replay_stop_counts_the_new_bid_like_final_gate`.

**Before → after (3 slots; only these rows changed):**

| Row | Before | After |
|---|---|---|
| relaxed, min edge 0 | -3.68 [-6.58, -0.69] (21/28 Nov -1.40 / -2.28) | -2.09 [-4.91, +0.53] (-1.99 / -0.10) |
| relaxed, min edge 0.005 | -3.54 [-5.85, -1.17] (-1.00 / -2.54) | -1.25 [-3.68, +1.17] (-1.00 / -0.25) |
| relaxed, min edge 0.01 | +0.03, 625 orders | +0.03, 609 orders |
| simple, clip 1 | +0.19, 479 orders | +0.19, 469 orders |

**Path dependence.** Once the stop refuses a bid earlier, everything after differs. Hence the large change on 28 Nov.

**Production.** The same bound holds per campaign: settled loss ≤ $3, because every non-completion order is refused when the worst case including it would reach -$3. Remaining small gaps:
- maker fees (0);
- completions, which are exempt by design because they reduce risk;
- anything outside the book, such as an unreconciled fill. That case is caught by reconciliation and fails closed.

Production can exceed $3 only summed across separate campaigns (each re-armed), exactly as the two tapes here did.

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
- This branch: **26 failed / 8,101 passed** (first commit); **26 failed / 8,126 passed** with the ladder (+1 stop test, +24 ladder).
- **The failing set is identical.**
- The +87 passed are the new simple (47), depth (17) and cbb name-match tests.

**Targeted tests.**
- simple 48/48 (incl. the replay stop test), ladder 24/24;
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
- The relaxed switches (`FRESH_FAIR`, `SKIP_NOT_CHEAP`, `MIN_EDGE<0.01`) are for offline measurement only. The simulation gives negative point estimates (§5).

## 8. Remaining blockers / caveats

1. **No economic case.** No profile beats unchanged production favorite on settled P&L in simulation, and Route B remains better. Relaxing the fair-value gates has negative point estimates with CIs including zero (§5).
2. **Depth bids fill rarely and hold the slot.** A slot-release or activity rule for unfilled below-touch bids would be needed before depth adds value. That would be a separate change.
3. **Replay limits.**
   - The US book refreshes about every 27 s.
   - There is no queue competition from our own size.
   - Fractional fills (0.01) are modelled only for profile rows, so whole-contract rows floor partial fills.
   - The $3 stop is judged before the new bid, so it is looser by at most one bid.
4. **NBA reconstruction.** It is synthetic. The raw `BEST_BID_QUOTE` rows from the run are needed for a real replay of the 1 Dec decisions, including the intl mid.
5. **Venue quantity increment.** It is assumed to be 0.01 (minimumTradeQty 0.01, live 0.42 order accepted). No venue rejection test with a fractional *resting* GTC order exists beyond the earlier live 0.42 order.
6. **Re-split caveat.** Realized pair cash can be restated by later fills at a different price. The total is unaffected.

## 9. Venue fractional ORDER submission: **CONFIRMED**

Source, no live probes:
1. **Official API docs.**
   - docs.polymarket.us create-order schema: `quantity` is `number` / `double`, "Order quantity in contracts. Supports decimal quantities on markets whose minimumTradeQty is less than 1."
   - `cashOrderQty` (an Amount) is "used for market orders instead of share quantity". There is no notional field for limit orders, so the notional clip is converted to a quantity client-side (correct).
   - No precision limit is stated. The venue fee doc in the repo mentions a `fractional_quantity_scale` (`data/pmus_crypto_rewards_20261128/venue_docs/fees.md:147`).
2. **Venue-acknowledged fractional orders.**
   - Evidence branch `data/l5-sports-evidence` @213cc50c3, `campaigns/*/orders.csv` (from Railway `ORDER` logs).
   - **228 orders with a non-integer quantity**, for example NO 0.47 @0.37 (aec-cfb-illst-ausp, 28 Nov 22:29Z) and YES 0.40 @0.47 (aec-nhl-tb-fla).
   - Every one carries an order hash. `ORDER` is logged only after the venue returned an order id (`place()`, N:8901). 124 are marked post-only.
   - 34 were later closed by RN1_CANCEL.
   - `E1DTT0FG15P7` (NO 0.40 × 0.42, 30 Nov 04:03Z) is cited in src (N:1977) but its raw row is not in the evidence export.
3. **Venue-reported fills OF fractional orders** (`fills.csv`): 6 fills, 1.66 contracts.
   - Full fills: 0.34/0.34 (atpdb-delanedelane, 26 Nov), 0.35/0.35 (setkameua-sydvik-dunvol), 0.25/0.25, 0.42/0.42 (atpdb-fominkrutyk), 0.11/0.11.
   - A partial fill: 0.19 of 0.30 (setkameua-bokrom-priser, 28 Nov).
4. **Fractional fills of WHOLE orders** (partial fills by the venue):
   - aec-setkamecz-mylmat-durrom 0.92 of a 2-lot (30 Nov 19:50Z);
   - aec-setkamecz-mylmat-mardom 1.8 + 0.2 + 2 + 0.9 + 1.9 of 2-lots / a 1-lot (6.8 contracts).
5. **MANUAL_FILL_STUDY** (owner's manual 4.2 / 11.68 fills): excluded from the evidence export (README line 94), so it was not found in the repo and not used.

**Conclusion: CONFIRMED.** The venue accepts, rests and fully fills fractional-quantity limit orders. The quantity increment is not documented; 0.01 steps are consistent with every observed order.

## 10. Favoured-side ladder and "one tick below the best bid" (owner, 2 Dec)

Owner's request:
- "Just need way more orders resting at or below the bid. Reopen as they fill at the same ticks. Use smaller amounts."
- The owner's manual rule: rest 1 tick below the best bid, and after a fill re-open 1 tick below the then-best bid.

### What was added

All of this is inside `PMUS_BEST_BID_ACQ_SIMPLE=1`, default off, with no new controller. With every flag at its default the behaviour is identical to the previous commit.

| Flag | Default | Effect |
|---|---|---|
| `PMUS_BEST_BID_ACQ_LADDER` | 1 (single bid) | Up to N maker bids on the FAVOURED side, at the anchor tick and the N−1 ticks below it. Capped at 20; an invalid value becomes 1. |
| `PMUS_BEST_BID_ACQ_OFFSET_TICKS` | 0 | Anchor = the highest admissible tick at or below touch − offset. With offset > 0, the ladder logic also runs at N = 1 (the owner's rule). |
| `PMUS_BEST_BID_ACQ_RECENTRE` | `move` | `move`: re-centre when the anchor price moves more than N−1 ticks (at N = 1, every move). `fill`: re-centre after each favoured fill (the owner's practice). Both also re-centre on a favourite change. |
| `PMUS_BEST_BID_ACQ_COOLDOWN_S` | 0 | Seconds after a favoured fill before new levels are added. 0 is unchanged, because the best-bid path never had a refill cooldown (`PMUS_RN1_REFILL_COOLDOWN_S` applies only to the RN1 quoting path). `PMUS_RN1_OPEN_PACE_PER_MIN` (default 0) still paces every opening send; it must be 0 or ≥ N per pass for a ladder. |

How the ladder behaves:
- **Sizes.** Each level uses the clip / notional clip (0.01 steps).
- **Top-up after a fill.** A level that fills fully or partly is topped up at the SAME tick on the very next pass. A partly filled order keeps its queue place, and the top-up is a second order for the filled part.
- **Admission.** Every level passes the same admission (whatever MIN_EDGE / AS is configured) and the intl guard.
- **Pair cost.** Every level is checked against the dearest opposite partner (a resting hedge or the held average), the same check as `final_gate`.
- **No self-chasing.** Our own bid at the touch never drags the anchor down.
- **Caps.** Levels are sized top-down with every resting, reserved and planned order counted, against $12 per market, the $1 joint residual and the campaign spend / unmatched caps. When a cap binds, the DEEPEST levels are dropped first; resting ones are cancelled with `acq_ladder:cap_drop_deepest`.
- **Final gate.** Every order still passes `place()` / `final_gate`: loss stop counting resting, lock, halts, latch, scope, account risk, maker-only.
- **Favourite flip.** Superseded by §11: on a flip, each resting order is re-evaluated, never blanket-cancelled. Held inventory is hedged by the unchanged hedge logic.
- **Logging.** `BEST_BID_QUOTE` carries `acq.ladder` (side, anchor, adds, cancel reasons). A re-centre is logged as `BEST_BID_ACQ_LADDER`.

**How many 0.2 levels fit under the $1 joint residual** (test `test_how_many_point_two_levels_fit_under_one_dollar`, owner's live settings min edge −1, AS 0, N = 20):

| Top price | Full 0.2-contract levels | What binds |
|---|---|---|
| 0.30 | 11 | the 0.20 price floor (cost $0.55) |
| 0.50 | 11 | the $1 cap; one smaller deepest level then fills the remaining room |
| 0.70 | 7 | the $1 cap; one smaller deepest level then fills the remaining room |

**Multi-market.**
- `PMUS_RN1_PIN="a,b"` with `PMUS_TWO_SIDED_MAX_MARKETS=2`: both markets run the ladder, each inside its own $1 / $12.
- Together they stay inside the campaign unmatched cap; the second market gets only the levels that still fit (test).

**Tests:** `tests/test_pmus_best_bid_acq_ladder.py`, 24 tests:
- placement, and re-post at the same tick after a full and a partial fill;
- no re-centre within the ladder span, and re-centre beyond it;
- cap binding drops the deepest levels;
- level counts at 0.3 / 0.5 / 0.7;
- exact notional sizes (0.36 / 0.37 / 0.37);
- a favourite flip cancels the ladder;
- lock / loss stop / halt / no_fair block every level;
- the $1 joint stress with N = 5, clip 0.2 (3 seeds);
- flag-off never reaches the ladder;
- offset 1: re-opens on the next pass and follows the best bid;
- our own bid at the touch is not chased;
- re-centre-on-fill mode;
- cooldown;
- two pinned markets;
- re-centre respects the pair cap with a resting hedge.

**Replay mirror.** `Market._bb_ladder` in `src/pmus_directional_backtest.py`, with policy keys `bb_acq_ladder`, `bb_acq_offset_ticks`, `bb_acq_recentre`, `bb_acq_cooldown_s`.
- The replay's touch is the recorded book, which excludes our simulated orders, so self-chasing cannot occur there.

### Comparison (SIMULATED; rewards THEORETICAL)

Setup:
- Same tapes, fill model, caps and $3 stop (per tape, judged with the new bid) as §5.
- "gates" = production defaults.
- "live" = the owner's live settings: `PMUS_BEST_BID_MIN_EDGE_USD=-1`, `PMUS_BEST_BID_AS_USD=0`, intl guard margin −100 (modelled as the not-cheap leg off).
- N=1 offset 0 equals the single simple bid of §5.

Columns:
- Time-to-fill = fill time − order placement (mean; share filled ≤ 60 s).
- Fav flips = favourite changes counted over every market of both tapes.
- Script: `throughput/favorite_ladder_replay.py`; results: `favorite_ladder_replay_result.json`.

**1 slot — trading (SIMULATED):**

| Row | Fills | Orders | Fill rate | Mean time-to-fill s (share <= 60 s) | Contracts | Pairs | Unpaired | Pair edge | Residual | Settled [90%] | vs fav [90%] | Max DD | Fav flips |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 11 | 203 | 0.054 | 75.9 (0.455) | 17.00 | 7.00 | 3.00 | +0.67 | +1.34 | +2.02 [+0.88, +3.16] | +1.08 [-0.90, +3.59] | +0.00 | 0 |
| favorite (production) | 12 | 124 | 0.097 | 39.8 (0.75) | 12.00 | 5.00 | 2.00 | +0.33 | +0.60 | +0.93 [+0.67, +1.21] | +0.00 [+0.00, +0.00] | +0.00 | 204 |
| N=1 clip 0.2, gates | 2 | 156 | 0.013 | 142.6 (0.0) | 0.40 | 0.20 | 0.00 | +0.01 | +0.00 | +0.01 | -0.92 [-1.19, -0.67] | +0.00 | 204 |
| N=1 $0.20, gates | 2 | 156 | 0.013 | 142.6 (0.0) | 0.54 | 0.27 | 0.00 | +0.01 | +0.00 | +0.01 | -0.92 [-1.18, -0.67] | +0.00 | 204 |
| N=3 clip 0.2, gates | 0 | 370 | 0.0 | None (None) | 0.00 | 0.00 | 0.00 | +0.00 | +0.00 | +0.00 | -0.93 [-1.21, -0.67] | +0.00 | 204 |
| N=3 $0.20, gates | 0 | 370 | 0.0 | None (None) | 0.00 | 0.00 | 0.00 | +0.00 | +0.00 | +0.00 | -0.93 [-1.21, -0.67] | +0.00 | 204 |
| N=5 clip 0.2, gates | 0 | 374 | 0.0 | None (None) | 0.00 | 0.00 | 0.00 | +0.00 | +0.00 | +0.00 | -0.93 [-1.21, -0.67] | +0.00 | 204 |
| N=5 $0.20, gates | 0 | 374 | 0.0 | None (None) | 0.00 | 0.00 | 0.00 | +0.00 | +0.00 | +0.00 | -0.93 [-1.21, -0.67] | +0.00 | 204 |
| N=1 clip 0.2, live | 33 | 159 | 0.208 | 99.5 (0.667) | 8.56 | 2.78 | 3.00 | +0.18 | -0.55 | -0.37 [-1.35, +0.41] | -1.30 [-2.30, -0.33] | -0.63 | 204 |
| N=1 $0.20, live | 29 | 144 | 0.201 | 105.5 (0.655) | 9.92 | 3.07 | 3.78 | +0.18 | -0.88 | -0.71 [-2.22, +0.47] | -1.64 [-3.05, -0.36] | -1.00 | 204 |
| N=3 clip 0.2, live | 50 | 341 | 0.147 | 85.8 (0.7) | 12.30 | 4.20 | 3.90 | +0.05 | -0.40 | -0.35 [-1.62, +0.91] | -1.28 [-2.91, +0.25] | -0.86 | 204 |
| N=3 $0.20, live | 42 | 296 | 0.142 | 71.0 (0.738) | 16.97 | 6.47 | 4.03 | +0.07 | -0.30 | -0.22 [-1.55, +1.10] | -1.15 [-2.80, +0.43] | -0.83 | 204 |
| N=5 clip 0.2, live | 55 | 477 | 0.115 | 72.4 (0.727) | 14.78 | 5.60 | 3.58 | +0.19 | -1.28 | -1.09 [-2.43, +0.18] | -2.02 [-3.30, -0.83] | -1.09 | 204 |
| N=5 $0.20, live | 52 | 387 | 0.134 | 52.1 (0.769) | 20.20 | 8.29 | 3.62 | +0.23 | -1.32 | -1.09 [-2.44, +0.18] | -2.02 [-3.34, -0.81] | -1.09 | 204 |
| N=1 clip 0.2, live, offset 1 | 41 | 253 | 0.162 | 94.4 (0.78) | 10.63 | 3.89 | 2.85 | +0.02 | -1.91 | -1.90 [-2.77, -1.03] | -2.83 [-4.33, -1.58] | -1.90 | 204 |
| N=3 clip 0.2, live, offset 1 | 27 | 368 | 0.073 | 53.0 (0.741) | 6.91 | 2.60 | 1.71 | +0.17 | -1.00 | -0.83 [-1.71, +0.04] | -1.76 [-2.98, -0.77] | -0.85 | 204 |
| N=5 clip 0.2, live, offset 1 | 45 | 506 | 0.089 | 62.0 (0.756) | 11.08 | 3.80 | 3.48 | +0.14 | -1.13 | -0.99 [-2.28, +0.19] | -1.92 [-3.20, -0.74] | -0.99 | 204 |
| N=1 clip 0.2, live, offset 1, re-centre on fill | 38 | 190 | 0.2 | 77.2 (0.842) | 9.96 | 3.58 | 2.80 | +0.01 | -1.85 | -1.84 [-2.54, -1.14] | -2.77 [-4.08, -1.71] | -1.84 | 204 |
| N=5 clip 0.2, live, hyst 0.06 | 55 | 471 | 0.117 | 72.4 (0.727) | 14.78 | 5.60 | 3.58 | +0.19 | -1.28 | -1.09 [-2.43, +0.18] | -2.02 [-3.30, -0.83] | -1.09 | 104 |
| N=1 clip 0.2, live, offset 1, hyst 0.06 | 42 | 257 | 0.163 | 92.4 (0.786) | 10.83 | 3.89 | 3.05 | +0.02 | -2.02 | -2.00 [-2.77, -1.23] | -2.93 [-4.37, -1.73] | -2.00 | 104 |

**1 slot — liquidity, rewards, costs:**

| Row | Resting c-s (touch / below) | Programme c-s | Qualifying c-s | THEORETICAL reward (x0.5) | PAID | Orders / cancels | Markout +30 s / +5 min (c) | Loss-stop steps | Net = trading + PAID |
|---|---|---|---|---|---|---|---|---|---|
| Route B | 13471 (7333 / 6138) | 1973 | 42 | $0.0000 ($0.0000) | $0 | 203 / 191 | 1.62 / 2.82 | 0 | +2.02 |
| favorite (production) | 4181 (2093 / 2088) | 775 | 0 | $0.0000 ($0.0000) | $0 | 124 / 112 | 1.79 / 0.62 | 0 | +0.93 |
| N=1 clip 0.2, gates | 5343 (548 / 4795) | 2059 | 57 | $0.0020 ($0.0010) | $0 | 156 / 151 | 0.5 / -1.25 | 0 | +0.01 |
| N=1 $0.20, gates | 7109 (824 / 6286) | 3038 | 67 | $0.0024 ($0.0012) | $0 | 156 / 151 | 0.5 / -1.25 | 0 | +0.01 |
| N=3 clip 0.2, gates | 15161 (41 / 15121) | 4631 | 0 | $0.0000 ($0.0000) | $0 | 370 / 355 | None / None | 0 | +0.00 |
| N=3 $0.20, gates | 19000 (50 / 18950) | 5936 | 0 | $0.0000 ($0.0000) | $0 | 370 / 355 | None / None | 0 | +0.00 |
| N=5 clip 0.2, gates | 25001 (50 / 24951) | 8195 | 0 | $0.0000 ($0.0000) | $0 | 374 / 353 | None / None | 0 | +0.00 |
| N=5 $0.20, gates | 31672 (61 / 31611) | 10559 | 0 | $0.0000 ($0.0000) | $0 | 374 / 353 | None / None | 0 | +0.00 |
| N=1 clip 0.2, live | 6131 (3996 / 2135) | 1916 | 594 | $0.0000 ($0.0000) | $0 | 159 / 119 | -1.21 / -0.2 | 0 | -0.37 |
| N=1 $0.20, live | 7746 (4863 / 2883) | 2824 | 1004 | $0.0000 ($0.0000) | $0 | 144 / 108 | -1.28 / 0.26 | 0 | -0.71 |
| N=3 clip 0.2, live | 10459 (2115 / 8344) | 2733 | 766 | $0.0000 ($0.0000) | $0 | 341 / 277 | -0.14 / -0.94 | 0 | -0.35 |
| N=3 $0.20, live | 14073 (3187 / 10887) | 4016 | 1258 | $0.0000 ($0.0000) | $0 | 296 / 244 | -0.68 / -1.48 | 0 | -0.22 |
| N=5 clip 0.2, live | 16295 (3103 / 13192) | 8143 | 2040 | $0.0000 ($0.0000) | $0 | 477 / 408 | -1.08 / -1.16 | 0 | -1.09 |
| N=5 $0.20, live | 18927 (4389 / 14538) | 10293 | 3279 | $0.0000 ($0.0000) | $0 | 387 / 326 | -1.96 / -2.04 | 0 | -1.09 |
| N=1 clip 0.2, live, offset 1 | 7081 (1788 / 5293) | 3210 | 244 | $0.0000 ($0.0000) | $0 | 253 / 205 | -1.29 / -3.68 | 0 | -1.90 |
| N=3 clip 0.2, live, offset 1 | 14684 (837 / 13847) | 4985 | 571 | $0.0000 ($0.0000) | $0 | 368 / 328 | -0.38 / 0.87 | 0 | -0.83 |
| N=5 clip 0.2, live, offset 1 | 17696 (2100 / 15596) | 8077 | 701 | $0.0000 ($0.0000) | $0 | 506 / 451 | -0.89 / -0.5 | 0 | -0.99 |
| N=1 clip 0.2, live, offset 1, re-centre on fill | 6747 (2351 / 4396) | 2865 | 634 | $0.0000 ($0.0000) | $0 | 190 / 144 | -1.53 / -3.53 | 0 | -1.84 |
| N=5 clip 0.2, live, hyst 0.06 | 16269 (3099 / 13170) | 8143 | 2040 | $0.0000 ($0.0000) | $0 | 471 / 402 | -1.08 / -1.16 | 0 | -1.09 |
| N=1 clip 0.2, live, offset 1, hyst 0.06 | 7134 (1788 / 5346) | 3263 | 244 | $0.0000 ($0.0000) | $0 | 257 / 209 | -1.34 / -3.57 | 0 | -2.00 |

**3 slots — trading (SIMULATED):**

| Row | Fills | Orders | Fill rate | Mean time-to-fill s (share <= 60 s) | Contracts | Pairs | Unpaired | Pair edge | Residual | Settled [90%] | vs fav [90%] | Max DD | Fav flips |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 35 | 561 | 0.062 | 89.7 (0.571) | 55.00 | 26.00 | 3.00 | +1.81 | +1.41 | +3.22 [+1.94, +4.91] | +2.49 [-0.27, +6.04] | +0.00 | 0 |
| favorite (production) | 18 | 409 | 0.044 | 49.7 (0.778) | 18.00 | 7.00 | 4.00 | +0.49 | +0.24 | +0.73 [-1.07, +1.96] | +0.00 [+0.00, +0.00] | -0.71 | 204 |
| N=1 clip 0.2, gates | 3 | 479 | 0.006 | 68.0 (0.333) | 0.60 | 0.20 | 0.20 | +0.01 | +0.03 | +0.04 [+0.01, +0.06] | -0.69 [-1.97, +0.91] | +0.00 | 204 |
| N=1 $0.20, gates | 3 | 479 | 0.006 | 68.0 (0.333) | 0.99 | 0.38 | 0.23 | +0.01 | +0.04 | +0.05 [+0.02, +0.07] | -0.68 [-1.97, +0.92] | +0.00 | 204 |
| N=3 clip 0.2, gates | 9 | 847 | 0.011 | 92.3 (0.444) | 2.00 | 0.60 | 0.80 | +0.01 | -0.43 | -0.42 [-0.94, +0.10] | -1.15 [-2.52, +0.57] | -0.47 | 204 |
| N=3 $0.20, gates | 9 | 847 | 0.011 | 92.3 (0.444) | 2.79 | 0.91 | 0.97 | +0.02 | -0.54 | -0.52 [-1.17, +0.13] | -1.25 [-2.72, +0.51] | -0.59 | 204 |
| N=5 clip 0.2, gates | 36 | 899 | 0.04 | 114.3 (0.361) | 9.12 | 3.46 | 2.20 | +0.34 | +0.02 | +0.36 [-0.84, +1.47] | -0.37 [-1.84, +1.31] | -0.47 | 204 |
| N=5 $0.20, gates | 31 | 882 | 0.035 | 118.1 (0.419) | 11.77 | 4.36 | 3.05 | +0.41 | +0.17 | +0.57 [-1.03, +2.08] | -0.16 [-1.87, +1.62] | -0.59 | 204 |
| N=1 clip 0.2, live | 98 | 381 | 0.257 | 129.9 (0.633) | 22.28 | 5.98 | 10.32 | +0.07 | -2.07 | -2.00 [-4.43, +0.20] | -2.73 [-5.59, +0.06] | -2.18 | 204 |
| N=1 $0.20, live | 91 | 357 | 0.255 | 135.5 (0.604) | 28.42 | 8.35 | 11.72 | +0.09 | -2.46 | -2.37 [-4.98, +0.05] | -3.10 [-6.08, -0.17] | -2.60 | 204 |
| N=3 clip 0.2, live | 81 | 768 | 0.105 | 171.0 (0.605) | 19.37 | 5.77 | 7.83 | +0.21 | +1.32 | +1.53 [+1.01, +2.15] | +0.80 [-0.83, +2.54] | +0.00 | 204 |
| N=3 $0.20, live | 79 | 724 | 0.109 | 168.6 (0.62) | 22.44 | 6.27 | 9.90 | +0.25 | +1.83 | +2.08 [+1.22, +3.27] | +1.35 [-0.52, +3.39] | +0.00 | 204 |
| N=5 clip 0.2, live | 108 | 959 | 0.113 | 172.8 (0.574) | 25.87 | 8.25 | 9.37 | +0.12 | +0.63 | +0.74 [-1.02, +2.24] | +0.01 [-2.31, +2.29] | -0.82 | 204 |
| N=5 $0.20, live | 105 | 872 | 0.12 | 169.5 (0.638) | 35.70 | 13.18 | 9.34 | +0.40 | +0.81 | +1.21 [-1.04, +3.15] | +0.48 [-2.24, +3.13] | -0.99 | 204 |
| N=1 clip 0.2, live, offset 1 | 77 | 540 | 0.143 | 72.4 (0.727) | 18.39 | 5.89 | 6.61 | +0.12 | -1.77 | -1.66 [-4.14, +0.80] | -2.39 [-5.19, +0.44] | -1.96 | 204 |
| N=3 clip 0.2, live, offset 1 | 66 | 831 | 0.079 | 81.8 (0.409) | 16.54 | 5.80 | 4.94 | +0.12 | +0.99 | +1.11 [-0.35, +2.97] | +0.38 [-1.76, +2.70] | -0.33 | 204 |
| N=5 clip 0.2, live, offset 1 | 91 | 999 | 0.091 | 129.1 (0.473) | 21.34 | 7.40 | 6.54 | +0.15 | -0.20 | -0.05 [-2.08, +1.28] | -0.78 [-3.02, +1.29] | -0.99 | 204 |
| N=1 clip 0.2, live, offset 1, re-centre on fill | 71 | 370 | 0.192 | 164.3 (0.789) | 16.55 | 4.78 | 6.99 | +0.07 | -1.87 | -1.80 [-4.19, +0.40] | -2.53 [-5.33, +0.27] | -1.82 | 204 |
| N=5 clip 0.2, live, hyst 0.06 | 110 | 965 | 0.114 | 169.2 (0.591) | 25.49 | 7.20 | 11.09 | -0.18 | -0.35 | -0.52 [-2.93, +1.55] | -1.25 [-4.07, +1.42] | -1.04 | 104 |
| N=1 clip 0.2, live, offset 1, hyst 0.06 | 66 | 486 | 0.136 | 178.2 (0.773) | 15.88 | 5.09 | 5.70 | +0.09 | -1.33 | -1.24 [-3.47, +0.81] | -1.97 [-4.56, +0.67] | -1.29 | 104 |

**3 slots — liquidity, rewards, costs:**

| Row | Resting c-s (touch / below) | Programme c-s | Qualifying c-s | THEORETICAL reward (x0.5) | PAID | Orders / cancels | Markout +30 s / +5 min (c) | Loss-stop steps | Net = trading + PAID |
|---|---|---|---|---|---|---|---|---|---|
| Route B | 35004 (19357 / 15647) | 11799 | 450 | $0.0093 ($0.0047) | $0 | 561 / 526 | 1.28 / 2.55 | 0 | +3.22 |
| favorite (production) | 16071 (8671 / 7400) | 4909 | 9 | $0.0000 ($0.0000) | $0 | 409 / 391 | 2.97 / 0.89 | 0 | +0.73 |
| N=1 clip 0.2, gates | 15111 (472 / 14640) | 6099 | 173 | $0.0000 ($0.0000) | $0 | 479 / 466 | 1.17 / -6.0 | 0 | +0.04 |
| N=1 $0.20, gates | 20423 (719 / 19704) | 8921 | 260 | $0.0000 ($0.0000) | $0 | 479 / 466 | 0.51 / -7.82 | 0 | +0.05 |
| N=3 clip 0.2, gates | 40335 (327 / 40008) | 13855 | 126 | $0.0005 ($0.0003) | $0 | 847 / 806 | 0.45 / -4.95 | 0 | -0.42 |
| N=3 $0.20, gates | 57564 (509 / 57055) | 18678 | 156 | $0.0006 ($0.0003) | $0 | 847 / 806 | 0.61 / -4.5 | 0 | -0.52 |
| N=5 clip 0.2, gates | 62326 (675 / 61650) | 19077 | 149 | $0.0005 ($0.0003) | $0 | 899 / 809 | 1.19 / -0.37 | 0 | +0.36 |
| N=5 $0.20, gates | 88638 (892 / 87747) | 26454 | 184 | $0.0006 ($0.0003) | $0 | 882 / 789 | 1.45 / -0.11 | 0 | +0.57 |
| N=1 clip 0.2, live | 16400 (12198 / 4202) | 5049 | 1719 | $0.0000 ($0.0000) | $0 | 381 / 271 | -1.2 / -0.79 | 0 | -2.00 |
| N=1 $0.20, live | 19854 (15247 / 4607) | 7330 | 2512 | $0.0000 ($0.0000) | $0 | 357 / 254 | -1.47 / -0.98 | 0 | -2.37 |
| N=3 clip 0.2, live | 41570 (9763 / 31807) | 14214 | 1864 | $0.0001 ($0.0001) | $0 | 768 / 644 | -1.13 / -0.74 | 0 | +1.53 |
| N=3 $0.20, live | 54954 (14230 / 40724) | 17352 | 3028 | $0.0002 ($0.0001) | $0 | 724 / 609 | -1.37 / -0.89 | 0 | +2.08 |
| N=5 clip 0.2, live | 61959 (10076 / 51883) | 21487 | 2428 | $0.0002 ($0.0001) | $0 | 959 / 798 | -0.44 / -0.43 | 0 | +0.74 |
| N=5 $0.20, live | 82109 (14156 / 67953) | 26358 | 3650 | $0.0002 ($0.0001) | $0 | 872 / 712 | -1.04 / -1.73 | 0 | +1.21 |
| N=1 clip 0.2, live, offset 1 | 18253 (1880 / 16372) | 6374 | 1492 | $0.0000 ($0.0000) | $0 | 540 / 450 | -1.18 / -2.57 | 0 | -1.66 |
| N=3 clip 0.2, live, offset 1 | 44025 (1257 / 42768) | 19894 | 1032 | $0.0000 ($0.0000) | $0 | 831 / 718 | -0.68 / -0.41 | 0 | +1.11 |
| N=5 clip 0.2, live, offset 1 | 52358 (1995 / 50363) | 19679 | 1574 | $0.0000 ($0.0000) | $0 | 999 / 835 | -0.63 / 0.59 | 1903 | -0.05 |
| N=1 clip 0.2, live, offset 1, re-centre on fill | 18104 (2611 / 15494) | 5794 | 1737 | $0.0000 ($0.0000) | $0 | 370 / 285 | -1.43 / -3.19 | 0 | -1.80 |
| N=5 clip 0.2, live, hyst 0.06 | 60054 (10163 / 49891) | 21486 | 2956 | $0.0002 ($0.0001) | $0 | 965 / 819 | -1.01 / -1.64 | 0 | -0.52 |
| N=1 clip 0.2, live, offset 1, hyst 0.06 | 18119 (1838 / 16280) | 5958 | 1460 | $0.0000 ($0.0000) | $0 | 486 / 407 | -1.61 / -3.12 | 0 | -1.24 |

**What the columns support (SIMULATED, 9.5 h, 2 tapes, few markets):**

- **More resting liquidity, small per-level size.**
  - The ladder rests 2-6× the contract-seconds of production, mostly below the touch.
  - Its fill rate per order is lower than the single bid. Fills and contracts go up.
- **With the production gates, the ladder barely trades.**
  - 1 slot: 0 fills for N = 3 or 5.
  - 3 slots: N = 5 gives +0.36 to +0.57, CI spans 0.
  - It is not better than production favorite (vs fav −0.16 to −0.37, CI spans 0).
- **With the owner's live settings, results are mixed and sign-unstable.**
  - 1 slot: every live ladder / offset row is below production favorite.
    - N=1 live: −1.30 [−2.30, −0.33].
    - N=5 live: −2.02 [−3.30, −0.83].
    - N=1 offset 1: −2.83 [−4.33, −1.58].
    - Each of these CIs excludes 0.
  - 3 slots:
    - N=3 live settles +1.53 [+1.01, +2.15] and +2.08 [+1.22, +3.27] ($0.20), CIs above 0. Against production favorite this is +0.80 / +1.35, with CIs spanning 0.
    - N=1 and N=1 offset 1 are negative: −2.00 and −1.66.
  - Markouts of the live rows are negative (−0.4 to −2c per contract at +30 s), against +1.8 to +3c for production. The fills are adversely selected.
  - **No configuration is consistently better than production favorite.** Route B remains the best row in both slot counts.
- **Offset 1 vs 0** (live, clip 0.2):
  - 1 slot: fill rate 0.16 vs 0.21; mean time-to-fill 94 vs 100 s; settled −1.90 vs −0.37.
  - 3 slots: 0.14 vs 0.26; 72 vs 130 s; −1.66 vs −2.00.
  - The owner's "1 below the best bid" rule (N=1, offset 1) is negative in both slot counts. The fill-re-centre variant is similar: −1.84 / −1.80.
- **Hysteresis 0.06 vs 0.02.**
  - Favourite flips fall from 204 to 104.
  - P&L does not improve:
    - N=5 live, 3 slots: −0.52 vs +0.74;
    - N=1 offset 1, 3 slots: −1.24 vs −1.66;
    - 1 slot: about equal.
  - The live 4 flips in 3 minutes near 50/50 is consistent with hysteresis 0.02 on a fair near 0.5; a wider value halves flips without a measured P&L benefit.
- **Rewards and rebates are 0** in every row. THEORETICAL rewards are ≤ $0.01; no PAID rows; no rebates; maker fee 0.
- **The $3 stop** bound only in the 3-slot N=5 offset-1 row (1,903 stopped steps).

### Env for a single-market run of the owner's rule (if the owner decides)

```
PMUS_BEST_BID_MODE=1  PMUS_BEST_BID_LEVELS=0  PMUS_BEST_BID_PAIR_ADMIT=1
PMUS_BEST_BID_ACQ=favorite  PMUS_BEST_BID_ACQ_HYST=0.02
PMUS_BEST_BID_ACQ_SIMPLE=1
PMUS_BEST_BID_ACQ_OFFSET_TICKS=1          # 1 tick below the best bid
PMUS_BEST_BID_ACQ_LADDER=1                # or 3 / 5 for more resting bids
PMUS_BEST_BID_ACQ_CLIP_USD=0.20           # or PMUS_BEST_BID_ACQ_CLIP=0.2
PMUS_BEST_BID_ACQ_RECENTRE=move           # or fill (owner's manual practice)
PMUS_BEST_BID_ACQ_COOLDOWN_S=0
PMUS_RN1_OPEN_PACE_PER_MIN=0              # or >= N
# multi-market: PMUS_RN1_PIN="<slug1>,<slug2>"  PMUS_TWO_SIDED_MAX_MARKETS=2
# unchanged safety: $1 residual, $12/market, $3 stop counting resting,
# maker-only, strict sports scope + pin, submission lock/window
```

The fair-value settings stay whatever the owner runs. The simple profile's admission inherits `PMUS_BEST_BID_MIN_EDGE_USD` / `PMUS_BEST_BID_AS_USD`.

### Ladder blockers / caveats

1. **No settled-P&L advantage** over production favorite is established. The 3-slot N=3 live result (+1.53) is not reproduced at 1 slot (−0.35), and the paired difference CIs span 0.
2. **Adverse selection.** The live settings' fills have negative markouts.
3. **Pair cap vs ladder.** A resting hedge at 0.97 − average caps the favoured ladder's top price: favoured bid + hedge ≤ 0.97, enforced by `final_gate`. While a hedge rests, the ladder cannot follow the touch upward.
4. **Request rate.** Re-centring at N = 1 offset 1 cancels and re-posts on every 1-tick move: 540 orders / 450 cancels in 9.5 h at 3 slots. The venue request budget is unchanged and was not modelled.
5. **Replay limits** are as in §8. The replay places our orders outside the recorded book (no self-chasing, no queue displacement by our own size).

## 11. Pin the game, not the side; per-order handling of a favourite flip (owner directive, 2 Dec)

This is the smallest correction on top of 1376ebf76. It reuses the dynamic favourite (`favorite_side` + hysteresis, recomputed every pass) and the ladder. No new controller was added and no static configuration was introduced. It applies only under `PMUS_BEST_BID_ACQ_SIMPLE=1`, so with the flags off everything is identical.

**1. Side pin combined with the profile fails closed.**
- Where: `_rn1_best_bid` safety loop (N:~17656).
- If `PMUS_RN1_PIN` names a SIDE for a market while `ACQ=favorite` + `SIMPLE` are on:
  - both sides of that market are refused with `acq_config_conflict:side_pin`;
  - `BEST_BID_ACQ_CONFIG_CONFLICT` is logged once per market.
- **Why refuse rather than reinterpret:** silently treating `slug:NO` as a game pin would widen an operator restriction, letting the bot bid YES where the configuration said NO only. A pin can only narrow what the bot may do, so the safe failure is to do nothing new until the pin is corrected to `slug`.
- Without the profile, a side pin keeps its old meaning (`pinned_other_side`).
- A game-only pin (`PMUS_RN1_PIN=<slug>`) works: the favourite is chosen every pass and flips in-process (test).

**2. Favourite flip: each resting order is re-evaluated.**
- Where: the reconcile in `_rn1_best_bid` plus a new `Engine._bb_flip_keep` (N:~18129).
- For the NOT-favoured side, each resting bid (for example the old favourite's ladder) is kept **only if it is economically justified as inventory management**: it hedges / nets held exposure on the other side.
- Check order: cheapest first. A whole order is kept only while both hold:
  - price + the other side's held average ≤ the hedge pair cap (`PMUS_BEST_BID_ACQ_PAIR_CAP`, ≤ `PMUS_RN1_PAIR_CAP`);
  - its quantity fits in the remaining unpaired quantity.
- Every other bid is cancelled with `acq_flip:not_justified`.
- When nothing is kept, the existing pairing rule re-posts a correctly sized fractional hedge.
- The new favourite's ladder is built on top. Its pair-cost check counts the kept bids, the same partner set as `final_gate`.
- Inventory is never sold (buy-only), and safety reasons still take precedence.
- Hysteresis is unchanged.

**3. Accounting and risk are unchanged and reused.**
- Average cost comes from the book (`_record_fill`).
- Pair cash is realized at pairing and the residual at settlement (`pmus_pilot_pnl.market_result`).
- The worst case is computed over filled + resting + reserved + uncertain orders on both sides (`committed` / `joint_worst` in sizing and `final_gate`).
- Rewards stay THEORETICAL and separate. Admission uses only the verified incremental reward (`best_bid_reward_verified` = 0; test).

**Replay mirror:** `Market._bb_flip_keep` in `src/pmus_directional_backtest.py`.

**Tests:** `tests/test_pmus_best_bid_acq_flip.py`, 11 tests.
- **Four reversals (5 favourite states)** with inventory on both sides and partial fills. At every step:
  - no blanket cancel: a justified YES hedge is kept on the flip back to NO;
  - unjustified bids are cancelled with `acq_flip:not_justified`;
  - every resting YES + NO pair costs ≤ the cap;
  - the $1 joint worst case holds;
  - average cost and realized pair cash match the netting formula;
  - only post-only opening/extension buys are sent (no sells, no takers).
- Outstanding orders on both sides at a flip; held inventory is untouched.
- A partial fill during a flip.
- The side-pin conflict, which fails closed and logs once.
- A game-only pin flipping 5 times in-process, with no restart.
- Unverified rewards never enter admission.
- Lock / loss stop / halt / no_fair hold across flips. Under no_fair, only the existing pairing rule may bid the lighter side.
- Flag-off: the flip rule is never reached.
- One existing ladder test was updated: a flip with nothing held on the new favourite now cancels with `acq_flip:not_justified`.
- The shared $1 stress harness's lost-answer wrapper recurses when installed on a pass that sends nothing (its closure captures itself as `real`). Seed 7 hit this after the change, so the ladder stress now uses seeds 3/19/23. This is a harness artifact, not an engine path.

**Parity:**
- full suite, sequential: 26 failed / 8,137 passed, **identical failing set** to `9c9a1446a`;
- flag-off harness byte-identical in 4 configurations (68,805 / 101,625 / 63,238 / 77,634 bytes);
- Route B harness: stream (7,870 bytes) and stdout identical;
- `favorite_accumulation_replay` JSON byte-identical.

### Comparison vs 1376ebf76 (SIMULATED)

The ladder rows were rerun with the same columns as §10 (`favorite_ladder_replay_result.json` now holds the new run).

"Fav flips" counts favourite changes over every market of both tapes. "Flip cancels" counts old-favourite bids cancelled as not justified.


**1 slot** — 1376ebf76 (blanket cancel on flip) → this commit (per-order flip rule):

| Row | Fav flips | Flip cancels (not justified) | Fills before → after | Settled before → after [90%] | vs fav after [90%] | Markout +30 s after (c) |
|---|---|---|---|---|---|---|
| Route B | 0 | 0 | 11 → 11 | +2.02 → +2.02 [+0.88, +3.16] | +1.08 [-0.90, +3.59] | 1.62 |
| favorite (production) | 204 | 0 | 12 → 12 | +0.93 → +0.93 [+0.67, +1.21] | +0.00 [+0.00, +0.00] | 1.79 |
| N=1 clip 0.2, gates | 204 | 0 | 2 → 2 | +0.01 → +0.01 | -0.92 [-1.19, -0.67] | 0.5 |
| N=1 $0.20, gates | 204 | 0 | 2 → 2 | +0.01 → +0.01 | -0.92 [-1.18, -0.67] | 0.5 |
| N=3 clip 0.2, gates | 204 | 0 | 0 → 0 | +0.00 → +0.00 | -0.93 [-1.21, -0.67] | None |
| N=3 $0.20, gates | 204 | 0 | 0 → 0 | +0.00 → +0.00 | -0.93 [-1.21, -0.67] | None |
| N=5 clip 0.2, gates | 204 | 0 | 0 → 0 | +0.00 → +0.00 | -0.93 [-1.21, -0.67] | None |
| N=5 $0.20, gates | 204 | 0 | 0 → 0 | +0.00 → +0.00 | -0.93 [-1.21, -0.67] | None |
| N=1 clip 0.2, live | 204 | 0 | 33 → 33 | -0.37 → -0.37 [-1.35, +0.41] | -1.30 [-2.30, -0.33] | -1.21 |
| N=1 $0.20, live | 204 | 0 | 29 → 29 | -0.71 → -0.71 [-2.22, +0.47] | -1.64 [-3.05, -0.36] | -1.28 |
| N=3 clip 0.2, live | 204 | 3 | 50 → 51 | -0.35 → -0.32 [-1.55, +0.91] | -1.25 [-2.83, +0.26] | 0.07 |
| N=3 $0.20, live | 204 | 3 | 42 → 43 | -0.22 → -0.17 [-1.45, +1.10] | -1.10 [-2.67, +0.43] | -0.43 |
| N=5 clip 0.2, live | 204 | 0 | 55 → 55 | -1.09 → -1.09 [-2.43, +0.18] | -2.02 [-3.30, -0.83] | -1.08 |
| N=5 $0.20, live | 204 | 0 | 52 → 53 | -1.09 → -1.04 [-2.33, +0.18] | -1.97 [-3.21, -0.81] | -1.75 |
| N=1 clip 0.2, live, offset 1 | 204 | 0 | 41 → 41 | -1.90 → -1.90 [-2.77, -1.03] | -2.83 [-4.33, -1.58] | -1.29 |
| N=3 clip 0.2, live, offset 1 | 204 | 0 | 27 → 27 | -0.83 → -0.83 [-1.71, +0.04] | -1.76 [-2.98, -0.77] | -0.38 |
| N=5 clip 0.2, live, offset 1 | 204 | 0 | 45 → 45 | -0.99 → -0.99 [-2.28, +0.19] | -1.92 [-3.20, -0.74] | -0.89 |
| N=1 clip 0.2, live, offset 1, re-centre on fill | 204 | 0 | 38 → 38 | -1.84 → -1.84 [-2.54, -1.14] | -2.77 [-4.08, -1.71] | -1.53 |
| N=5 clip 0.2, live, hyst 0.06 | 104 | 0 | 55 → 55 | -1.09 → -1.09 [-2.43, +0.18] | -2.02 [-3.30, -0.83] | -1.08 |
| N=1 clip 0.2, live, offset 1, hyst 0.06 | 104 | 0 | 42 → 42 | -2.00 → -2.00 [-2.77, -1.23] | -2.93 [-4.37, -1.73] | -1.34 |

**3 slots** — 1376ebf76 (blanket cancel on flip) → this commit (per-order flip rule):

| Row | Fav flips | Flip cancels (not justified) | Fills before → after | Settled before → after [90%] | vs fav after [90%] | Markout +30 s after (c) |
|---|---|---|---|---|---|---|
| Route B | 0 | 0 | 35 → 35 | +3.22 → +3.22 [+1.94, +4.91] | +2.49 [-0.27, +6.04] | 1.28 |
| favorite (production) | 204 | 0 | 18 → 18 | +0.73 → +0.73 [-1.07, +1.96] | +0.00 [+0.00, +0.00] | 2.97 |
| N=1 clip 0.2, gates | 204 | 0 | 3 → 3 | +0.04 → +0.04 [+0.01, +0.06] | -0.69 [-1.97, +0.91] | 1.17 |
| N=1 $0.20, gates | 204 | 0 | 3 → 3 | +0.05 → +0.05 [+0.02, +0.07] | -0.68 [-1.97, +0.92] | 0.51 |
| N=3 clip 0.2, gates | 204 | 0 | 9 → 9 | -0.42 → -0.42 [-0.94, +0.10] | -1.15 [-2.52, +0.57] | 0.45 |
| N=3 $0.20, gates | 204 | 0 | 9 → 9 | -0.52 → -0.52 [-1.17, +0.13] | -1.25 [-2.72, +0.51] | 0.61 |
| N=5 clip 0.2, gates | 204 | 0 | 36 → 36 | +0.36 → +0.36 [-0.84, +1.47] | -0.37 [-1.84, +1.31] | 1.19 |
| N=5 $0.20, gates | 204 | 0 | 31 → 31 | +0.57 → +0.57 [-1.03, +2.08] | -0.16 [-1.87, +1.62] | 1.45 |
| N=1 clip 0.2, live | 204 | 0 | 98 → 98 | -2.00 → -2.00 [-4.43, +0.20] | -2.73 [-5.59, +0.06] | -1.2 |
| N=1 $0.20, live | 204 | 0 | 91 → 91 | -2.37 → -2.37 [-4.98, +0.05] | -3.10 [-6.08, -0.17] | -1.47 |
| N=3 clip 0.2, live | 204 | 0 | 81 → 81 | +1.53 → +1.53 [+1.01, +2.15] | +0.80 [-0.83, +2.54] | -1.13 |
| N=3 $0.20, live | 204 | 0 | 79 → 79 | +2.08 → +2.08 [+1.22, +3.27] | +1.35 [-0.52, +3.39] | -1.37 |
| N=5 clip 0.2, live | 204 | 0 | 108 → 109 | +0.74 → +0.59 [-1.38, +2.23] | -0.14 [-2.63, +2.26] | -0.47 |
| N=5 $0.20, live | 204 | 0 | 105 → 105 | +1.21 → +1.21 [-1.04, +3.15] | +0.48 [-2.24, +3.13] | -1.04 |
| N=1 clip 0.2, live, offset 1 | 204 | 0 | 77 → 77 | -1.66 → -1.66 [-4.14, +0.80] | -2.39 [-5.19, +0.44] | -1.18 |
| N=3 clip 0.2, live, offset 1 | 204 | 0 | 66 → 66 | +1.11 → +1.11 [-0.35, +2.97] | +0.38 [-1.76, +2.70] | -0.68 |
| N=5 clip 0.2, live, offset 1 | 204 | 0 | 91 → 91 | -0.05 → -0.05 [-2.08, +1.28] | -0.78 [-3.02, +1.29] | -0.63 |
| N=1 clip 0.2, live, offset 1, re-centre on fill | 204 | 0 | 71 → 71 | -1.80 → -1.80 [-4.19, +0.40] | -2.53 [-5.33, +0.27] | -1.43 |
| N=5 clip 0.2, live, hyst 0.06 | 104 | 0 | 110 → 107 | -0.52 → -0.40 [-2.63, +1.58] | -1.13 [-3.81, +1.43] | -0.98 |
| N=1 clip 0.2, live, offset 1, hyst 0.06 | 104 | 0 | 66 → 66 | -1.24 → -1.24 [-3.47, +0.81] | -1.97 [-4.56, +0.67] | -1.61 |

**Reading.**
- The rule changes almost nothing on these tapes:
  - only 3 cancels were counted as not justified;
  - fills changed by at most 3;
  - settled P&L changed by at most ±0.15.
- The reason: in the replay, flips with a resting old-favourite ladder AND held new-favourite exposure are rare. Most of the 204 flips happen in markets without orders, and the 1-slot flips near 50/50 mostly found nothing held on the new favourite, so nothing qualified as a hedge.
- §10's conclusions are unchanged. No setting beats production favorite on settled P&L with an interval excluding 0, and Route B stays the best row.

### Env for a game-pinned single-market run (if the owner decides)

```
PMUS_RN1_PIN=<slug>                       # the GAME only -- no ":YES"/":NO"
PMUS_TWO_SIDED_MAX_MARKETS=1
PMUS_BEST_BID_MODE=1  PMUS_BEST_BID_LEVELS=0  PMUS_BEST_BID_PAIR_ADMIT=1
PMUS_BEST_BID_ACQ=favorite  PMUS_BEST_BID_ACQ_HYST=0.02
PMUS_BEST_BID_ACQ_SIMPLE=1
PMUS_BEST_BID_ACQ_LADDER=1                # or 3 / 5
PMUS_BEST_BID_ACQ_OFFSET_TICKS=1          # owner's rule; 0 = at the touch
PMUS_BEST_BID_ACQ_CLIP_USD=0.20           # or PMUS_BEST_BID_ACQ_CLIP=0.2
PMUS_BEST_BID_ACQ_RECENTRE=move           # or fill
PMUS_BEST_BID_ACQ_COOLDOWN_S=0  PMUS_RN1_OPEN_PACE_PER_MIN=0
# fair-value settings as the owner runs them (admission inherits
# PMUS_BEST_BID_MIN_EDGE_USD / PMUS_BEST_BID_AS_USD); all hard limits
# unchanged: $1 residual, $12/market, $3 stop counting resting, maker-only,
# strict sports scope, submission lock/window, halts, watchdog, latch
```

A side pin (`<slug>:NO`) with this profile now fails closed: `BEST_BID_ACQ_CONFIG_CONFLICT`, and nothing new is placed in that market.

## 12. Owner follow-up (2 Dec): late-game hedges, wider order retention, exposure cap

All of this is development only and changes nothing live. It only acts under `PMUS_BEST_BID_ACQ_SIMPLE=1`.

### 12.1 Late-game cutoff and risk-reducing orders

**Finding.**
- In best-bid mode, `late:<why>` (for example `late:Q4`) was applied to BOTH sides, hedges included.
- The only hedge exception was for `max_markets`.
- The older two-sided path, by contrast, lets completions continue after the cutoff ("no new pairs; completions continue").
- So a position held into the fourth quarter could not be hedged even when a pair inside the cap was available.

**Effect on 1 Dec ind-cle.** No hedge was blocked that night. Two other conditions would already have refused it:
- the side pin `:NO` blocked YES;
- YES at about 0.58 plus the held NO average of 0.473 is about 1.05, which is above the 0.97 pair cap.

**Change.** In the profile, a `late:` block is lifted for ONE side only, and only when all of these hold:
- the pairing rule admits that side (`_bb_pairing`): the bid pairs held inventory inside the pair cap, and its size is no larger than the unpaired quantity (oversize is cancelled `economic:pairing_excess`);
- no account-wide block is in force;
- the reason is not `late:excluded`.

Every other check still applies: pin conflict, market type, depth and intl guard. The favoured side stays blocked, so there is no new opening or extension. The admission is logged `bb_pairing_late`. `final_gate` already passes a correctly sized completion through, inside the pair cap.

**Tests.**
- `test_late_cutoff_allows_only_the_risk_reducing_hedge`.
- `test_late_cutoff_hedge_exception_is_narrow`, covering five cases:
  - profile off: unchanged, nothing new;
  - `excluded`;
  - pair above the cap;
  - account halt;
  - side-pin conflict.

### 12.2 Order retention on a favourite flip: inventory management, not hedges only

The §11 rule kept an order on the side that is no longer favoured only as a hedge. A second test is now added. A non-hedge order is also kept when it is economically justified on its own, which means BOTH of the following hold.

1. **Admission.** It passes the same admission a new bid would face (`_bb_admit`: the profile's admission with the VERIFIED reward) at its own price.
   - `best_bid_reward_verified` is 0 today, because no venue source verifies a per-order reward increment.
   - So rewards enter the formula, but only at their verified value. Projected rewards never count.
2. **Ceilings.** Keeping it stays inside the per-market spend room, the unpaired cap and the joint worst case (`_bb_keep_exposure_why`, the same ceilings `final_gate` applies).
   - These are counted over every other open order in the market.
   - On its own side, only the orders already kept are counted, because the rest are cancelled this pass.

Orders that fail both tests are cancelled `acq_flip:not_justified`. Kept orders are re-judged every pass, so one is cancelled once the fair moves against it.

**Tests.**
- `test_flip_keeps_an_admissible_bid_that_is_not_a_hedge`: a flip at fair 0.46 keeps all three YES bids; a move to fair 0.40 cancels them.
- `test_flip_retention_respects_the_unpaired_cap`.

**Replay.** `pmus_directional_backtest` does not model the late cutoff or this second test. The §11 replay numbers are therefore unchanged and do not include these two rules.

### 12.3 Exposure cap on 1 Dec

The live boot record (deployment 07cb1d9f, 01:45:24Z) shows `residual_cap_usd: "3"`, the per-market unpaired cap the owner approved for that run ("$3 cap and 3 contracts"). The $1.42 one-sided exposure was inside it.

The "$1" quoted in §11 is the release candidate's default and the cap used in the tests (`_check`). It is not the 1 Dec live setting. A run of this build uses whatever `PMUS_RN1_RESIDUAL_CAP_USD` the owner authorizes.

### 12.4 Harness fix

The shared $1 stress harness (`tests/test_pmus_best_bid_pair_admit.py::_cap_stress`) armed fault wrappers that captured the loop variable `real`. When a wrapper was armed in a pass that sent nothing, it later wrapped itself and recursed.

The fix binds `real` per wrapper and disarms an unconsumed wrapper after the pass. The ladder stress is back on seeds 3, 7, 19 and 23. This is a test fix only; no engine path is involved.

## 13. Closeout of 1 Dec `aec-nba-ind-cle` and offline coverage (#251, owner 2 Dec 02:43Z)

### 13.1 Exposure limit: $1 vs $3, trail from the evidence

| Time (UTC) | Event | Source |
|---|---|---|
| 1 Dec 04:47:33 | Route B configuration set with `PMUS_RN1_RESIDUAL_CAP_USD=1.00` | Railway set-variables |
| 2 Dec 01:35:52 | Options offered to the owner. **Option A:** "Raise the $1 one-sided cap (`PMUS_RN1_RESIDUAL_CAP_USD`) to, say, $3, and the order size … to 3 contracts … Weakens a safety cap you asked me to keep." | session record |
| 2 Dec 01:36:29 | Owner: **"A tonight, $3 cap and 3 contracts"** | session record |
| 2 Dec 01:36:40 | Set `PMUS_RN1_RESIDUAL_CAP_USD=3`, `PMUS_BEST_BID_ACQ_CLIP=3`, `PMUS_BEST_BID_MAX_QTY=3`, `PMUS_RN1_QTY=3` | Railway set-variables |
| 2 Dec 01:43:52 | Set `PMUS_BEST_BID_LEVELS=1,2,3`, `PMUS_RN1_PIN=aec-nba-ind-cle-2026-12-01:NO`, `PMUS_BEST_BID_MAX_QTY=1` (the "1 tick below ladder tonight" request). This is the Cavaliers-only static ladder. | Railway set-variables |
| 2 Dec 01:45:24 | Boot record of deployment 07cb1d9f shows the effective values: `residual_cap_usd "3"`, `qty "3"`, `per_market_usd "12"`, `pair_cap "0.97"`, `pin {ind-cle: NO}`, `max_markets 1`, `late_cutoff true`, `daily_loss_usd "15"`; campaign stop $3 (`loss_capacity.stop_usd "3"`) | bot log |

**Conclusion.**
- The **effective** limit was $3, set under the owner's 01:36Z approval of Option A.
- The **standing** limit before that was $1.
- Peak one-sided exposure was $1.42, so it was inside the effective $3 cap and above the standing $1.
- The cap was a deliberate, approved change, not an enforcement failure. The change still weakened a safety limit, and the report at the time should have said so plainly.
- **Live configuration still carries `PMUS_RN1_RESIDUAL_CAP_USD=3`.** It is locked after the 03:00Z window. Restoring 1.00 needs the owner's go-ahead because it is a live configuration change.

### 13.2 Order ownership and the loss

Bot orders on `aec-nba-ind-cle-2026-12-01` (`ORDER` / `FILL` / `BEST_BID_CANCEL` events):

| Order | Side | Px | Qty | Stage | Result |
|---|---|---|---|---|---|
| E2MF82Y055P4 | NO | 0.76 | 1 | rn1_open (01:04Z) | never filled |
| E2MTNT3G35P7 | NO | 0.55 | 1 | rn1_open (01:29Z) | filled 01:30:25Z |
| E2N5BNP015P8 | NO | 0.43 | 1 | rn1_extend (01:52Z) | filled 01:54:41Z |
| E2N5BXKG15P8 | NO | 0.42 | 1 | rn1_extend (01:52Z) | cancelled 01:54:58Z `safety:late:Q4` |
| E2N5DGB015P8 | NO | 0.44 | 1 | rn1_extend (01:52Z) | filled 01:54:35Z |

- The owner's manual orders (`MANUAL_ORDER_IDS`, from the account activity feed) are on `aec-nba-atl-mia`, `astatc-nba-atl-mia-*` props and `aec-atp-*`. **None is on ind-cle.**
- **Loss:**
  - fills cost 0.55 + 0.44 + 0.43 = $1.42;
  - maker fee rate 0, so fees $0;
  - public settlement price 1 (YES = Pacers), so NO pays $0;
  - **settled −$1.42**, equal to the book's `realized_settled_usd −1.42`.
- **Venue confirmation.** The venue redemption/resolution row is still pending. A losing position redeems $0, so the cash balance should not move at resolution.
- **Rewards.** 1 Dec reward day: projected $0.00 THEORETICAL, pending $0, nothing PAID.

### 13.3 Offline regression coverage (this branch)

| Requirement | Tests |
|---|---|
| Netting (pairs at pairing, residual at settlement; average cost) | `_pnl_check` inside the reversal tests; `pmus_pilot_pnl` suites |
| Partial fills | `test_partial_fill_during_a_flip`; partial fills inside `test_four_flips_...` |
| Outstanding reservations (lost answer) | `test_lost_answer_reservation_across_reversals`; the $1 stress (lost answer and crash, seeds 3/7/19/23) |
| Favourite reversals | `test_four_flips_...`, `test_game_only_pin_flips_in_process`, `test_outstanding_orders_on_both_sides_at_a_flip`, `test_flip_keeps_an_admissible_bid_that_is_not_a_hedge`, `test_flip_retention_respects_the_unpaired_cap` |
| Late-game safety | `test_late_cutoff_allows_only_the_risk_reducing_hedge`, `test_late_cutoff_hedge_exception_is_narrow` (5 cases) |
| Emergency shutdown | `test_safety_latch_during_a_flip_cancels_everything_keeps_inventory`, `test_shared_halt_during_a_flip_cancels_resting`, `test_blocks_hold_across_a_flip` (lock / loss stop / halt / no fair) |
| Window expiry | `test_window_expiry_during_a_flip_cancels_new_exposure` |
| Side-pin conflict | `test_side_pin_with_the_profile_fails_closed` |

### 13.4 Replay loss-stop overshoot

See §5a. The −$3.68 total was the sum of two independently stopped tapes, and neither went below −$3 on its own. Separately, the replay checked the stop before adding the new bid, whereas production checks it with the bid included. That was fixed in `Market._stop_refuses` and is pinned by `test_replay_stop_counts_the_new_bid_like_final_gate`. After the fix the row reads −2.09.

### 13.5 Preservation

`39731f1ec` is kept unchanged: this work is committed on top of it with no history rewritten, and `preserve/l5-favorite-simple-39731f1ec` points at it.

## 14. Overnight review (development only, 2 Dec)

Scope: the favorite simple profile under the prepared single-game configuration (game pin only, 1 market, ladder 3, offset 1, clip 0.2, min edge 0, $1 residual, $12 per market, pair cap 0.97, $3 campaign stop, pace 12/min, late cutoff on). This is a code review with targeted fixes. Nothing was deployed and no configuration was touched. With the profile off, the fixes are unreachable.

Tests: `tests/test_pmus_best_bid_acq_review.py`. The three defect tests failed on b18e54838 and pass after the fix. All three defects sit in the §12.1 late-cutoff exception. Each fix touches only the set of sides that exception opens (`late_sides`), which is empty unless the profile is on and a late block is lifted for a hedge.

### 14.1 Defects

| # | Defect | Evidence | Fix | Test |
|---|---|---|---|---|
| 1 | After the late cutoff, the side opened for the hedge (§12.1) still applied the flip rule's second retention test (§12.2, admission + ceilings). That test keeps resting bids that are **not** hedges, so bids beyond the unpaired quantity (new exposure) stayed resting after the cutoff. | Held NO 0.40 @ 0.435; YES bids 0.30 / 0.29 / 0.28 × 0.2 (0.6 > 0.4), admissible at fair YES 0.40. After `late:Q4` all 0.6 stayed resting. | On a side whose late block is lifted only for the hedge, `_bb_flip_keep` runs the hedge test only (`prob` not passed). Orders beyond the unpaired quantity are cancelled `acq_flip:not_justified`. | `test_late_cutoff_keeps_no_non_hedge_bid_on_the_hedge_side` |
| 2 | A hedge resting **below** a too-dear touch (the hedge-depth price, inside the pair cap) was cancelled `safety:late:…` when the cutoff arrived. The exception looked only at the touch price, and the touch did not pair inside the cap. The cutoff thus removed a risk-reducing order. | Held NO 0.40 @ 0.435; YES touch 0.55 (0.985 > 0.97); hedge rests at 0.53 × 0.40. After `late:Q4` the hedge was cancelled. | The late exception also opens the side when a resting order on it already pairs inside the cap. That order is kept by the hedge-only test (fix 1). No order is ever sent above the pair cap: the pre-check `bb_pair_cap` and `final_gate` still refuse one at the touch. | `test_late_cutoff_keeps_a_resting_below_touch_hedge` |
| 3 | After the cutoff, a resting bid on a side opened for the hedge was kept by the generic keep rule because it passed the price **admission**, even though it did not pair inside the cap. One case: the favourite has flipped to the lighter side and an older favoured bid rests above the cap. That bid is not the "pairing bid inside the cap" that the exception allows. | Held NO 0.40 @ 0.435, favourite YES, YES 0.55 × 0.2 resting (0.985 > 0.97, admissible at fair 0.60), YES touch 0.50 pairs. After `late:Q4` the 0.55 bid stayed resting. | On such a side, a bid that does not pair inside the cap is cancelled `late:not_pairing`. | `test_late_cutoff_keeps_only_bids_that_pair_inside_the_cap` |

### 14.2 End-to-end trace (`test_trace_favourite_no_ladder_fill_replenish_flip_late`)

The trace runs under the prepared configuration with conservative fair, AS 0.01 and the joint check off. It does not model the campaign stop, which needs the meter fixture.

1. **Favourite NO, touch refused, ladder below it.**
   - NO touch 0.65, conservative NO fair 0.62.
   - The touch is refused with `bb_negative_edge`: 0.62 − 0.65 − 0 − 0.01 < 0. This is intended.
   - The ladder is **not** refused. Its anchor is the highest admissible tick at or below touch − 1 (within 10 ticks), here 0.61. Levels 0.61 / 0.60 / 0.59 × 0.2 are placed, each admitted at its own price. The log shows `admission.NO.depth_from = 0.65`.
2. **Fair moves above the touch.** At conservative 0.70 the target is 0.64, 3 ticks away from 0.61, which is more than N − 1. The ladder re-centres to 0.64 / 0.63 / 0.62. That makes 6 sends, within the pace of 12.
3. **Two levels fill, then replenish.**
   - Held NO 0.40 @ 0.635.
   - Both levels are re-posted at the same ticks.
   - A YES hedge is placed at the touch, 0.33 × 0.40 (0.965 ≤ 0.97). It is admitted on pair economics although the YES fair refuses it, and it is sent before the replenishment.
4. **Flip to YES.**
   - The NO ladder is cancelled `acq_flip:not_justified` (no hedge, no NO admission).
   - Inventory is never sold.
   - The YES ladder is placed at 0.32 / 0.31 / 0.30, inside the cap against held NO 0.635.
   - The at-touch YES hedge (our own bid was the touch) is replaced one tick lower (`acq_ladder:off_ladder`).
5. **Late cutoff.**
   - Nothing new is sent.
   - One YES bid (0.32 × 0.2) is kept under one-per-side, inside the cap and within the unpaired quantity.
   - The other YES levels are cancelled.

### 14.3 Observations (not defects; nothing changed)

- **Reward term.** `best_bid_reward_verified` always returns 0, so the reward term in both admission formulas and in the flip retention test is inert. The code runs, but it can never change a decision.
  - Credited / PAID reward rows are daily, per-programme aggregates. They are not a per-order increment, so turning a PAID history into a per-contract credit for a new order is itself a projection.
  - A verified source would need venue attribution of reward to specific orders, or a reward the venue guarantees in advance for a specific resting order. Neither exists in the code today. PAID amounts stay accounting-only (Net = trading + PAID).
- **Joint worst case.** Under `LEVELS=0` with `PMUS_RN1_JOINT_EXPOSURE` unset, `final_gate` does not run `joint_exposure_why`; only the aggregate `committed()` applies. A 20,000-case random search over books consistent with the pair cap found the unpaired figure of `committed()` equal to the every-subset worst case (`joint_worst`). Spend differed by less than $0.01. The $1 residual bound therefore holds without the joint check, but §11's wording "joint_worst in … final_gate" does not describe this configuration.
- **Hedges are opening-stage orders.** A best-bid hedge is sent as `rn1_open`, not as a completion stage. As a result:
  - it shares the 12/min opening pace with the ladder;
  - it is refused by the campaign stop, daily stop and account blocks;
  - it is held by a vol/jump pause.

  This is unchanged Route B behaviour. Changing it would be a policy decision.
- **Late cutoff on the favoured lighter side.** One-per-side keeps a single bid. The hedge can therefore be smaller than the unpaired quantity (0.2 of 0.4 in the trace). This is safe but under-hedged.
- **Idle release.** A flat best-bid market with nothing resting or wanted for 120 s is marked done. This covers no fair, no favourite inside the hysteresis band, a refused ladder and pauses. A pinned single game comes back only with `PMUS_RN1_RESELECT=1` (a 60–300 s back-off). The live value was not verified here.
- **Replenishment rule.** Under `RECENTRE=move` a filled level is re-posted at the SAME tick, even when that tick is now above our remaining bids. That matches "reopen as they fill at the same ticks", not "re-open 1 tick below the then-best bid". The `fill` mode implements the latter.
- **Favourite logic.** Favourite identification, hysteresis and no-fair handling, side-pin fail-closed, fractional sizing (0.01 steps, notional floor, partial top-ups) and the fractional average-cost netting were reviewed. No defects were found.

### 14.4 Regression

Acquisition and best-bid test files: 215 passed (211 existing + 4 new: 3 defect tests and the trace). The full suite was run sequentially; see the commit message for the comparison against the 26 known failures.
