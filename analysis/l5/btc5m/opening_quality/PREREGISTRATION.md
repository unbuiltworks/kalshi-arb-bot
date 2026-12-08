# Opening-quality filters: pre-registration (written before any filter outcome was computed)

Date 2026-12-08. Offline research only. Completion logic frozen (LIVE_SIM strict, dev/l5-btc5m-completion-opt 4345c4b5).

Universe: the 36 live BTC5m windows of 2026-12-08 (C1630, C1845, C2105; 12 each), every one of which
had exactly one filled OPENING (anchor). Outcome per window = the LIVE_SIM strict per-window net
(SETTLEMENT ARITHMETIC). 31 completed, 5 stranded.

Split: TRAIN = C1630 + C1845 (24 windows), TEST = C2105 (12 windows). Thresholds are chosen on
TRAIN only by maximising train net per window, subject to the train matched count dropping by <= 1.

Fill modelling: a filter can only REMOVE an opening; it never creates a new one. A blocked filled
opening makes that window net 0 (no replacement fill is assumed: touching a later price is not a fill).
This is conservative for the filter only if replacements would be no better than average.

Information set: features use only data available at order creation: the order's book at decision,
signed flow before placement, lane quote age, time in window, and the venue BRTI 1 s series with
buckets ending >= 2 s before creation (receive lag).

Filters (one parameter each, grid fixed here):
- F1 existing FV: edge = P_fv(our side) - price >= e, e in {-0.10,-0.05,0,0.02,0.05}.
- F2 book mid momentum: our-side mid change over the prior 5 s (from shadow-free order book is not
  available per second, so the proxy is signed flow_5s toward our side) >= -k, k in {inf,2000,1000,500,0}.
- F3 fresh book: lane_quote_age_s and tape_age_s <= q, q in {inf,2,1,0.5}.
- F4 raw nowcast: same as F1 with the mean taken from the de-averaged raw index reconstruction
  (R(t) = R(t-60) + 60*(A(t)-A(t-1)), level re-anchored so that mean(R over last 60 s) = A(t)).
  e in the same grid.

Acceptance (all required, on TEST): net per available window strictly above baseline; matched
(completed) pair count >= baseline - 1; and the improvement is not explained by trading less
(report blocked-completed vs blocked-stranded). With 5 strands total (TEST has its own count) any
result is underpowered; a pass is a candidate for shadow logging, not for live use.
