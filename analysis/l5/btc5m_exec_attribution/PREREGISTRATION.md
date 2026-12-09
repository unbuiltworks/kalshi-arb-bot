# BTC5m execution attribution: pre-registration (2026-12-09, OFFLINE, before results)

Owner directive: #251 comment 7537638364. No orders, deploys, arming or config changes.

## Data
- Confirmed live orders/fills: exp40 rows (analyzer dev/l5-btc5m-exp40 e0f8d6b1), campaigns
  C1630, C1845, C2105 (2026-12-08). Venue-confirmed fills only.
- Book recorder: PMUS_LADDER_ROWS / PMUS_TRADE_ROWS (read-only logs) for the same 5m markets.
- Identical windows = every 5m window with at least one confirmed fill and recorder coverage.

## Roles
OPEN = first fill in a window; EXTEND = later fill on the same side as existing net inventory;
COMPLETE = fill on the opposite side. Classified from fill order, not the lane label.

## Markouts (diagnostics only, never subtracted from settlement P&L)
Side mid at fill+h minus fill price, h = 1, 5, 15, 30 s, and settlement value minus price.
Censored (dropped) if fill+h >= window expiry. Decomposition per fill:
`value - px - fee = (mid_dec - px) [quoted edge] + (mid_fill - mid_dec) [stale/rest drift]
 + (value - mid_fill) [post-fill]`. Post-fill is split into queue selection
(filled minus unfilled comparable quotes, same elapsed time from placement) and fair-value
error (unfilled quotes' value minus mid). Fees = venue commission (0 maker observed).
Conditions (median splits, pre-decision features only): time left, quote age, BTC/flow move
before placement, spread, our-side L4 depth, queue-ahead estimate.

## Filled vs unfilled
Only features at or before placement; outcome compared as value-minus-price counterfactual.
Cluster bootstrap by window, 95% CI.

## Hybrid on identical windows
repro.py (4dfeecff) `sim` unchanged on a 2 s quote grid built from the recorder (quote-only
STRICT / TOUCH_PROXY / OPT), plus print-based fill bounds with measured latency: quote live from
decision+0.45 s until next decision+0.13 s; rejected if crossed on arrival. STRICT_PRINT =
trade-through or ask at/through our price; TOUCH_PRINT (calibrated rule, 32c0b548) = any print
at or through; OPT_PRINT = touch or bid falls below our price. Latency 0 / measured / 2x.
Fill model validated against the live orders' actual fill outcome before use.

## Decision rule
GO for any arm only if mean settled net > 0 with lower 95% CI > 0 under STRICT_PRINT and
TOUCH_PRINT at measured latency. A code fix is made only if one attribution component is
negative with CI excluding 0 AND a pre-decision feature removes it out-of-sample (first half
-> second half chronological). Otherwise analysis only.
