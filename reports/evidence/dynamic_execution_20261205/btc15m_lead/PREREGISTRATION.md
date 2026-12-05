# BTC15m → BTC5m lead: hypothesis fixed before the out-of-sample run (5 Dec, ~20:30Z)

**In-sample result.** 15:00–17:05Z on 5 Dec: 142 fills, 24 windows (`in_sample_1500_1705Z_20261205.txt`).
- These are the fills where the BTC5m book had **not yet** moved ≥1c against the filled side.
- The signal is the BTC15m UP mid over the 10 s before the last BTC5m step ahead of the fill, in filled-side terms.

| BTC15m move in the last 10 s | Fills | Windows | Settled per contract | 90% CI |
|---|---|---|---|---|
| Against ≥1c | 52 | 19 | −11.3c | [−23.2, +0.7] |
| Not against | 70 | 21 | +1.9c | [−8.8, +11.0] |

**Hypothesis (H1), fixed now.** On the out-of-sample fills, settled value per contract is lower in the "against ≥1c" class than in the "not against" class, measured on the same split.
- **Pass:** the difference is ≥ 5c/ct, the window-bootstrap 90% CI of the difference excludes 0, and the sign holds on each of the two out-of-sample days separately.
- **Fail:** anything else. A fail rejects BTC15m as an actionable lead at this resolution.

**Out-of-sample set.** Every current-build fill outside the in-sample span:
- 4 Dec, 14:05–20:00Z;
- 5 Dec, 02:00–05:00Z.

**Fixed choices.** These may not be tuned after seeing results:
- the 10 s lookback;
- the 1c threshold;
- the BTC5m-not-yet-moved filter (d_mid > −1c).

**The script is unchanged** (`scripts/l5_btc5m_eval/dynamic/btc15m_lead.py`). The only new input is more tape.
