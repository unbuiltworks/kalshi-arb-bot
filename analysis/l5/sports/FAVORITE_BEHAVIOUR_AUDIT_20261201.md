# Favorite-mode behaviour audit (1 Dec 2026, development only)

Scope: issue #251 owner comments 7323352573, 7323964027, 7324204861 and
7329020930. This is a code audit of the production release
`9c9a1446a6270a343f666d2c4b173e195bde1fcd` (its `src`/`tests` are byte-identical
to `dev/l5-favorite-accumulation` @ `1225de5c6`), plus two default-off
corrections on `dev/l5-favorite-behaviour`. Nothing was deployed. No
production setting, Railway service, release branch, PR or GitHub comment was
touched, and the campaign's SHA, window, $3 stop, $1 cap and maker-only
setting are unchanged. No live probe was made.

Line references `P:` point to production (`9c9a1446a`). Line references `N:`
point to this branch. Both are in `src/pmus_sports_two_sided.py` unless
another file is named.

Production configuration audited: `PMUS_BEST_BID_ACQ=favorite`,
HYST 0.02, CLIP 1, `PMUS_BEST_BID_LEVELS=0`, `PMUS_BEST_BID_PAIR_ADMIT=1`,
pair cap 0.97, residual cap $1, $3 campaign stop, one pinned market.

## Verdicts

| # | Owner requirement | Verdict |
|---|---|---|
| 1 | Replenish after fills, make successive justified buys (including dips and rising prices), refuse when probability falls, track average cost | **PARTIAL / BLOCKED BY CAP.** Re-posting, the dynamic favorite, refusal on a falling fair and the average-cost book are implemented. Successive buys beyond one unpaired contract at a price above 0.50 are blocked by the $1 joint residual cap until a hedge fills. |
| 2 | Rest a lower admissible maker bid when the favored touch fails the fair-edge test | **MISSING in production.** Added default-off as `PMUS_BEST_BID_ACQ_DEPTH=1`. |
| 3 | Rest economical opposite-side hedges proactively while accumulating, with no forced pairing | **PARTIAL.** A hedge rests at the touch only, and only against held inventory with touch + average ≤ 0.97. Nothing rests below the touch and nothing rests before a fill. A below-touch hedge was added default-off as `PMUS_BEST_BID_ACQ_HEDGE_DEPTH=1`. A pre-fill hedge is not implemented: it would be new unpaired exposure under the $1 cap. |
| 4 | Fractional quantities ($0.10/$0.20 increments) | **PARTIAL.** The wire format, fill parsing, the book, the caps and P&L all use Decimal. The best-bid / favorite sizing is whole-contract only, and so is the hedge sizing. No cash/notional order type is used. |
| 5 | Netting of complementary purchases | **IMPLEMENTED.** Pair cash is realized at pairing on an average-cost basis, and the venue net position is checked. One caveat: the split between pair profit and residual is restated when a later fill changes the averages. |

## 1. Replenishment, successive buys, average cost

What the code does on every pass of `_rn1_best_bid` (P:17399):

**Re-post after each fill.**
- A filled order stops being `open`.
- The reconcile loop (P:17480-17503) therefore keeps nothing on that side.
- The planning loop (P:17529) builds a new `want` for the side at the touch.
- It passes through these steps in order:
  - admission (P:17451, `best_bid_admit` P:13496: `net = fair_c - px - fee - AS + 0 >= min_edge`, P:13511);
  - reservation check (`bb_reservation_pending`);
  - pair-cost pre-check (P:17556);
  - `best_bid_qty`, which uses whole contracts and the per-market spend and unpaired caps over filled + resting (P:17380);
  - the clip (P:17563);
  - `rn1_campaign_caps` (P:11548);
  - `place` → `final_gate` (P:10160).
- Covered by the existing test `test_replenishment_after_fills_inside_the_joint_cap` in `tests/test_pmus_best_bid_acquisition.py`.

**Dynamic favorite.**
- `favorite_side` (`src/pmus_directional_alloc.py:142`) runs every pass with hysteresis. The favorite is stored in `mk["acq_fav"]` (P:17615-17647).
- On a reversal, the old favorite's new-exposure bid is cancelled with reason `acquisition:acq_favorite:not_favored`. Covered by the test `test_favourite_reversal_cancels_and_switches`.

