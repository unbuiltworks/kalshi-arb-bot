# BTC5m completion-policy comparison: results (2026-12-08, OFFLINE)

Pre-registration: `PREREGISTRATION.md` (committed first, before any result). Scripts: `compare.py` (policy replay), `root_cause.py` (owner's root-cause table). Inputs: exp40 analyzer (`dev/l5-btc5m-exp40` e0f8d6b1), lane logs + recorder tape for C1630, C1845 (train) and C2105 (test), 36 windows. No earlier day has recorder ladder/trade tape, so none was added. Values are SETTLEMENT ARITHMETIC; counterfactuals are not trades and not realized P&L. Queue is an ESTIMATE.

## Parity
`LIVE_SIM` (maker at the 0.96 cap, replayed) reproduces live completed/stranded in **35/35** anchors under both fill bounds, with completion times usually within about 1 s. Live actual total −0.0183. LIVE_SIM gives −0.0270, because live sometimes filled one tick better than the cap.

## Comparison (strict fills unless marked O = optimistic; Δ is per window vs LIVE_SIM; the CI is the 36-window clustered bootstrap)

| policy | completed | taker | net | matched | residual | worst | Δ train | Δ test | Δ CI95 | O net | O Δ test |
|---|---|---|---|---|---|---|---|---|---|---|---|
| LIVE_SIM | 31/36 | 0 | −0.0270 | +0.1025 | −0.1295 | −0.0320 | 0 | 0 | – | −0.0270 | 0 |
| PATIENT_094 | 29/36 | 0 | −0.0396 | +0.1425 | −0.1821 | −0.0320 | +0.00143 | **−0.00390** | [−0.0030, +0.0015] | −0.0116 | −0.00157 |
| PATIENT_095 | 30/36 | 0 | −0.0353 | +0.1230 | −0.1583 | −0.0320 | +0.00071 | −0.00212 | [−0.0021, +0.0008] | −0.0025 | +0.00062 |
| PATIENT_094_FLOOR60 | 31/36 | 0 | +0.0160 | +0.1455 | −0.1295 | −0.0320 | +0.00130 | +0.00098 | [+0.0009, +0.0014] | +0.0188 | +0.00110 |
| ADAPT_T3/T5_TAKER | 31/36 | 5 | −0.0202 | +0.1093 | −0.1295 | −0.0320 | +0.00006 | +0.00045 | [−0.0002, +0.0007] | −0.0374/−0.0330 | −0.00022/0 |
| ADAPT_T10/15/20_TAKER | 31/36 | 0 | −0.0270 | +0.1025 | −0.1295 | −0.0320 | 0 | 0 | – | ≈−0.027 | 0 |
| ADAPT_T3_REPRICE (0.98) | 31/36 | 0 | −0.0728 | +0.0567 | −0.1295 | −0.0320 | −0.00129 | −0.00123 | [−0.0015, −0.0010] | −0.0710 | −0.00123 |
| ADAPT_T20_REPRICE | 31/36 | 0 | −0.0368 | +0.0927 | −0.1295 | −0.0320 | −0.00020 | −0.00042 | [−0.0005, −0.0001] | −0.0332 | −0.00028 |
| INV_AWARE | 31/36 | 2 | −0.0161 | +0.1134 | −0.1295 | −0.0320 | +0.00016 | +0.00058 | [0, +0.0008] | −0.0270 | 0 |

The other REPRICE rows (T5/T10/T15) all lie between T3 and T20 and are all negative. Full per-window rows are in `results_20261208.json`.

## Pre-registered decision: NO ROBUST CANDIDATE
The policy selected on train is `PATIENT_094` (Δ train +0.00143). It fails on test: −0.0039 strict and −0.0016 optimistic. It strands 2 more fills, and its CI includes 0. Nothing is implemented.

Post-hoc observation, NOT a promotion: `PATIENT_094_FLOOR60` (rest at 0.94 for 60 s, then at the 0.96 cap) is positive in train and test under both bounds, with the same strands and the same worst window. It lost the train selection by 0.00013 per window. Its edge is about +0.0013 per window, about 0.016 per share, which is matched-pair price improvement only. It must be pre-registered as the single hypothesis for new windows before anyone acts on it.

## Root cause (owner requirement): fills where pair ≤ 0.96 was executable but not completed there
Every opening fill where the opposite ask gave a pair ≤ 0.96 before our completion fill **was completed**, at an all-in cost equal or better: 0.92–0.96 as a maker, against the taker alternative of the same ask plus the fee. So the $ forgone is ≤ 0 in every case.

| cause | n | forgone $ (taker at first ≤0.96 moment vs actual) |
|---|---|---|
| NO_ORDER_RESTING: the step cadence placed the completion 1.5–10.9 s after the fill. The opportunity had vanished at placement in 8 cases and was still present in 2 | 10 | −0.0199 (live better) |
| ORDER_RESTING_AT_CAP: touched, queue/latency until fill | 1 | −0.0020 |
| not executable before our fill | 20 | 0 |
| **strand: never executable at ≤ 0.96** (min ask pair 0.97, 0.98, 0.99, 1.00, 1.00) | 5 | n/a |

No gate, EV, cap or taker-margin refusal appeared in the gaps. The taker cross never fired because the offer was above the ceiling (`OFFER_ABOVE_CEILING`) or the cross was disabled (`CROSS_DISABLED`).

**The economic loss is the 5 strands: −0.1295, which is more than the whole matched +0.1025.** Under the fill model, no completion policy reaches them at ≤ 0.96. Taker completion at a pair ≤ 1.00 (ADAPT_T3/T5, INV_AWARE) catches 2–5 of them only by paying up. That gives +0.0002 to +0.0006 per window strict, and it is zero or negative under optimistic fills. The bottleneck is opening adverse selection (exp40: opening fill value −0.18 per share), not completion mechanics.

## Owner decision (2026-12-08)

- The completion research conclusion is accepted. The existing completion logic (PAYOFF_AWARE_BOUNDED, maker at the 0.96 cap) is **frozen**.
- `PATIENT_094_FLOOR60` (rest at 0.94 for 60 s, then at the 0.96 cap) is registered as a **prospective offline experiment only**. Its evaluation on new recorded windows is pre-registered with the same strict/optimistic fill bounds and a per-window Δ versus LIVE_SIM. It is not prioritized and not implemented.
- Completion optimization reopens only if new evidence contradicts these findings.
- Opening quality is now the primary BTC5m engineering objective.
