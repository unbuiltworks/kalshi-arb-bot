# BTC5m continuous maker accumulation: audit, four-arm replay and blocker (2026-12-08)

Offline only, base `c4565cbc`. No code in `src/` changed, nothing enabled, deployed or armed. Only aggregates are recorded here; no order ids, balances or raw logs. The scripts read local inputs from `$L5_ACCUM_DATA`: recorder tapes and the lane's own STEP logs, neither of which is committed.

## Audit: what the controller does today under the live flags
- `STRADDLE_REPEAT=YES` and a side cap of $0.30 are already set. After the first pair, though, every step refuses both sides with `PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge`. The bid is at about the model price, so a maker add has no positive edge after costs, and the payoff sizer correctly holds. A window therefore stops at one pair because of the economic gate, not because of a missing mechanism.
- A strand completion is a single order that rests at the 0.96 cap (`RESTS_AT_CAP`). By the time a leg is recognisably stranded, the other side's bid is far above the cap price, so no maker price within the cap can fill.
- Capacity accounting: `_exposure` and the side cap count filled cost plus resting notional **gross**, on both legs. PMUS nets opposite sides at fill. Per the venue docs read by the wallet agent, matched capital is released at fill, and opposite-side orders are margined at the worse side. The controller's aggregate capacity is therefore conservative, but the per-side, unmatched and window-loss caps are what bind accumulation. The arms below are already constrained net: side cost, unmatched cost and the worst-case payoff vector. No limit was changed.

## Parity (new)
| Check | Agreement with live |
|---|---|
| Completion leg, anchored on the live opening fill (22 windows) | 22/22, strict and optimistic; all 3 live strands with tape reproduced |
| Every live order placed at the bid (62 orders, openings and requotes) | Replay fills 13 (strict) / 14 (optimistic) of the 22 orders that did not fill live |

The tape fill model is valid for a completion resting at the cap. It is **not** valid for joining the bid, where queue position matters and rejects are not modelled. Continuous accumulation is made of exactly those fills.

## Arms (USD, clip 0.08 shares; caps: side 0.30, unmatched 0.10, window loss 0.20)
58 tape windows from 2026-12-08, strict / optimistic fill bound:

| Arm | Net | vs baseline | Residual | Worst window | Winners sacrificed |
|---|---|---|---|---|---|
| a. baseline | +0.136 / +0.137 | 0 | -0.040 / -0.039 | -0.040 | 0 |
| a2. baseline + naive repeat | -0.400 / +0.063 | -0.536 / -0.074 | -0.52 / -0.34 | -0.078 | 27 / 11 |
| b. flexible completion (join opposite bid) | identical to baseline | 0 | | | 0 |
| c. recovery, 15-tick stop, maker at opposite bid | -0.020 / +0.068 | -0.156 / -0.069 | about 0 | -0.023 | 9 / 5 |
| c'. recovery, taker (reference only; forbidden) | -0.037 / +0.050 | -0.173 / -0.087 | about 0 | -0.025 | 9 / 5 |
| d. continuous accumulation, both sides | +0.008 / +0.764 | **-0.128 / +0.627** | -1.33 / -0.78 | -0.117 | 36 |
| d2. accumulation, light side only | -0.434 / +0.019 | -0.570 / -0.118 | -0.90 / -0.56 | -0.074 | 38 / 37 |

On the 58 tape windows the baseline replay strands 1 window in 56, against 5 in 36 live, so this table overstates every arm.

22 live windows, anchored on the actual opening fill (completion model has parity):

| Arm | vs baseline, strict / optimistic | Residual | Worst window | Sacrificed |
|---|---|---|---|---|
| b. 1/3 at cap, 2/3 at cap - k ticks | k=1 +0.010, k=2 +0.020, k=3 +0.001 / +0.030 | unchanged | -0.032 | 0 (1 at k=3 strict) |
| b. 1/3 or 2/3 joining the opposite bid | +0.002 / +0.003 | unchanged | | 0 |
| c. recovery, maker | +0.035 | about 0 | -0.015 | 1 (loss-taking above cap) |
| d. accumulation after the pair | **+0.100 / -0.106** | -0.49 / -0.73 | -0.110 | 12 / 13 |

## Reading
- Accumulation's sign flips with the fill bound in both samples. Its residual is large and negative in every case, which reproduces the binding prior evidence: the residual is adversely selected (wins about 0.34), and `INVENTORY_CONTROLLER_REPLAY_RESULT` / `INTEGRATED_INVENTORY_REPLAY_RESULT` were negative per window.
- No selection rule tested beats a naive arm with a similar number of buys. The gains come from the optimistic fill assumption, not from selection.
- Flexible completion at fixed ticks below the cap is positive with 0 sacrificed, but the tick count is chosen in-sample, which is an arbitrary threshold. It is a tighter cap on part of the completion, and wider evidence showed tighter caps raise matched P&L while making the residual worse. Its market-determined version (joining the bid) is +0.003.
- Recovery gains only by taking locked losses above the cap, as the recovery-policy branch (7a7bf455) already found.

## Blocker
**There is no live-parity fill model for maker orders joining the bid.** Replay fills about 60% of the orders that did not fill live. Every continuous-accumulation candidate depends on those fills, and its sign flips between the strict and optimistic bounds. The smallest correction is a queue-aware, reject-aware fill model calibrated on the lane's own placed-versus-filled orders. `oparity.py` is the harness for that check: an accumulation arm counts as evidence only once that model reproduces the live fill and non-fill split.
