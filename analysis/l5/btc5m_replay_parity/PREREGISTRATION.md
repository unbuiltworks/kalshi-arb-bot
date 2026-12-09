# BTC5m replay/live parity: pre-registration (2026-12-09, OFFLINE, written before any parity result)

Owner directive: #251 comment 7537831469. No orders, deploys, arming, limit or Railway-variable changes.
Read-only Railway `get-logs` only. Aggregates committed; raw logs stay out of the public repo.

## Data
- Live: exp40 analyzer rows (e0f8d6b1): 106 lane orders (67 venue-FILLED, 22 CANCELED, 17 REJECTED) + 51 shadows,
  36 windows with a fill, C1630/C1845/C2105 on 2026-12-08.
- Tape A ("original"): the recorder dumps used by exec-attribution 7a50da2f.
- Tape B ("repaired"): A merged with a fresh, filter-by-tag, un-truncated re-pull of recorder
  71b6ea99 PMUS_TRADE_ROWS / PMUS_LADDER_ROWS for 16:29-17:37, 18:44-19:48, 21:04-22:07 (each pull < 500 lines).

## Missingness (per window)
Emission gaps (log lines missing), emissions at the trade cap (200) / ladder cap (40), and seconds of the
window with no retained trade/ladder row coverage because of a cap or a missing emission.

## Parity levels and tolerance (fixed now)
L1 order-level fill rule, on the 89 acked live orders, interval [create, create+lifetime] (+0.5 s after a fill):
  PASS iff recall >= 0.90 AND false-fill rate (pred fill | venue not filled) <= 0.10.
L2 window-level replay of the LIVE ORDERS (live decisions, prices, sizes; fills from the L1 rule; settlement exact):
  PASS iff |sum replay - sum live| <= $0.010 over 36 windows AND >= 32/36 windows within $0.002.
L3 controller-level replay (repro.py LIVE_SIM_APPROX, the approximation used for +0.030):
  PASS iff per-share mean within 0.010 of live per-share (-0.011) AND the opening (side, +-1 tick price,
  +-5 s time) matches the live opening in >= 30/36 windows.
Strategy comparison (step 6) runs only if L1, L2 and L3 all pass under the same fill rule. Otherwise STOP,
list missing evidence, and write a recorder correction.

## Divergence attribution (L3)
Sequentially swap replay ingredients for the live ones and record the per-share change: tape A->B (missing
prints), opening order set (replay-generated -> live decisions), fill rule, latency, step cadence (2 s grid ->
live step times), price grid (tape bid -> live price), sample weighting.

## -0.006 vs -0.011 audit
Recompute both from the same 67 fills: per-fill mean (value-px), share-weighted mean, window-weighted
mean of window P&L / first-fill qty, and the totals; report the identity linking them.

## Wording
Queue-selection results are evidence of adverse fills; they do not show that queue position is causal.
