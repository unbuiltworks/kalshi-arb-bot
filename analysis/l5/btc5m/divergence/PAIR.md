# PAIR mode (`phased=2`): aggregate pair acquisition. OFFLINE, SIMULATED

**SIMULATED.** These results come from `tools/sim_ww.py`: touch-through by one tick, queue share 0.5, place and cancel latency, one resting order, book taken from the last prints. The simulator has a known pessimistic bias. Fills are adverse by construction, because a print has to trade through the bid. Replay parity with live execution is NOT established, and nothing here is venue-confirmed.

## Design (src/l5_btc5m_winwin_seed.py, default off, phased=1 unchanged)
- **EARLY and MIDDLE (t < 210 s).** A lot of side S at its maker bid (`add_qty`, within the budget) is admitted if all of these hold once every outstanding order and this lot are filled:
  - **Pair admission.** Complete the unmatched shares at `C_target(t)` = the opposite bid − the offset from the training table. The admission condition is `projected aggregate cost <= paired shares * (1 - margin(t))`.
    - Outstanding capital is counted once. Matched shares need no completion.
    - The margin falls linearly from `pair_margin_early` (0.10) to `pair_margin_late` (0.02) at 210 s.
  - **Imbalance cap.** `|imbalance| <= max_imbalance_shares` (2) when the lot adds to the imbalance.
  - **Floor.** The any-subset reserved floor stays >= the budget threshold.
  - **Priority.** The light side comes first, then the cheaper price.
  - **No directional gate.** There is no bid+fee<=mid gate and no directional or adverse-selection filter. Accumulation continues after the first profitable pair.
- **C_target table (`PAIR_DROP`).** For seconds remaining and fill probability `pair_q`, the table gives the largest offset below the current price at which a SIMULATED maker bid of 0.5 shares fully filled in at least `pair_q` of TRAINING samples.
  - Fill model: sim_ww's model with 2 s latency and queue share 0.5.
  - Script: `tools/derive_ctarget.py`.
  - Data: training windows only, the first 1213. The 809 held-out windows were not read.
  - The table is symmetric and uses no direction.
  - When the fill rate is below `pair_q` even at the current price, there is no completion path and the mode adds nothing to the heavy side.
- **LATE_COMPLETION and LATE** reuse phased=1 exactly:
  - LATE_COMPLETION places only the floor-improving COMPLETE, and the residual is otherwise held.
  - LATE places nothing.
- **Unchanged:** the any-subset reservation, the downside budget, maker-only orders, `_place` and every executor cap.

## Training-only selection (lat 2 s, qshare 0.5, 1213 training windows)
| pair_q | margin_early | $/w | fills/w |
|---|---|---|---|
| 0.25 | 0.05 / 0.10 / 0.20 | -0.201 / -0.223 / -0.216 | 16.4 / 15.4 / 13.4 |
| 0.50 | 0.05 / 0.10 / 0.20 | -0.176 / -0.186 / -0.176 | 14.3 / 13.1 / 11.1 |
| 0.75 | 0.05 / 0.10 / 0.20 | -0.144 / **-0.117** / -0.000 | 11.1 / 9.0 / 0.01 |

**Rule:** take the best mean among settings with meaningful activity (at least 1 fill per window). The (0.75, 0.20) setting is degenerate: 0.02 orders per window, so the mode does nothing. **Chosen: pair_q=0.75, pair_margin_early=0.10** (the module defaults).

## Held-out (809 windows, identical limits and sizing)
| lat | policy | $/w [95% CI] | matched profit $/w | unmatched settlement $/w | capital $/w | completion | losing | worst | max unmatched | placed/filled/cancelled per w |
|---|---|---|---|---|---|---|---|---|---|---|
| 2 | unphased | -0.059 [-0.072,-0.045] | +0.105 | -0.164 | 0.48 | 0.61 | 276 | -0.43 | 2.23 | 19.6/2.0/18.8 |
| 2 | phased=1 | -0.212 [-0.231,-0.192] | -0.051 | -0.161 | 2.59 | 0.90 | 434 | -0.60 | 4.35 | 50.1/13.9/44.4 |
| 2 | phased=2 | -0.112 [-0.128,-0.097] | -0.001 | -0.111 | 1.37 | 0.90 | 349 | -0.60 | 2.00 | 22.5/8.2/19.1 |
| 5 | unphased | -0.074 [-0.089,-0.059] | +0.092 | -0.166 | 0.57 | 0.65 | 283 | -0.43 | 2.00 | 11.4/2.4/11.2 |
| 5 | phased=1 | -0.214 [-0.234,-0.192] | -0.029 | -0.185 | 1.85 | 0.84 | 431 | -0.60 | 5.66 | 30.2/9.7/29.2 |
| 5 | phased=2 | -0.124 [-0.138,-0.109] | -0.007 | -0.117 | 1.04 | 0.86 | 407 | -0.60 | 2.00 | 14.8/6.0/14.3 |

**Paired differences** (block bootstrap, 95%):

| Comparison | lat 2 | lat 5 |
|---|---|---|
| phased2 − phased1 | +0.100 [+0.085, +0.115] | +0.091 [+0.076, +0.106] |
| phased2 − unphased | -0.053 [-0.070, -0.037] | -0.050 [-0.067, -0.031] |

**Sensitivity on held-out (lat 2, margin 0.10, not used for selection):**

| pair_q | $/w | matched profit | completion |
|---|---|---|---|
| 0.5 | -0.195 | -0.028 | 0.90 |
| 0.25 | -0.226 | -0.067 | 0.92 |

**Reading.**
- PAIR beats phased=1 but still loses money in simulation, and it is worse than unphased.
- Matched pairs are about break-even (matched profit ≈ 0). Most of the loss is unmatched settlement.
- No profitability is shown. No accumulation rule is established.
