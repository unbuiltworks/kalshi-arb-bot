# PREREG — BTC5m calibration and executable economics (recorder extension)

Status: **pre-registered before any capture**. Fixed on branch
`dev/l5-btc5m-calib-recorder`. Any change to this document after the first
capture row must be a new dated section. The original text stays, and
results are reported under both versions.

## Data
Source: `<PMUS_WS_ROOT>/calib/btc5m_*.jsonl` (rows: index, clock, strike,
model, settle, depth, trade[public]). Own-order telemetry is excluded and
stays in lane logs. Unit of analysis: one **window** (slug). Inclusion
criteria: a strike row, a settle row with `own_matches = true`, ≥ 95% of
the window's 300 index candles, and depth present at each evaluation point.
A window that fails any of these is excluded **and counted**.

## Fixed model (no tuning on capture data)
p_up = Φ((mean − K)/sd), the formula and constants in
`l5_btc_reference.py` at commit b2130c6: `VOL_INFLATION` 1.25, sigma floor
3.5e-5, linear late variance. The exact late variance is reported as a
second arm, also fixed. Inputs come from the `model` rows.

Evaluation points: seconds_left ∈ {240, 180, 120, 60, 30, 10}. Take the
first model row at or below each point.

## H1 — calibration vs midpoint (chronological)
- Outcome: UP = settle ≥ strike (venue label).
- Compare the model p_up and the book midpoint at the same receipt time,
  using the latest depth row with recv_t ≤ the model row's recv_t.
- Metrics: Brier and log-loss (p clipped to [0.01, 0.99]), with a
  reliability table (10 bins).
- Primary statistic: the per-window mean Brier difference (model −
  midpoint), averaged over the evaluation points, in chronological order.
- Inference: a block bootstrap over windows (10,000 draws), contiguous
  blocks of 12 windows, 95% CI.
- Split: first 60% of included windows (chronological) is
  descriptive-only, last 40% is the test. No refit between the two.

## H2 — executable net economics
At each evaluation point, these fixed policies are evaluated on executable
depth, with `pmus_fees` fees at the commit above:
1. **taker**: buy the side with model edge > fee + 0.02 at the ask,
   walking top-5 depth, size $5 notional.
2. **maker**: post at the best bid on that side, $5. Count a fill only
   if a later public trade prints at or through our price before close.
   Queue position is unknown, so report both "first in queue" and "last
   in queue" bounds (last in queue means traded qty > displayed qty at
   post time).
3. **hold/no action**: the zero baseline.
4. **inventory payoff asymmetry**: for the existing lane inventory state,
   the change in min/max settlement payoff from each action. Report
   descriptively only.

Metric: settled net $ per window. Separate locked-pair value and residual.
No rebates or rewards. Report the mean, a window-level bootstrap CI, and
the worst window.

## Decision rules (fixed)
- Model calibration "better than midpoint" only if the test-split CI of
  the Brier difference lies entirely below 0.
- An executable policy counts as "positive" only if its test-split CI
  lower bound is > 0 under the **last-in-queue / walked-depth** bound.
- Minimum sample: 400 included windows. No look at H1/H2 test-split
  results before that. Interim reports cover data quality only.
- **No loss-chasing**: no new policy, threshold or window filter is
  added after seeing results. Any idea of that kind goes into a new
  PREREG and runs on future windows only.
- Nothing here authorizes trading. Any result goes to the owner via #251.

## Interim report (after the first ~24 closed windows)
Data quality only:
- candle coverage per window and max gap;
- receipt-lag distribution;
- server-clock offset;
- strike/settle verification (`own_matches` rate, and outcome agreement);
- depth rows per window and median inter-update time;
- public-trade count;
- calib bytes/hour against the budget, and refused writes;
- the recorder's own status unchanged (frames_60s, raw tape bytes).
