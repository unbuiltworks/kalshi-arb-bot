# Strict five-contract opening refusals, campaign btc5m-p5x6-20261217-1500z

This note is evidence for the existing progressive-opening study. It sits on branch
`dev/l5-btc5m-adaptive-open-size`, and `dev/l5-btc5m-opening-increments-study` is not modified.
It records refusals only. Nothing here is a profit claim, and it is not settled evidence.

Configuration: deployed `d42b1a577aa76121cfc588191d8996a5353b5cf6`, stage 5, `L5_BTC5M_OPEN_QTY=5`,
`L5_BTC5M_OPEN_QTY_STRICT=ON`. Limits: unmatched $3.00, window loss $3.00, per side $4.00, exposure $7.50.

The step logs show `winwin_dyn.size_aware = {intended_open_qty 5, open_threshold 5, strict true,
refused {bound: [...], requested 5.00}}`, with `base.why = OPEN_QTY_LIMITS_NOT_CONFIGURED` and the
action `HOLD`.

## Observed refusal spans (from the step logs the coordinator relayed)

| Span (UTC) | UP bid range | Refusing bounds | Outcome |
|---|---|---|---|
| 15:00:50-15:04:15 | 0.29-0.98 | UNMATCHED, WINDOW_LOSS (PER_SIDE at extremes) | HOLD, no opening in window 1 |
| 15:05:10-15:06:23 | 0.11-0.31 | UNMATCHED, WINDOW_LOSS (PER_SIDE at <= ~0.15) | HOLD |
| 15:10:05-15:10:11 | 0.73-0.78 | UNMATCHED, WINDOW_LOSS | HOLD |
| 15:10:35 | 0.59 / DOWN 0.32 | none | full 5-lot opened and paired (pair 0.91) |

The mechanism: if only the dearer leg fills, the worst case is 5 x p_dear (plus fee). That exceeds
$3 unmatched and $3 window loss once p_dear > ~0.60, and exceeds $4 per side once p_dear > ~0.80.
A strict opening is therefore eligible only while both proposer prices are <= ~0.60, i.e. a
near-even market.

## Offline reproduction (proposer prices, stage-5 limits, `propose_set`)

These come from `tests/test_l5_btc5m_adaptive_open_size.py`. The proposer quotes UP at bid - 0.04
and DOWN at the pair target.

| UP bid | Quotes UP/DOWN | Strict 5 | Bounds | Largest admissible q (0.01 grid) |
|---|---|---|---|---|
| 0.11 | 0.07 / 0.83 | refused | PER_SIDE, UNMATCHED, WINDOW_LOSS | 3.61 |
| 0.29 | 0.25 / 0.65 | refused | UNMATCHED, WINDOW_LOSS | 4.61 |
| 0.31 | 0.27 / 0.63 | refused | UNMATCHED, WINDOW_LOSS | 4.76 |
| 0.59 | 0.55 / 0.35 | **opens 5.00** | - | 5.00 (unchanged) |
| 0.65 | 0.61 / 0.29 | refused | UNMATCHED, WINDOW_LOSS | 4.91 |
| 0.73 | 0.69 / 0.21 | refused | UNMATCHED, WINDOW_LOSS | 4.34 |
| 0.78 | 0.74 / 0.16 | refused | UNMATCHED, WINDOW_LOSS | 4.05 |
| 0.85 | 0.81 / 0.09 | refused | PER_SIDE, UNMATCHED, WINDOW_LOSS | 3.70 |
| 0.95 | 0.91 / - | no two-sided quote (economic) | NO_TWO_SIDED_QUOTE | not downsized |

Reading: every quantity-bound refusal had an admissible opening between 3.6 and 4.9 contracts, at the
same prices and under the same limits. The strict rule turned these into whole windows with no
inventory. This is evidence of how often the opening is available. It says nothing about the
economics of smaller openings: no fills or settlements are implied.
