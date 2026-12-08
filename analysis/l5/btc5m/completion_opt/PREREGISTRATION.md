# BTC5m completion-policy comparison: pre-registration (2026-12-08)

Written and committed **before** any policy result was computed. OFFLINE research only: nothing is deployed, armed or approved.

## Data
- Lane logs (`L5_BTC5M_STEP`, `SESSION_REPORT`, `MIDWINDOW_SETTLEMENT`) and recorder tape (`PMUS_LADDER_ROWS`, `PMUS_TRADE_ROWS`) for the three 2026-12-08 campaigns (16:30Z, 18:45Z, 21:05Z; 36 windows), joined by the exp40 analyzer (`dev/l5-btc5m-exp40` e0f8d6b1).
- Earlier days: lane logs exist, but no ladder/trade tape was found for them, so they cannot be replayed against a book. They are excluded, not imputed.
- Split (chronological): **train** = C1630 + C1845 (24 windows); **test** = C2105 (12 windows).

## What the live lane actually does (from STEP logs, read before results)
Completion is `UNIFIED_MAKER_VIA_LEG` / `RESTS_AT_CAP`: a post-only buy of the opposite side at `cap_price = 0.96 - held_avg`, usually below the book bid, placed on the next step (~5 s cadence). The PAYOFF_AWARE_BOUNDED taker cross never fired (`OFFER_ABOVE_CEILING` or `CROSS_DISABLED` on every step). So the live policy is already a patient maker at the 0.96 cap until the window ends.

## Execution model (fixed)
- Anchor: the first venue-confirmed opening fill in each window (side s, price a, qty q, time t0). The completion order is placed at the live completion's actual create time, else t0 + the median observed delay.
- Decision cadence: the lane's measured step interval (median 5.13 s).
- Latency (decision to ack): measured `|step log - venue create|`, **optimistic 0.052 s (median), strict 1.59 s (max observed)**.
- **Maker fill, strict**: a print strictly through our price on the completing side, or prints at our price whose cumulative size exceeds the displayed size at our price at placement (the ESTIMATED queue ahead). If our price is not among the 4 displayed rungs, the queue ahead is unknown and only a trade-through fills. A touched price alone never fills.
- **Maker fill, optimistic**: any print at or through our price, or the completing side's ask at or below our price.
- **Taker**: decide on the book as of decision time with limit = that ask (slippage 0, as live). Execute on the book as of decision + latency, walking displayed depth up to the limit; if the offer has moved above the limit or depth is short, the attempt is MISSED and may retry on the next step. Fee `0.095 * p * (1 - p)` per share (the lane's `taker_fee_coef`); maker fee 0. Taker notional cap $0.20 (live MAX_USD).
- Orders are cancelled at close - 5 s. An uncompleted anchor settles as residual: `q * (payoff - a)`. A completed one: `q * (1 - a - c) - fee`.
- Window 21:35Z, whose second *opening* filled on the opposite side before any completion order existed, is held at its actual result in every policy (no completion policy controls it).

## Policies (fixed list; no additions after results)
1. `LIVE_ACTUAL`: the actual executed result. `LIVE_SIM`: maker at the 0.96 cap to the end, replayed (parity check).
2. `PATIENT_094`, `PATIENT_095`: maker at a cheaper cap to the end. `PATIENT_094_FLOOR60`: cap 0.94, moved to the 0.96 cap 60 s after t0.
3. `ADAPT_T{3,5,10,15,20}_TAKER`: 0.96 maker; T s after t0, if unfilled, take the ask whenever the all-in pair (a + ask + fee) is <= 1.00, checked each step, maker kept resting meanwhile. `ADAPT_T{...}_REPRICE`: at T, move the maker to the 0.98 cap.
4. `INV_AWARE`: 0.96 maker; at each step take the ask if the all-in pair is <= 0.96 with > 150 s left, <= 0.99 with 60-150 s left, <= 1.02 with < 60 s left (a bounded settlement floor of -0.02 q).

## Metrics
Per window and per fill: settled net (settlement arithmetic), matched/residual split, completion rate, worst window, window-clustered bootstrap 95% CI (10,000 resamples) of the mean per-window delta vs `LIVE_SIM`, under strict and optimistic bounds.

## Decision rule (fixed)
- Parity gate: `LIVE_SIM` (strict) must reproduce the live completed/not-completed outcome in >= 80% of anchors; otherwise no candidate is promoted.
- Selection on train only: the policy with the highest mean strict Δ vs `LIVE_SIM` per window.
- **Robust** only if all hold: (a) its test mean Δ > 0 under strict and under optimistic fills; (b) the 36-window strict Δ bootstrap 95% CI lower bound > 0; (c) its strict worst window is no worse than `LIVE_SIM`'s strict worst window; (d) the strict completion rate is >= `LIVE_SIM`'s.
- If robust: implement default-off on this branch. Otherwise commit the analysis only. Nothing here enables anything.
