# BTC5m frozen unseen comparison: entry x execution on the payoff logic (2026-12-03)

Handoff: #251 comment 7378764370. **Replay only; nothing here is realized.**

**Frozen before running:**
- unseen set, 1,092 windows, 11-17..20, including every failed sequence;
- AS 0.05, fee coefficient 0.11, venue rounding;
- latency 1 sample, at most 50 submissions per window;
- $0.05 clips (equal dollar risk), existing campaign caps;
- no regime selection.

**Mechanics:**
- The first leg follows a fixed rule.
- After any fill, the payoff module governs. It computes both settlement outcomes and the opposite-side price and quantity that lock profit after fees. It replenishes only on positive marginal value, never forces completion, and protects locked profit at every partial fill.
- Fill model: trade-through, with touch as the calibrated upper bound. On 120 live orders, 54 filled vs 50 predicted by trade-through and 63 by touch.

| config | net $ | c/window [95% CI] | entry avg px | entry settle−px /ct | taker completions | locked $ | residual loss $ | requests |
|---|---|---|---|---|---|---|---|---|
| BASE deployed straddle | -17.24 | -1.58 [-1.96,-1.20] | – | – | – | 13.21 | -34.60 | 8,635 |
| BASE payoff + selective IOC | -8.03 | -0.73 [-0.96,-0.51] | – | – | 178 | 7.42 | -16.53 | 3,305 |
| early 40–60c, maker | -11.36 | -1.04 [-1.27,-0.81] | 0.49 | -0.069 | – | 9.25 | -22.53 | 5,285 |
| early 40–60c, selective IOC | -11.15 | -1.02 [-1.25,-0.79] | 0.49 | -0.069 | 295 | 9.56 | -21.65 | 5,531 |
| early 40–60c, taker-only | -2.02 | -0.18 [-0.33,-0.04] | 0.512 | -0.028 | 681 | 8.56 | -10.71 | 1,996 |
| underdog-first, maker | -18.05 | -1.65 [-1.95,-1.35] | 0.389 | -0.083 | – | 13.28 | -35.63 | 6,523 |
| underdog-first, selective IOC | -17.10 | -1.57 [-1.84,-1.29] | 0.389 | -0.083 | 344 | 14.70 | -33.36 | 6,732 |
| underdog-first, taker-only | -4.03 | -0.37 [-0.60,-0.14] | 0.386 | -0.031 | 693 | 14.01 | -21.05 | 2,213 |
| favourite-first, maker | -9.92 | -0.91 [-1.16,-0.66] | 0.63 | -0.039 | – | 9.43 | -23.18 | 7,524 |
| favourite-first, selective IOC | -8.85 | -0.81 [-1.04,-0.58] | 0.63 | -0.039 | 483 | 10.47 | -20.47 | 7,667 |
| favourite-first, taker-only | -1.91 | -0.18 [-0.32,-0.03] | 0.603 | +0.005 | 876 | 8.45 | -10.47 | 2,505 |
| simultaneous best bid, maker | -14.83 | -1.36 [-1.63,-1.08] | 0.444 | -0.062 | – | 11.07 | -29.76 | 6,842 |
| simultaneous best bid, selective IOC | -14.09 | -1.29 [-1.54,-1.04] | 0.444 | -0.062 | 345 | 12.29 | -27.79 | 7,011 |
| simultaneous, taker-only | -4.22 | -0.39 [-0.59,-0.19] | 0.461 | -0.039 | 757 | 11.18 | -17.10 | 2,336 |

**Touch fills** (upper bound, maker and IOC rows) improve every row by roughly 0.2–0.5c per window. All stay negative, with CIs excluding zero. Best: favourite-first IOC at -0.68 [-0.90,-0.46].

**Taker-only depends on the fee rounding.** At about 0.1-contract clips every taker fill's exact fee (<$0.003) rounds to $0.00. If each fill instead costs at least $0.01, the taker-only rows fall to about -1.5 to -1.8c per window (`frozen_taker_fee.json`). Their near-break-even is a rounding artefact, not an edge.

**Entry quality:**
- Every maker entry is adversely selected: settlement − price is -0.04 to -0.08 per contract.
- Taker entries pay about 0.8c over mid and settle -0.03 to +0.005 per contract.
- No entry rule shows positive standalone economics.

**Verdict:** every configuration is negative, and every 95% CI excludes zero. Under the handoff, negative economics block live promotion. No further tuning is proposed.

**Disarmed candidate (code ready, not promoted):** branch `claude/l5-btc5m-payoff-live-candidate` @ `5fede7e9f`, built on the parked BTC5m release `82fef206a`.
- It is kept on the release lineage: merging it here would pull about 2,400 release commits.
- Changes are default-off: a payoff admission/retention gate, a below-bid offset, and a venue fee-coefficient floor.
- Regression vs base: 5,448 passed vs 5,437, with the same 5 pre-existing failures.
- The diff touches only BTC5m files, so sports is unaffected.
