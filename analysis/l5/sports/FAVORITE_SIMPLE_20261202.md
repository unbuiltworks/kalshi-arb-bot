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
