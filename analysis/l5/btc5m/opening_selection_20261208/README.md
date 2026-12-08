# BTC5m opening-fill selection (2026-12-08)

Owner direction: move profitability work to opening-fill selection and adverse-selection
avoidance, with chronological held-out validation. Base: c4565cbc (the lane live at 18:45Z).
Labels: settled/venue-confirmed fills only. Nothing here is realized profit except the
per-window settlement figures already recorded in the forensic README.

## Economics being optimised

One post-only opening bid, then a maker completion at pair cost <= 0.96.
Paired window ~ +0.04/share (~+$0.003-0.005 at the 0.07-0.10 clip);
stranded first leg = -(its price)/share (-$0.025 to -$0.030 observed).
A rule is judged by: pairs lost x margin vs strands avoided x cost, not by fill count.

## Data coverage (what exists)

| Set | Use | Openings | Outcome source | Features available |
|---|---|---|---|---|
| 2026-12-04 campaign (24 windows, 379 maker orders, 194 fills) | TRAIN | every maker fill treated as an opening | proxy: completion at 0.96-px filled if the observed book later touches it before window end | lane STEP (5 s): book bid/ask/sizes, p_up |
| 2026-12-08 14:10Z, 14:35Z, 16:30Z-17:25Z (14 windows, 23 opening orders, 14 filled) | HELD-OUT 1 | actual opening orders, incl. rejected and unfilled | actual session reports (paired / stranded) | STEP + recorder PMUS_TRADE_ROWS (venue trade time, aggressor dir) |
| 2026-12-08 18:45Z campaign (12 windows) | HELD-OUT 2 | see below | session reports | same |

The proxy label agrees with the actual outcome on all 14 held-out-1 filled openings.
BTC index / realised volatility: the STEP log carries the index only inside `late{}`
(last ~40 s of a window); at opening time only `p_up` (index vs strike, sigma) is logged.
No separate BTC spot tape for these windows was found in the repo. Trade-flow features
exist only for 12-08 (the recorder did not run on 12-04), so they could not be trained.
Earlier November BTC5m fills were not found in a form with decision-time book state.

## Rules tried (one-feature thresholds, 28 in total)

Features at decision time: own-side mid move over 10 s / 20 s, book imbalance
(signed to the opening side), model p minus side mid, spread, own-side mid level,
opening limit price. Train results (12-04 fills placed in the first 90 s, n=104,
strand rate 0.19), one-sided Fisher test of strand rate skipped vs kept, uncorrected:

| Rule (skip if) | skipped | strand rate skipped / kept | p |
|---|---|---|---|
| own-side mid < 0.40 | 20 | 0.35 / 0.12 | 0.027 |
| opening price < 0.40 | 26 | 0.27 / 0.17 | 0.19 (all 194 fills: 0.45 / 0.20, p<0.001, fills not independent) |
| spread > 0.015 | 14 | 0.29 / 0.15 | 0.21 |
| 10 s mid move < -0.03 | 31 | 0.19 / 0.15 | 0.41 |
| imbalance < 0 | 46 | 0.20 / 0.15 | 0.42 |
| model p - mid < 0.02 | 39 | 0.13 / 0.21 | 0.90 |

Momentum, imbalance and model-gap rules do not separate strands from pairs on train or
held-out. Only the price level of the opening (cheap side) does, consistently.

## Held-out 1 (12-08, actual outcomes, 14 filled openings, 2 strands)

| Rule | skipped | pairs lost | strands avoided | net change |
|---|---|---|---|---|
| opening price < 0.40 | 4 (1640z 0.35, 1650z 0.28, 1700z 0.37, 1725z 0.35) | 2 (-$0.0060) | 2 (+$0.0541) | **+$0.048 / 12 windows** |
| opening price < 0.45 | 5 | 3 | 2 | +$0.044 |
| opening price < 0.35 | 1 | 1 | 0 | -$0.003 |
| spread > 0.015 | 1 | 0 | 1 | +$0.025 |
| imbalance < -0.2 | 3 | 2 | 1 | +$0.015 |

One-sided Fisher p = 0.066 for the chosen rule on held-out 1 (2 of 2 strands caught,
2 of 12 pairs lost). Multiple-comparison context: 28 rules were scored; the price
threshold 0.40 was the train-best price threshold, chosen before looking at held-out.
This is suggestive, not significant. 1640z is also caught by the existing reject guard.

## Counterfactual not measured

A dropped opening is scored as 0. In practice the controller re-proposes each step and
may open later or on the other (favourite) side; that path is not measurable from logs.

## Implementation

`L5_BTC5M_OPEN_MIN_PRICE` (default OFF; bounded 0.01-0.50) in `src/l5_btc5m_execution.py`,
next to the reject guard: in a window flat on both sides a post-only opening leg priced
below the floor is refused with reason `OPEN_MIN_PRICE_GUARD` (visible in STEP `refused[]`).
It never acts with inventory held, never sends/reprices/crosses, and changes no limit or gate.
Default-off parity: step reports, venue sends and ledgers byte-identical to c4565cbc on the
runaway/maker/maker-then-taker scenarios.