**Dips and rising prices.**
- Admission is marginal and price-only: the conservative fair (`fair_for`, alloc:125; for NO it is 1 − hi) against this bid's price. Neither the average cost nor the price trend enters the decision.
- A dip with the fair unchanged makes the touch cheaper, so the bid is admitted. That is averaging down.
- A rising price is admitted while `fair_c − px ≥ 0.02`.
- A falling fair cancels the resting bid (`economic:admission_fails`, P:17498).
- There is no mechanical buying.

**Average cost.**
- `_record_fill` (P:6564) adds each fill to `mk["pos"][side]` and `mk["cost"][side]` in Decimal. The average is `cost/pos` per side over all lots.
- The average is used by:
  - the hedge test, `_bb_pairing` (P:17671): price + held average ≤ 0.97;
  - the pair-cost pre-check and `final_gate` (P:10199);
  - the unpaired cost, `unmatched_usd` (`src/pmus_rn1_replica.py:708`: excess quantity × heavier side's average).
- The average is not used by the acquisition admission.

**Where the cap binds.**
- The cap is `committed()` / `joint_worst()` (`pmus_rn1_replica.py:624/665`): unpaired cost over every fill subset of filled + resting + reserved + uncertain orders.
- At a favorite price above 0.50:
  - one held contract plus one resting contract is more than $1.00, so the second bid is refused (`best_bid_qty` returns 0, giving `bb_market_caps`);
  - the next favorite contract can only follow a hedge fill (pairing).
- At prices ≤ 0.50, two contracts fit; for example 2 × 0.49 = 0.98.
- A resting hedge does not free any room: the subset "favorite fills, hedge does not" still counts.
- **Successive accumulation is therefore one unpaired contract at a time, interleaved with pairing.**

## 2. Candidate generation when the favored touch fails

In production the touch is the only candidate. A refused touch rests nothing:
- the planning loop skips the side on `not join[side]["ok"]` (P:17537);
- the ladder that could place deeper bids is disabled by `LEVELS=0` (P:17466-17471).
- No other path prices a bid below the touch in this mode.

**Correction (default off): `PMUS_BEST_BID_ACQ_DEPTH=1`.**
- Flags are defined at N:2148-2153. `PMUS_BEST_BID_ACQ_DEPTH_MAX_TICKS` defaults to 10.
- It is active only with `PMUS_BEST_BID_ACQ` set, on the single-level path. The hook is at N:17503 and the logic in `_bb_acq_depth` (N:17684).
- When it fires, for the **favored** side only:
  - the touch failed `bb_negative_edge`; or
  - the touch passed admission and only the intl guard refused it, as in the live 0.55 order cancelled at 22:00:10Z.
- What it does:
  - it rests the highest tick price below the touch that passes `best_bid_admit`, within the tick limit and the price band;
  - in the guard case it re-checks the guard at that price;
  - it uses the same clip, caps, `final_gate`, lock, halts and pauses.
- A resting order priced above the current admissible depth price is cancelled with reason `acq_depth:above_admissible` (N:17517).
- The `BEST_BID_QUOTE` log row gains `admission.<side>.depth_from` and `acq.depth`, but only when the flag is on.

**How often it would have fired (SIMULATED counterfactual).** This uses the logged pattern: favored NO touch 0.54-0.58 against a conservative fair of 0.515-0.585, with AS 0.01, minimum edge 0.01, maker fee 0 and tick 0.01.

- The depth price is `floor(fair_c − 0.02)`.
- **Every `bb_negative_edge` refusal in that range would have rested a bid 1-9 ticks below the touch**, at 0.49-0.56. For example, touch 0.58 with fair 0.515 rests at 0.49 (9 ticks); touch 0.57 with fair 0.585 rests at 0.56 (1 tick).
- The full grid comes from `analysis/l5/sports/throughput/favorite_depth_quantify.py --grid`.
- I did not have tonight's raw log rows. The same script counts outcomes per `BEST_BID_QUOTE` row from a saved log: `python3 favorite_depth_quantify.py <log>`.
- Guard-only refusals cannot be priced from the row, because the row does not include the intl mid.
- **Resting is not filling.** Measured pregame fill rates: 1 tick back 0.65/h; 2-3 ticks back 0 in 5.84 h (`ACQUISITION_REWARD_ECONOMICS_20261130.md`). Most of these bids would rest unfilled unless the price moves to them.

## 3. Proactive opposite-side hedge

**Production.**
- The unfavored side is bid only as a pairing bid:
  - `PAIR_ADMIT` overrides the fair and guard refusals only when `_bb_pairing` is true (P:17453);
  - `_bb_acquisition` turns an admitted refused side into a pairing bid (P:17615).
- It requires held unpaired inventory (`_bb_unpaired` ≥ 1, P:17665) and **touch** + held average ≤ 0.97.
- It is sized to the unpaired contracts (P:17561) and planned first.
- So a hedge does rest while you accumulate, but only at the touch and only once the favorite has moved enough. If the unfavored touch + average > 0.97, nothing rests (`bb_pair_cap` / acquisition refusal); this is the case in the test `test_hedge_needs_pair_economics`.
- A hedge that rests **before** any favorite fill is **not implemented**.

**Correction (default off): `PMUS_BEST_BID_ACQ_HEDGE_DEPTH=1`.**
- It needs `PAIR_ADMIT=1`. Code at N:17700-17730.
- When the touch is too expensive, the hedge rests at the highest price within the tick limit where price + max(held average, the favored side's resting bid) ≤ 0.97. That is the same pair-cost partner set `final_gate` applies.
- It is sized to the unpaired whole contracts and logged as `bb_pairing_depth`.

**Joint-exposure effect.**
- The hedge is never larger than the held unpaired quantity, so in every fill subset it can only reduce |YES − NO|. The joint worst-case unpaired cost therefore never rises.
- Its cost does count in spend. At a price ≤ 0.97 − average it never exceeds the completion reserve that `committed()` already charges, so per-market spend does not rise either.
- It frees cap room only once it **fills**. While it merely rests, the "favorite fills, hedge does not" subset still binds.
- A pre-fill hedge was not built. Before any fill it would be new exposure on the unfavored side: up to $0.45-0.50 of the $1 cap, which halves favorite room. It would amount to symmetric Route B quoting.

**How the caps bind together (verified in tests).**
- The $1 cap allows one favorite contract above 0.50.
- The 0.97 pair cap with a resting hedge `h` limits a new favorite bid `f` to `f + h ≤ 0.97`. With the hedge at 0.97 − average, further favorite buys are possible only at ≤ the current average: averaging down only, never adding on a rise.
- With the touch hedge in a 1c-spread book, `f + h ≈ 0.99`, so the favorite replenishment is refused (`bb_pair_cap`).
- The hedge wins because pairing sides are planned first (P:17529).

## 4. Fractional quantities

**Supported end-to-end in these places:**
- Order body: `"quantity": float(q)` (`src/l5_order_body.py:147,159`), used through `pmus_micro_executor._body` (:308). The preview echoes our `qty` as a string in `PMUS_MICRO_PREVIEW` (:384).
- Market metadata: `minimumTradeQty` is read into `spec["min_qty"]` (P:4561, value 0.01 on the US venue per the comment at P:1977).
- Live evidence: order `E1DTT0FG15P7` NO 0.40 × 0.42 (and 0.89 lots), 30 Nov 04:03Z (P:1977). Historical fills of 6.8 contracts (`BRAIN_COUNTERFACTUAL_20261130.md:38`, `ACQUISITION_REWARD_ECONOMICS_20261130.md:67`).
- Fill parsing: `authoritative_fill` (micro:324) and `_FILLED_KEYS` (P:6908: `cumQuantity`, `cumQuantityDecimal`, …) read Decimal values.
- Book (`_record_fill`), caps (`committed`, `joint_worst`, `unmatched_usd`), reservations (`reserved_orders`, Decimal `qty`) and pilot P&L are all in Decimal.
- The reconciliation check `|venue net| == |YES − NO|` (`pmus_pilot_pnl.py:230`) is Decimal with a tolerance.

**Not supported in this mode:**
- `best_bid_qty` uses whole contracts: `mq = max(1, ceil(min_qty))`, quantity floored (P:17385-17390).
- `PMUS_BEST_BID_ACQ_CLIP` is parsed with `int()` (P:2129). **Setting it to `0.2` would raise `ValueError` at import and stop the process.**
- `_bb_unpaired` floors to whole contracts (P:17669). A fractional residual below 1 contract is never hedged by the pairing rule, and 1.42 unpaired is hedged as 1.
- `rn1_campaign_caps` sizes down by whole contracts.
- `PMUS_RN1_WHOLE_QTY` (P:1985) affects only the directional ladder (P:11444-11452).
- No cash/notional order is used. `cashOrderQty` is read only in the RFQ/combo study code (`pmus_combo_maker.py:174`, `pmus_sports_combo_study.py:374`).

**Implication:** a $0.10/$0.20 dollar-cost-averaging step would need a fractional clip and fractional `_bb_unpaired`. Under the $1 cap, room left after one 0.55 contract is $0.45, which is about 0.8 contracts. Not implemented here.

## 5. Netting

- The book keeps gross per-side quantity and cost; it never subtracts on pairing.
- `pmus_pilot_pnl.market_result` (`:185`) works on that cash basis:
  - matched = min(YES, NO);
  - `pair_edge = matched × (1 − avgYES − avgNO)`;
  - `realized_pair_cash = pair_edge − fees` (`:223`), realized at pairing (module doc `:35`).
- The residual carries its side's **average** cost.
- An unresolved market whose venue net ≠ |YES − NO| is marked `position_unconfirmed` and fails closed.
- The dollar-cost-averaging logic is consistent with this, since the hedge test and the caps use the same averages.
- **Caveat** (shown in the test `test_pair_cash_is_realized_at_pairing_on_average_cost`): YES 0.55 + NO 0.40 realizes 0.05. A later YES at 0.45 restates the pair cash to 0.10 and the residual cost to 0.50. The total is unchanged, but "realized" pair cash can move after the fact.

## Changes on this branch (all default off)

| Flag | Default | Effect |
|---|---|---|
| `PMUS_BEST_BID_ACQ_DEPTH` | 0 | favored side: highest admissible bid below a refused touch |
| `PMUS_BEST_BID_ACQ_HEDGE_DEPTH` | 0 | unfavored side: below-touch pairing hedge inside the pair cap |
| `PMUS_BEST_BID_ACQ_DEPTH_MAX_TICKS` | 10 | depth limit for both |

**Files:**
- `src/pmus_sports_two_sided.py`: the flags, `_bb_acq_depth`, and four hooks in `_rn1_best_bid`. With the flags off, `depth` is `{}` and every touched expression reduces to the old one.
- `tests/test_pmus_best_bid_acq_depth.py`: 17 tests.
  - defaults and flags-off never reach the depth path;
  - edge-refused touch rests one tick below;
  - the live NO pattern (0.54 → 0.49);
  - the tick limit;
  - a falling fair cancels and re-prices, then refuses;
  - a guard-only refusal rests where the guard passes;
  - depth replenishment inside the $1 cap;
  - below-touch hedge at 0.45 (0.45 + 0.52 = 0.97) that then pairs;
  - the hedge needs `PAIR_ADMIT` and held inventory;
  - the hedge prices against the resting favorite bid;
  - the $1 joint stress over 5 seeds with both flags on;
  - netting / average-cost accounting.
- `analysis/l5/sports/throughput/favorite_depth_quantify.py`: offline counterfactual counter.

**Not done:**
- The replay model (`pmus_directional_backtest.py`) does not mirror the depth flags, so there is no SIMULATED economics for them.
- A resting depth bid keeps its queue place and is not raised when the admissible price rises. That matches existing single-level behaviour.

## Regression

The baseline is `git archive 9c9a1446a src tests`, extracted the same day.

- **Flag-off harness, 4 configurations:** byte-identical (68,805 / 101,625 / 63,238 / 77,634 bytes).
- **Route B harness** (`AB_STRESS_ROUTE_B=1 flags_on_runtime.py`): exit 0 in both trees; order/cancel/fill stream identical (7,870 bytes); stdout identical.
- **Targeted tests:** depth 17/17; acquisition, best-bid and pair-admit tests 98/98.
- **Full suite** (sequential, same worktree with the change stashed = `9c9a1446a` src/tests): baseline 26 failed / 8,014 passed; this branch 26 failed / 8,031 passed (+17 new). The failing set is identical (spread_scanner, orderbook asyncio, spring readiness/deploy watch, shutdown liveness: environment-only failures, none in the touched code).
