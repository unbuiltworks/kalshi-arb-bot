# Decision-path latency bench and latency-sensitivity replay (offline)

Offline only. Nothing here places orders or reads account data.

## 1. In-process decision latency (`bench.py`, `bench_baseline.json`, `bench_after.json`)

Fixtures (`latency_fixtures.py`): 695 Friday BTC5m step states (book, p_up, seen inventory, live
resting orders; STRADDLE params), 233 historical sports fill states with 0-4 or 0-8 seeded
outstanding orders. 5 reps, single shared container, so numbers are noisy (+/- ~30%).

| Path | baseline p50 / p95 / p99 (us) | after p50 / p95 / p99 (us) |
|---|---|---|
| BTC5m decide, Win-Win OFF | 81 / 143 / 233 | 93 / 152 / 198 (unchanged code) |
| BTC5m decide, Win-Win ON | 85 / 248 / 4685 | 93 / 280 / 6829 (no measurable change) |
| Sports Win-Win, 0-4 outstanding | 589 / 2970 / 3721 | 522 / 1591 / 4789 |
| Sports Win-Win, 0-8 outstanding | 1652 / 51553 / 81853 | 896 / 1762 / 5366 |

Hot spots: sports `worst_case` enumerated 2^n fill corners and was called ~4x per candidate;
BTC5m ON tail is `l5_payoff_optimizer.scenarios` (up to 4096 grid combinations, each rebuilding a
payoff vector). Optimizations: closed-form per-leg extreme corners in sports `worst_case`
(original kept as `worst_case_enumerated`); fill memo in `scenarios`. Outputs identical by repr:
`tests/test_l5_latency_bench_equivalence.py`. Remaining hot spot: per-combination
`payoff_vector` in `scenarios` (not changed: Decimal representation risk).

All decision paths are far below the measured live step work time (0.15-0.48 s p50) and the 5 s
step cadence (`analysis/l5/btc5m/friday_reference/LATENCY.md`).

## 2. Latency sensitivity, Win-Win treatment vs Friday controller (`replay_latency.py`)

**REPLAY DIAGNOSTIC. Modeled fills. Not settled evidence. Not for promotion.** Replay previously
failed parity with this campaign. Mechanism and fill assumptions are in the script docstring
(subtractive only; repriced orders assumed unfilled; fills as live otherwise).

Friday live, from fills: +$0.0312 (equals venue settlement, sanity check).

| Inventory-visibility latency | places dropped / repriced of 379 | replay "settled" USD |
|---|---|---|
| as live (step-reported fills, ~5.8 s p50) | 127 / 17 | +0.1412 |
| 0, 0.05, 0.5 s | 125 / 16 | +0.1014 |
| 2.0 s | 126 / 16 | +0.1005 |
| 5.2 s | 136 / 18 | +0.0821 |
| 10.4 s | 137 / 20 | +0.0367 |

The value is not monotone in latency (the live-lag row beats zero lag), and it falls toward the
live result as lag grows: the treatment's apparent improvement is sensitive to the assumed
latency and to the fill model, and is not distinguishable from replay artifact.
