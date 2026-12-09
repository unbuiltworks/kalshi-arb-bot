# Price-restricted openings — pre-registration (written and committed BEFORE any arm result was computed)

OFFLINE research. No controller change, no deploy, no arming. Aggregates only (no order ids, no wallet addresses).

## Objective (owner, 2026-12-09)
Primary metric: **net P&L per AVAILABLE window/market** (removed openings count as 0, the window stays in the denominator).
Not pairing frequency. One stranded loss ~ 8.3 profitable pairs; an arm may sacrifice many profitable pairs if net improves.

## Arms (restrict OPENINGS only; completions never restricted)
- A: unrestricted (existing behaviour).
- B: open only if opening price in 41–60 c.  C: 41–70 c.  D: 41–80 c.
- E: price-aware sizing. Weight w_b per 10c bucket (buckets of price_buckets.py) estimated on TRAIN only:
  w_b = clip(L_ref / L_b, 0, 1), L_b = train stranded loss per opened $ in bucket b (unpaired episodes' losses / opening cost),
  ref = 41–60 bucket; buckets with < 30 train episodes get w = 0.5. Opening size scaled by w_b
  (reference tapes and our BTC5m: P&L scaled linearly = FIRST-ORDER; sports: quote qty scaled in the re-simulation, floor 1 contract).
- F: E plus trend confirmation: no opening on a side whose own price moved against it (fell) over the prior N s.
  N chosen on TRAIN from {15, 30, 60} s by net per available window. Price source: reference tapes = pooled public-fill pseudo-tape
  (Up-equivalent); our BTC5m = recorder mid change (dmid features); sports = recorded book mid.

## Data and splits
- BTC5m reference traders (bosona, plypm0, almach, momoney): episode = (trader, market); chronological 70/30 per trader.
  Counterfactual = episode-level removal / scaling (FIRST-ORDER: assumes the rest of the trader's book is unaffected).
- BTC5m ours: 36 LIVE windows (campaigns C1630/C1845/C2105), per-window net from the completion-opt LIVE_SIM replay
  (35/35 live parity). Chronological split: first 70 % of windows train. FIRST-ORDER (a blocked opening = window not traded).
- Sports: recorded PMUS books, 21 Nov = train, 28 Nov = untouched holdout. src/sports_winwin_maker configs B and C
  RE-SIMULATED with an opening filter inside the decision loop (path-dependent); existing production controller
  (pmus_directional_backtest LIVE_POL) evaluated first-order on its fills (too few fills to re-simulate meaningfully).
  Sports config names B/C (controller) are distinct from arm names; arms are written arm_B etc.

## Inference
- Metrics with 95 % bootstrap CIs (2000 resamples of windows/markets): net per available window, stranded losses,
  winning unpaired P&L, sacrificed profitable pairs, capital-seconds, 60 s markout of opened side, fill frequency.
- Test per (venue/trader, arm) on HOLDOUT only: delta net/window vs A, one-sided bootstrap p (delta <= 0).
  Holm across all arms x venues. Also a placebo: random removal of the same number of openings (1000 draws);
  report the percentile of the arm's delta among placebo deltas.
- Power: report MDE = 2.8 x bootstrap SE of the holdout delta (80 % power, alpha 0.05 two-sided).
- Decision rule: an arm "robustly wins" only if, on holdout, Holm-adjusted p < 0.05 AND placebo percentile >= 95
  AND it wins in our own venue data (BTC5m ours or sports), not only in reference tapes. Otherwise: no controller change.
