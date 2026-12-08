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

## Follow-up: a calibrated at-bid fill model, and selection against a naive arm

### Calibration
**Data.** 66 venue-recorded orders from the 16:30Z and 18:45Z campaigns, taken from the lane's own session reports with their exact venue create and last-transact times (`orders.py`, `qmodel.py`, `calib.py`, `calib2.py`). Of these, 62 are on tape: 43 filled, 13 cancelled, 10 rejected. The 21:05Z campaign has no recorder tape, so it is not used.

**Split.** Chronological. Train: 16:35–17:25Z, 29 orders. Holdout: 18:45–19:40Z, 33 orders.

**Why the first parity check failed.** Its 13–14 false fills came from approximate order lifetimes and from rejects counted as resting non-fills. They did not come from the fill rule.

**Model, chosen on train.**
- An order priced above the step's best bid is rejected (post-only against a moved book).
- Otherwise it fills if any print at or through its price occurs during its venue lifetime.
- A queue-share threshold did not help: every alpha > 0 lost fills.
- Clock skew did not help.

**Holdout results.**

| Model | Holdout correct | False fills | Missed fills |
|---|---|---|---|
| Calibrated (above) | 31/33 | 0 | 2 (both priced above the step bid, and filled) |
| Strict (trade-through only) | 26/33 | 0 | 7 |

The calibrated model passes oparity on the holdout.

**Weakness.** The holdout has only 3 resting orders that were not filled and not rejected. Across both halves, 11 orders saw a print at their price with no trade-through, and 10 of them filled. The at-price fill rate is estimated on n = 11.

### Selection rule against naive, under the calibrated model (58 tape windows, `select.py`)

| Arm | Fills | Net | Matched | Residual | Worst window |
|---|---|---|---|---|---|
| S: payoff-vector floor-raising (buy only when it raises the worst-case payoff; open when balanced) | 734 | +0.009 | +0.742 | -0.733 | -0.054 |
| Naive, same number of buys, random side and step (20 seeds) | 763 | +0.359 ± 0.325 | +1.6 to +2.0 | -0.97 to -1.41 | -0.12 |
| d: both bids at every step (more volume) | ~860 | +0.764 | | | -0.118 |
| baseline | | +0.137 | | | -0.040 |

d against baseline by chronological half:
- Calibrated model: +0.503 before 18:00Z, +0.124 after.
- Strict model: -0.066 and -0.062.

### Verdict
**The selection rule does not beat naive.** The floor-raising rule underperforms naive buying with the same number of buys.

**Under the calibrated model, net rises with volume, not with selection.** Each maker fill at the bid earns roughly half the spread.

**This contradicts binding prior evidence.** On 2559 windows, the same kind of print-touch fill model gave about -0.048 per window for the base controller (`INVENTORY_CONTROLLER_REPLAY_RESULT.txt`).

**The residual stays large and negative in every arm.**

**Nothing is implemented.**

### Shortfall and the data needed
- **Shortfall.** The edge depends entirely on how often a resting bid fills when prints touch its price without trading through it, and whether that fill is adverse. That probability rests on n = 11 (10 filled), from one day.
- **Data needed.** About 40 or more resting at-bid, non-reject orders with an at-price print and no trade-through, plus their settlement outcomes. That gives about ±0.15 on the fill probability and a first read on post-fill drift.
- **How to collect it.** Only live, at-bid, maker-only orders can produce it, within today's caps. That would be a test of the d candidate itself, not a baseline campaign. It needs owner approval, and is not proposed as established.
