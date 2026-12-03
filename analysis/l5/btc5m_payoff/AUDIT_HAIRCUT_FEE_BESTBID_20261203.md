# BTC5m audit: adverse-selection haircut, fee, best-bid variants, fill calibration (2026-12-03)

All figures are **replay (simulated)**, unseen set of 1,092 windows (11-17..20), $0.05 clips, existing campaign caps. None of this is realized P&L.

## 1. Haircut: no double counting
`as` enters **only the decision edge** (`side mid - px - as`) that decides whether a bid is placed. Settled P&L is always the actual fill price against the settlement outcome, with no haircut term, so losses are not counted twice. Lowering the haircut admits more, worse bids:

| config | AS 0 | AS 1c | AS 2c | AS 5c (pre-registered) |
|---|---|---|---|---|
| B maker | -23.63 | -28.51 | -27.97 | -8.19 |
| C taker completion | -20.14 | -24.89 | -23.90 | -8.03 |
| D adaptive | -20.95 | -25.43 | -26.59 | -7.91 |

Net USD; the 5c column is identical at fee 0.095 and 0.11. Removing the haircut makes every configuration worse. The haircut is a filter, not a loss charge. (`haircut_audit.json`)

## 2. Fee
- The live market objects show `feeCoefficient` **0.11** (rechecked 12-03 for 1400z and 1405z). Code and schedule use Tier-1 **0.095**, and the docs show **0.0695**.
- Rounding: banker's rounding to the cent per fill, with the order's fills capped at the banker's rounding of the cumulative exact fee (`pmus_fees.taker_fee_order`).
- At these clip sizes (about 0.1 contracts) each fill's exact fee is under $0.005, so it rounds to $0.00. Replay fees are therefore $0 at both 0.095 and 0.11, and results are identical (`fee_audit_theta011.json`).
- The fee is not what makes BTC5m negative here. At larger clips it would matter.
- The candidate checks completion economics at 0.11 using the worst-point, unrounded fee, which is conservative.

## 3. Maker-fill calibration on venue-confirmed fills
120 live joined-bid BUYs (11-20 1420z/1705z, 11-21 0620z/1420z), judged on the books the lane itself recorded at each step (`fill_calibration.json`):

| | venue filled | trade-through predicts | touch predicts |
|---|---|---|---|
| orders | 54 | 50 | 63 |

- In aggregate, trade-through slightly under-predicts (venue/model 1.08). Touch over-predicts (0.86).
- The two models bracket the venue's fill count, so the replay does **not** systematically understate ordinary best-bid fills.
- Per-order agreement is weak: 34 venue fills were not predicted by trade-through, and 30 predictions did not fill. Fills are a queue lottery rather than a deterministic event.
- Snapshots are 5–8 s apart, so these counts are coarse.

## 4. Best-bid accumulation variants
All variants use the payoff module (best_bid/retain hysteresis, replenish after fill), AS 5c and fee 0.11. Each is run with and without selective taker completion, which fires only when both outcomes are at least +0.5c after fee.

| variant | fill model | traded windows | net $ | c/window [95% CI] | maker contracts | maker avg px | adverse sel. at fill (mid−px) | settle−px /ct | taker completions | locked $ | residual loss $ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| join (k0) + taker | TT | 23 | -0.20 | -0.02 [-0.05,+0.02] | 3.3 | 0.418 | -0.094 | -0.019 | 13 | 0.26 | -0.55 |
| join (k0) maker | TT | 23 | -0.11 | -0.01 [-0.06,+0.03] | 3.5 | 0.405 | -0.089 | -0.032 | – | 0.06 | -0.63 |
| join (k0) maker | touch | 26 | +0.12 | +0.01 [-0.03,+0.06] | 4.0 | 0.419 | -0.075 | +0.031 | – | 0.08 | -0.53 |
| k1 + taker | TT | 41 | -0.00 | 0.00 [-0.12,+0.12] | 7.2 | 0.368 | -0.081 | +0.036 | 16 | 1.02 | -1.19 |
| k1 maker | TT | 41 | +0.19 | +0.02 [-0.10,+0.14] | 7.6 | 0.358 | -0.078 | +0.024 | – | 0.28 | -1.16 |
| k2 + taker | TT | 69 | -1.28 | -0.12 [-0.21,-0.03] | 12.0 | 0.366 | -0.086 | -0.073 | 24 | 0.95 | -2.36 |
| k3 + taker | TT | 132 | -2.31 | -0.21 [-0.32,-0.10] | 25.8 | 0.353 | -0.075 | -0.074 | 47 | 1.84 | -4.31 |
| adaptive k0–4 + taker | TT | 492 | -8.03 | -0.74 [-0.96,-0.51] | 127.9 | 0.336 | -0.059 | -0.062 | 178 | 7.42 | -16.53 |
| adaptive k0–4 + taker | touch | 532 | -7.34 | -0.67 [-0.91,-0.44] | 147.9 | 0.329 | -0.047 | -0.047 | 202 | 8.52 | -17.19 |

TT = trade-through. Full grid in `bestbid_variants.json`.

- **Deeper is worse.** It fills more often and is just as adversely selected (about 6–9c per share by fill time).
- **Joining the bid, or one tick below, is roughly break-even, but on tiny samples.** Only 2–4% of windows pass the payoff gate at AS 5c, totalling 3–8 contracts over 1,092 windows. Every CI includes zero, and none excludes a loss.
- Taker completions are frequent and lock pairs, but residual losses on unmatched legs exceed the locked profit in every variant.
- Verdict: **no variant shows credible positive net economics.** The best-bid join is the least-bad variant and the only one not significantly negative.
