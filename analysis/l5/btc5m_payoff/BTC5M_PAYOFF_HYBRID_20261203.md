# BTC5m dynamic payoff hybrid: replay verdict (2026-12-03)

**Verdict: no configuration has positive economics, so there is no live
candidate.** On the unseen 17–20 Nov period (1,092 windows) every
configuration loses money, and every 95% CI lies entirely below zero. The
best result is −0.66 ¢/window, under the optimistic maker-fill rule. The
payoff machinery locks pairs (+$6–9 of pair cash), but directional and
residual losses of −$14 to −$17 exceed it at every setting.

All figures are SIMULATED from top-of-book public quotes. Nothing filled,
and nothing is realized.

## Setup
* **Harness:** `sim_btc5m_payoff.py`. Results are in `result.json`.
* **Payoff module:** `src/pmus_l5_payoff.py` from
  `claude/l5-dynamic-inventory-payoff-bh8snk`, which includes 0d733b9
  (`taker_complete`), `best_bid` and `retain`.
* **Data:** from `release/l5-btc5m-campaign-20261121j` @ 82fef206a, the
  deployed BTC5m release.
  * **TRAIN:** `btc5m_aligned_20261112`. 187 windows (11-11/12) with
    recorded outcomes.
  * **TEST (unseen):** `recorder_2s_quotes_rest_20261117_20261120` plus the
    late-quotes file. 1,092 windows. Outcomes are derived exactly as in
    `late_favourite_recorder_study.py`; one window had no outcome and was
    excluded.
* **Pre-registered pick:** the adverse-selection haircut is chosen by the
  best TRAIN net of D. The pick was **5¢**, which matches the measured
  4.9¢ in `WHY_IT_CANNOT_WORK_HERE.md`.
* **Data limits:** the recordings have no depth, no sizes and no trade tape.
  * A maker fill needs a trade-through (ask ≤ bid − 1 tick). Fill at the
    touch is a separate variant.
  * Taker depth is assumed to be one clip, with a half-clip stress.
  * Placement and cancel latency are each one ~2 s sample; taker latency is
    0, 1, 2 or 5 samples.
  * Fees are 0.095·C·p(1−p), with venue cent rounding and a ceil stress.
  * The request budget is 50 submissions per window.
  * Campaign caps: $0.05 clip, $0.30 per side, $0.10 unmatched, $0.20 per
    window. These are scaled only in the replay size study.
  * No rewards or rebates are counted, because none exist for these
    markets.
* **A** approximates the archived straddle/complement shape (bids 4¢ under
  mid, maker complement at the 0.96 pair cost). It is NOT the deployed
  `decide()`.

## TEST (unseen) results

| config | net $ | ¢/window [95% CI] | traded windows | % traded windows locked at end | locked pair $ | directional $ | residual loss $ | failed sequences | lock cycles (windows with 2+) | contracts per traded window | capital $·h | worst window |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A straddle | −17.24 | −1.58 [−1.96, −1.20] | 1089 | 55.9 | +13.21 | −30.45 | −34.60 | 456 | 666 (20) | 0.31 | 9.00 | −0.137 |
| B payoff maker | −8.19 | −0.75 [−0.99, −0.52] | 492 | 36.8 | +5.97 | −14.16 | −17.08 | 347 | 191 (3) | 0.28 | 1.83 | −0.144 |
| C taker now | −8.03 | −0.73 [−0.96, −0.51] | 492 | 43.1 | +7.42 | −15.44 | −16.53 | 340 | 230 (6) | 0.29 | 1.87 | −0.135 |
| D adaptive | −7.91 | −0.73 [−0.95, −0.50] | 492 | 41.7 | +7.75 | −15.66 | −16.78 | 343 | 227 (7) | 0.30 | 1.87 | −0.135 |
| E (C, no 0.96 cap, ≥1¢ lock) | −7.75 | −0.71 [−0.93, −0.49] | 492 | 44.5 | +6.48 | −14.24 | −15.33 | 327 | 234 (9) | 0.29 | 1.98 | −0.135 |
| E (D, no 0.96 cap, ≥1¢ lock) | −7.83 | −0.72 [−0.94, −0.50] | 492 | 43.5 | +6.69 | −14.51 | −15.59 | 328 | 229 (7) | 0.29 | 1.97 | −0.135 |

## Sensitivity (D, unseen)

| variant | ¢/window |
|---|---|
| ceil-rounded fees | −0.80 |
| taker latency 0 samples | −0.74 |
| taker latency 2 samples | −0.68 |
| taker latency 5 samples | −0.72 |
| half taker depth | −0.77 |
| maker fill at the touch (optimistic queue) | −0.66 |
| $0.25 clip | −3.64 |
| $1 clip | −14.26 |
| $5 clip | −72.85 |

Losses scale roughly linearly with size. No variant is positive. The TRAIN
period is also negative for all 21 configurations.

## Why
* **Maker fills are adverse.** A queue-conservative maker fill happens only
  when the price moves through the bid. The filled leg is systematically
  the one that is losing, which is the measured 4.9¢ adverse selection. In
  70% of traded windows the opposite leg never becomes lockable at a
  fee-safe price before expiry.
* **Taker completion only partly helps.**
  * It raises locked pair cash: from +5.97 (B) to +7.42 (C) and +7.75 (D).
  * It lowers failed sequences from 347 to 327–343.
  * Completion is only possible where the opposite ask allows a lock,
    which is the minority of windows.
* **The fixed cap is not the constraint.** Replacing the 0.96 cap with a
  fee-adjusted ≥1¢ guaranteed lock (E) improves net by only about $0.2.
* **Repeated cycles exist but are rare:** 3–20 of 1,092 windows had two or
  more locks.
* **This is the same failure mode as the rejected strategies:**
  favourite/maker accumulation, the deep straddle, and forced completion.
  The payoff module improves inventory management, but it cannot overcome
  BTC5m maker adverse selection with a 1¢ spread.

## Not done / limits
* No authenticated depth or trade tape exists for BTC5m. Queue position is
  bounded by the trade-through and touch variants, not modelled.
* A is an approximation of the controller, not the deployed `decide()`.
* No live candidate is proposed. A credible case would need a new entry
  signal with demonstrated out-of-sample edge greater than about 5¢ of
  adverse selection. That is outside this work.
