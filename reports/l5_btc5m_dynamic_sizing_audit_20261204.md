# BTC5m dynamic sizing audit — campaigns 1505z and 1800z (2026-12-04)

**Status:** read-only audit. Nothing deployed, armed or restarted, and no
capital or limit changed. All figures are counterfactuals on recorded
fills and books. **Nothing here is realized.**

**Tool:** `scripts/l5_btc5m_sizing_audit.py`
(`missed` subcommand for unplaced sides).

**Data:**
- 23 of 24 windows per campaign reproduce the settled result from their
  fills. Missing STEP fills were completed from the venue SESSION_REPORT.
- Settled values come from the campaign metrics JSON, which carries the
  venue restatements.

## Question

Could different order quantities on either side, at any stage, have
improved the **whole position**? The stages tested were initial entry,
same-side accumulation, averaging down, opposite-side accumulation,
completion and replenishment. Every test uses executable prices, displayed
depth, fees and the live caps:
- side $0.30
- unmatched $0.10
- window worst-case loss $0.20
- aggregate $0.55

## Method

Each fill is assigned the role it played in the inventory before it:

| Role | Definition |
|---|---|
| ENTRY | inventory was flat |
| SAME_SIDE | adds to the side already ≥ the other, at or above its average cost |
| AVG_DOWN | adds to that side below its average cost |
| COMPLETION | the part of a lighter-side add that closes the gap |
| OPPOSITE | the part of a lighter-side add that goes beyond the gap |
| REPLENISH | cross-cut tag: placed ≤ 10 s after a same-side fill |

Each role's fills are then scaled by k, in time order, on the
counterfactual inventory, clipped to the caps. The rules:
- k > 1 is allowed only for orders that filled in full, and is capped at
  0.75 × displayed depth.
- COMPLETION is **coupled**: it scales with the counterfactual gap, because
  the controller sizes completion to the gap.

## Realized edge by role

Each cell is settle edge / edge vs mid at the fill.

| Role | 1505z | 1800z |
|---|---|---|
| ENTRY | −0.120 / −0.038 | −0.192 / −0.003 |
| SAME_SIDE | −0.056 | −0.029 |
| AVG_DOWN | −0.047 | +0.076 |
| COMPLETION | +0.177 | −0.021 |
| OPPOSITE | +0.070 | +0.116 |
| REPLENISH | +0.069 | +0.053 |

Only OPPOSITE and REPLENISH are positive in both campaigns. They are small
in quantity, and both are already sized by WIN_WIN / TRAJECTORY.

## Alternative quantities (coupled, 23 windows per campaign)

| Change | Settled | Worst case | Per-window consistency |
|---|---|---|---|
| SAME_SIDE ×0 | Δ ≈ 0 | +0.060 / +0.045 | settled worse in 10/14 and 13/19 windows |
| REPLENISH ×1.5–2 | + | worse | about 50/50 by window |
| COMPLETION ×2 | + | worse in 15/19 and 15/22 windows | better in only 6/19 windows (1505z) |
| ENTRY ×0 … ×3 | sign differs by campaign | — | see the winners/losers report |

The SAME_SIDE ×0 fills are trajectory adds made from locked positions.

## Missed (unplaced) opportunities, priced as maker at own bid

| Refusal | → role | Counterfactual | Windows positive |
|---|---|---|---|
| HEAVY_SIDE_BELOW_COST | AVG_DOWN | −0.66 / −0.44 | 3/13, 5/14 |
| negative_edge | SAME_SIDE | −0.18 / −0.18 | — |
| other categories | — | inconsistent | — |

The fill model is pessimistic: −0.087 / −0.023 per share modelled versus
+0.003 / −0.005 realized. The two stops remain negative after that
calibration, so **they are validated**.

## Losing windows: hindsight best single role × k

