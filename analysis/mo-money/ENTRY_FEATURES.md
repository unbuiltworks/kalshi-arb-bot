# What distinguished profitable from losing windows, using only entry-time information

Data: mo-money's BTC 5m windows on Dec 4, Dec 30 and Dec 31 2026 (701 active windows), entry = his
first fill in the window, joined to PMData L2 (book at the fill) and Chainlink BTCUSD streams
(reference price at window open, at entry, 60 s before entry, and at the previous window's open).
Script `scripts/entry_features.py`, per-window features `data/entry_features_windows.csv`.

## The one finding that holds on every day

Classify each entry by the Chainlink move since window open at the moment of the first fill:

| Entry class | n | Win rate | Mean P&L / window | Dec 4 | Dec 30 | Dec 31 |
|---|---:|---:|---:|---:|---:|---:|
| Quiet: BTC moved < 3 bps since open | 250 | 55% | +$24 | +$3,967 | −$2,820 | +$4,804 |
| Chasing: moved ≥ 3 bps **toward** his first side | 255 | 63% | −$20 | −$2,524 | −$2,411 | −$154 |
| Against: moved ≥ 3 bps **away** from his first side | 196 | 30% | +$20 | +$110 | −$1,904 | +$5,720 |

* **Chasing an already-moved favorite is the losing entry on all three days**, despite the highest
  win rate. It wins small (the favorite is already expensive, median first price 0.62+) and loses
  large when the move reverses before the hedge. Removing those entries takes the three-day total
  from +$4,787 to +$9,876.
* **Quiet entries are the core of the edge**: 36% of windows, 124% of the profit. They are made before
  the window has direction, at prices near 0.40–0.55, which is where his cheap-pair economics work.
* **Against-the-move entries** are the contrarian cheap-side buys (first price < 0.40). They lose 70%
  of the time but pay ~$1 when right; they carried Dec 31 and cost on Dec 30. Regime-dependent.

The same split by win rate alone is misleading: favorite-first entries win 62% vs 35% but average
−$8 vs +$29 per window. Win rate is the wrong target for this strategy; P&L per window is what moves.

## Other entry-time features

| Feature | Effect |
|---|---|
| Time of first fill | ≤ 15 s: +$36/window; 120–200 s: −$11 and 31% win rate. Late entries are chases. |
| First price | 0.30–0.40: +$76/window (cheap contrarian, 44% win); 0.50–0.70: −$15 to −$24 (the chase band); ≥ 0.70: +$25 (84% first-leg correct). |
| Realized vol, prior 60 s | Higher vol raises win rate (42% → 64%) but not P&L (+$19 → +$5): volatile windows are where hedges complete, quiet ones where residuals pay. |
| Hour (UTC) | 07–15Z: +$45 to +$57/window; 15–23Z: −$30 to −$37. Consistent with the Dec 4 / Dec 30 ledgers but only three days. |
| Previous window move | Weak. |

A leave-one-day-out logistic fit on these features predicts win/loss with AUC 0.51–0.66 and does not
rank P&L better than the fixed quiet/chase split. There is no hidden signal here beyond "do not
chase".

## Implication for the replica and the micro probe

Add one entry gate to the favorite-side rule: **no new favorite-side entry when |Chainlink move since
window open| ≥ 3 bps toward that side.** Everything else in the measured rule set stays. In the
replay simulator this is a `fav_edge`-style gate on the reference price rather than on the book mid;
it should be tested on the same three days before being trusted, and it is the first thing the
micro probe should log (reference move at every send).
