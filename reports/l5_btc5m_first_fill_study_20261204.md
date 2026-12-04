# L5 BTC5m first-fill study: all live windows with fills (2026-12-04)

This is read-only research. No deployments, variable changes or code changes were made, and no new variant is proposed.

## Data

- **Source:** service l5-btc5m-live (09271601), all deployments, read by serviceId. The `L5_BTC5M_SESSION_REPORT` logs go back to 2026-11-13.
- **Live windows with fills (transport_armed and at least one fill):** n=48 BTC windows. The other session reports were shadow runs, had no fills, or were for ETH/SOL/XRP.
  - 2026-11-21 (older code): 11 windows.
  - 2026-12-03: 7 windows.
  - 2026-12-04 03:15–05:00: 15 windows.
  - 2026-12-04 14:05–16:10: 15 windows.
  - Scored: n=47. 1610z had no settlement read.
- **Fills:** the venue's avgPx and lastTransactTime, taken from the session reports. For DOWN, own price = 1 − avgPx.
- **Book:** `L5_BTC5M_STEP` bid/ask and depth-at-decision, sampled about every 5 s. For DOWN, own ask = 1 − YES bid, and its depth is the YES bid_shares.
  - Because of the 5 s cadence, "+1 s" is in fact the first step after the fill (median lag 3.5 s). "+5 s" has a median lag of 7.1 s.
- **Settlement for scoring:** the account's `L5_LIVE_SETTLED` yes_value. For 12-04 afternoon this was cross-checked against the root-cause report. Settlement is used only for scoring.
- **P&L:** own-ledger settlement P&L computed from venue fills (venue fees were 0 throughout).
- Campaign totals:

| campaign | windows | P&L | losers | worst window |
|---|---|---|---|---|
| 11-21 | 11 | −0.1574 | 10 | −0.0530 |
| 12-03 | 7 | +0.0008 | 3 | −0.0462 |
| 12-04 early | 15 | +0.0139 | 5 | −0.0469 |
| 12-04 afternoon | 14 | +0.0249 | 5 | −0.0459 |
| all | 47 | −0.1178 | | |

Caveats:
- 11-21 ran older controller code with different limits. The pooled statistics mix regimes.
- n is small. Standard errors are given.
- The account-service attested figures differ by fractions of a cent in a few windows (e.g. 1405z), which does not matter at this resolution.

## 1. Adverse selection

First fill, own-side mid minus fill price, n=47:

| horizon (actual median lag) | mean | se | median | share < 0 |
|---|---|---|---|---|
| +1 s (3.5 s) | −0.0087 | 0.0069 | +0.005 | |
| +5 s (7.1 s) | −0.0179 | 0.0097 | −0.005 | 26/47 |
| +10 s (12.6 s) | −0.0064 | 0.0141 | +0.005 | |
| +30 s (33 s) | +0.0076 | 0.0254 | 0.000 | |

All fills (n=438 at +5 s, n=395 at +30 s): −0.0029 (se 0.0046) and −0.0067 (se 0.0092).

Reading:
- There is mild short-horizon adverse selection on the first fill: about −1.8c at about 7 s, roughly 1.8 se.
- It does not persist to 30 s on average.
- The tails are large: sd 0.066 at +5 s and 0.17 at +30 s.
- Correlation of first-fill move with window P&L: +0.23 at +5 s and +0.21 at +30 s (n=47). These are weak.
- Windows with a +5 s move of −5c or worse: mean P&L −0.0074 (n=16, se 0.0078). Others: 0.0000 (n=31, se 0.0063). The difference is not significant.

## 2. First clip vs later fills

| | mean | sd |
|---|---|---|
| first fill qty | 0.0757 | 0.012 |
| first fill notional | $0.0386 | 0.012 (median $0.0448) |
| mean qty of later fills | 0.0589 (n=41) | 0.032 |

The first clip is the **largest** single fill in a typical window. It is sized as `qty = clip_usd / max(book-relative rung)` (controller.py:2101, `clip_usd` default 0.10 at :98), giving about 0.07–0.09 contracts. Later straddle and completion legs are smaller: they are paced, payoff-sized, or split.

## 3. Instant one-sided leg death (post-only reject or immediate cancel)

Definition: filled 0, no cancel sent, and lastTransact − create < 50 ms.

| instant deaths per window | n | mean P&L | se | losers |
|---|---|---|---|---|
| 0 | 3 | −0.0156 | 0.030 | 2 |
| 1–5 | 16 | −0.0080 | 0.0047 | 9 |
| ≥6 | 28 | +0.0020 | 0.0073 | 12 |

Correlation with P&L is +0.05. Instant deaths are routine in winning and losing windows alike (median about 7 per window), so the count does not predict losses. The specific pattern in 1550z (the opposite leg of the very first straddle dies, so the first fill is naked) was not separable at this resolution.

## 4. Time from first fill to first opposite fill

| bucket | n | mean P&L | se | losers |
|---|---|---|---|---|
| never | 6 | −0.0204 | 0.0166 | (median −0.0454) |
| 0–5 s | 14 | +0.0095 | 0.0127 | 5 |
| 5–15 s | 14 | −0.0054 | 0.0040 | 9 |
| 15–30 s | 7 | −0.0091 | 0.0075 | 3 |
| >30 s | 6 | +0.0020 | 0.0129 | 2 |

Correlation among windows that did reach an opposite fill: +0.005 (n=41). **The only clear signal is "never".** 4 of the 6 "never" windows are single-fill windows that lost the whole clip: 12-03 2015z, 12-04 0315z, 1545z and 1550z, together −0.184. That is more than the campaign's net −0.118.

## 5. Does exposure size predict residual loss?

