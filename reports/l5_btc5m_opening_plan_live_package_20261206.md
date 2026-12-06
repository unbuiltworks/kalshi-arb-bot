# BTC5m opening-plan live validation package (6 Dec 2026): NOT PREPARED, NOT AUTHORIZED

**No 12-window live validation is proposed.** The joint opening-plan rule FAILED its pre-registered bar (`reports/l5_btc5m_opening_plan_20261206.md` §3: it beat only 76% of equal-volume controls against a 90% bar). Its positive absolute EV also depends on the calibrated fill model: under the pessimistic one it is −1.16 c/$. The owner's instruction is not to promote a plan whose EV is not credibly positive, so:

- there is **no release SHA** to push;
- **no controller option** was written;
- there is **no arming set** and no A/B.

The live lane stays on `8f2cbe6f6`, DISARMED (deployment `8ebe8d42`). Nothing here changes that, and no rollback is needed.

## Risk coordination (for the record)

The account equity room is **R = $0.3891** (heartbeat 2026-12-06T00:01:58Z, no baseline reset). The sports edge-taker package (`reports/l5_edge_taker_live_authorization_package_20261205.md`) sizes:
- `CUM_LOSS_STOP = floor_cent(R − 0.02) = 0.36`;
- N = 0.09 (W = 0.11, three worst-case trips).

Because no BTC5m campaign is proposed, **only the sequential option applies**. The edge-taker probe keeps its own preflight, sized from a fresh R, unchanged.

If a BTC5m campaign with a $0.15 loss halt were ever proposed, the owner would have two options. Neither loosens a limit.

| Option | BTC5m halt | Edge-taker CUM | Edge-taker N / W(N) / worst-case trips |
|---|---|---|---|
| **Sequential** (each sized from a fresh R at its own preflight) | ≤ floor_cent(R − 0.02) at its own preflight | floor_cent(R' − 0.02), with R' re-read after BTC5m closes | per §6 of that package at R' |
| **Concurrent** (BTC5m halt + edge-taker CUM ≤ R − 0.02) | 0.15 | floor_cent(0.3891 − 0.02 − 0.15) = **0.21** | Largest N with 3·W(N) < 0.21: **N = 0.04**, W = 0.04 + ceil_cent(0.11·0.04 + 0.005) = 0.05, so k_max = ceil(0.21 / 0.05) − 1 = 4. N = 0.05 fails: W = 0.07 and 3 × 0.07 is not < 0.21. |