| Campaign | Window | Settled | Best role×k | Δsettled | Same rule on all 46 windows: Δsettled / Δsum-worst |
|---|---|---|---|---|---|
| 1505z | 1505z | −0.0098 | SAME_SIDE×0 | +0.0178 | +0.0043 / +0.1043 |
| 1505z | 1515z | −0.0021 | AVG_DOWN×0 | +0.0026 | −0.0151 / +0.0449 |
| 1505z | 1525z | −0.0089 | AVG_DOWN×0 | +0.0144 | −0.0151 / +0.0449 |
| 1505z | 1545z | −0.0448 | ENTRY×0 | +0.0448 | +0.0350 / +0.1250 |
| 1505z | 1550z | −0.0459 | ENTRY×0 | +0.0459 | +0.0350 / +0.1250 |
| 1505z | 1615z | −0.0104 | COMPLETION×2 | +0.0273 | +0.5389 / −0.7611 |
| 1505z | 1620z | −0.0468 | ENTRY×0 | +0.0468 | +0.0350 / +0.1250 |
| 1505z | 1625z | −0.0136 | AVG_DOWN×0 | +0.0145 | −0.0151 / +0.0449 |
| 1505z | 1630z | −0.0252 | ENTRY×0 | +0.0252 | +0.0350 / +0.1250 |
| 1505z | 1700z | −0.0138 | SAME_SIDE×0 | +0.0208 | +0.0043 / +0.1043 |
| 1800z | 1800z | −0.0099 | OPPOSITE×0 | +0.0169 | +0.0010 / +0.0110 |
| 1800z | 1805z | −0.0137 | COMPLETION×0 | +0.0212 | −0.1562 / −1.7862 |
| 1800z | 1815z | −0.0120 | REPLENISH×0 | +0.0161 | −0.1091 / −0.0891 |
| 1800z | 1825z | −0.0150 | REPLENISH×3 | +0.0276 | +0.3523 / −0.9577 |
| 1800z | 1835z | −0.0055 | SAME_SIDE×3 | +0.0243 | +0.2719 / −0.3081 |
| 1800z | 1840z | −0.0162 | AVG_DOWN×0 | +0.0170 | −0.0151 / +0.0449 |
| 1800z | 1850z | −0.0010 | REPLENISH×3 | +0.0237 | +0.3523 / −0.9577 |
| 1800z | 1855z | −0.0003 | REPLENISH×3 | +0.0403 | +0.3523 / −0.9577 |
| 1800z | 1910z | −0.0063 | OPPOSITE×0 | +0.0074 | +0.0010 / +0.0110 |
| 1800z | 1915z | −0.0328 | ENTRY×0 | +0.0328 | +0.0350 / +0.1250 |
| 1800z | 1920z | −0.0131 | COMPLETION×0.5 | +0.0253 | −0.0648 / −0.1648 |
| 1800z | 1925z | −0.0088 | COMPLETION×2 | +0.0408 | +0.5389 / −0.7611 |
| 1800z | 1935z | −0.0152 | OPPOSITE×0 | +0.0160 | +0.0010 / +0.0110 |
| 1800z | 1940z | −0.0148 | AVG_DOWN×0 | +0.0180 | −0.0151 / +0.0449 |
| 1800z | 1945z | −0.0087 | COMPLETION×2 | +0.0590 | +0.5389 / −0.7611 |
| 1800z | 1955z | −0.0162 | COMPLETION×0 | +0.0219 | −0.1562 / −1.7862 |

The hindsight total is **+0.668** over 26 losing windows. The best rule
differs from window to window, though. Applied to every window, each rule
either reverses sign by campaign or materially worsens the worst case. For
example, COMPLETION×2 gives +0.539 settled but −0.761 sum-worst.

## Risk-allowance utilization

The caps never bound:

| Measure | Observed | Cap |
|---|---|---|
| Worst intra-window position | median −0.045, min −0.050 | −0.20 |
| Unmatched | max 0.052 | 0.10 |
| Side cost | max 0.294 | 0.30 |

Size is set by the $0.05 clip and the $0.02 trajectory dip, not by the
caps. Using more of the room adds variance without demonstrated edge.

## Refusals (2674 steps)

| Refusal | Count |
|---|---|
| HEAVY_SIDE_BELOW_COST | 1273 |
| PAYOFF_NO_QUANTITY:negative_edge | 261 |
| REQUOTE_CANCEL_PENDING | 154 |
| nothing_to_size | 22 |
| hedge_too_expensive | 6 |

There were no mechanical refusals. However, for the 261 negative-edge
refusals the log does not say why the trajectory path declined first.

## Correction implemented (observability only)

- **Branch:** `claude/l5-btc5m-sizing-audit-1796416025`, based on
  1f46df986.
- **Change:** `payoff_quantity` now records `trajectory_why` whenever
  trajectory sizing declines and the mid-edge fallback holds.
- **Unchanged:** quantity and decision. A sized result carries no new key.
- **Tests:** `tests/test_l5_btc5m_sizing_trajectory_why.py`. The
  trajectory and payoff-gate suites pass (53 tests).

**No controller sizing change is evidence-supported.**

See `reports/l5_btc5m_winners_losers_20261204.md` for the winners-vs-losers
follow-up.