- Correlation of first-clip notional with P&L: −0.03 (n=47). The clip notional barely varies.
- Unmatched notional at first fill + 30 s:

| unmatched at +30 s | n | mean P&L | se | losers |
|---|---|---|---|---|
| 0 | 14 | −0.0053 | 0.0033 | 6 |
| (0, 0.03) | 16 | +0.0061 | 0.0058 | 6 |
| [0.03, 0.045) | 8 | −0.0016 | 0.0109 | 4 |
| ≥ 0.045 (a whole clip still naked) | 9 | −0.0142 | 0.0215 | 7 (median −0.041) |

Reading: when the first clip is still fully unmatched 30 s later, the losers outnumber the winners 7 to 2, with a fat left tail. This is decision-time information. But n=9 and the se is about as large as the mean.

## 6. Counterfactual: scaling the first clip

Assumption: only the first fill is scaled, by factor f. Every other recorded fill is kept unchanged. No new fills are invented, and the replenishment is not scaled up, because larger maker fills are not evidenced.

| f | total P&L | sum of losing windows | worst window |
|---|---|---|---|
| 1 (actual) | −0.1178 | −0.5775 | −0.0530 |
| 0.5 | −0.0650 | −0.5853 | −0.0764 |
| 0.25 | −0.0386 | −0.6769 | −0.0892 |
| 0.01 contracts (min) | −0.0242 | −0.7348 | −0.0968 |

Reading: total P&L rises mechanically, because the first leg alone settled at a mean of −0.0022 (median −0.0126) and removing it removes that. But the **losses and the worst window get worse**. In paired windows the first leg was half of the hedge, so shrinking it alone leaves the later legs naked.

So naive first-clip shrinking is not supported. A consistent "small first clip, larger justified replenishment" counterfactual would need the later legs re-sized jointly with the first. That cannot be scored from recorded fills without assuming larger maker fills would have occurred. For the 4 single-fill windows only, scaling is exact: their −0.184 scales linearly, to −0.092 at 0.5×.

## 7. Code: separate sizing for the initial clip vs later fills

There is **no** separate initial-vs-subsequent sizing parameter in the deployed controller (99e4a7bc3). Relevant code in `src/l5_btc5m_controller.py`:

| line | what it is |
|---|---|
| :98 | `clip_usd` (0.10) |
| :104 | `clip_shares` (share alternative) |
| :2101 | `qty = clip_usd / ladder` |
| :2122–2131 | completion reserve, which can only shrink qty (`COMPLETION_UNFUNDABLE`) |
| :2245–2256 | `straddle_pace_side_cap` paces the per-side cap by elapsed fraction, with a floor of `clip_usd`; this caps cumulative side cost, not the first clip |
| :175, :2910 | `late_favorite_clip_usd` applies only to the late-favourite path |

Completion and payoff legs are sized by the payoff module, not by `clip_usd`. The runner exports `clip_usd` at runner.py:3362. I found no env var dedicated to first-clip size.

## 8. Hold vs exit / hedge

**Selling is not supported.** In the executor, any crossing order that is not a completion ("a SELL, an exit, a flip, a taker entry") falls through to `TAKER_NEVER_SENT` (execution.py:2890–2896). The controller emits only buys of UP or DOWN. So "exit" was evaluated only as a loss-reducing hedge: buy the opposite side at the recorded ask, quantity equal to the imbalance, depth ≥ qty, fee c·p(1−p)·q with no rounding. The rest of the window is assumed not traded.

Rules were evaluated during the unmatched period, before the first opposite fill. Where a rule never triggers, the actual P&L is kept. n=47.

| rule (trigger) | c | total | sum of losses | worst | triggered | Δ mean vs hold (se) |
|---|---|---|---|---|---|---|
| hold (actual) | | −0.1178 | −0.5775 | −0.0530 | | |
| hedge at first step after fill | 0.095 | +0.0014 | −0.1592 | −0.0530 | 44 | +0.0025 (0.0034) |
| hedge at first step after fill | 0.07 | +0.0199 | −0.1431 | −0.0530 | 44 | +0.0029 (0.0034) |
| hedge when own mid ≤ fill − 5c | 0.095 | −0.0729 | −0.4051 | −0.0530 | 16 | +0.0010 (0.0027) |
| hedge when own mid ≤ fill − 10c | 0.095 | −0.1683 | −0.5021 | −0.0530 | 11 | −0.0011 (0.0024) |
| hedge when p_own < fill − 5c | 0.095 | −0.2090 | −0.5107 | −0.0530 | 17 | −0.0019 (0.0025) |
| hedge if still unmatched at t ≥ 120 s | 0.095 | −0.1003 | −0.5456 | −0.0530 | 7 | +0.0004 (0.0008) |

Reading:
- **None of these differences is statistically distinguishable from zero.** Every |Δ| is under 1 se.
- The p_up rule is the worst: the model lagged the book, as in 1545z and 1550z.
- "Hedge immediately" cuts the loss sum sharply (−0.58 → −0.16), but it also flattens the winners. Its total gain is +0.12 ± 0.16 (n=47).
- The worst window is unchanged under every rule. That window, 11-21 1925z, had its opposite fill 0.08 s after the first fill, so no rule ever triggered.
- **Overfitting risk is high:** 6 rules × 2 fee levels were tried on 47 windows.

## Bottom line

- First-fill adverse selection exists but is small on average (about −1.8c at about 7 s). The tails are large.
- What predicts the losses is **a first clip that never gets an opposite fill** (6 windows, median −0.045 each), or one that is still fully naked at +30 s (n=9, 7 losers).
- First-clip size barely varies, so its predictive power cannot be tested.
- Shrinking only the first clip worsens tail losses in paired windows.
- No hedge or exit rule built on decision-time information is shown to beat holding at this n. Selling is unsupported.
