# L5 BTC5m: whole-position completion, variants A/B/C (2026-12-04)

**Status: DEV ONLY. Nothing here was deployed, armed or configured.** The live campaign (service l5-btc5m-live, deployment e38cf464, SHA 99e4a7bc3) was only read through its logs.

**Labels.** "A actual" is venue-confirmed fills and venue settlement arithmetic. A settled window is not the same as realized profit: it becomes realized only once the venue credits the redemption. Every B/C figure is a **counterfactual replay** and is never realized. Windows whose winner was not available from the venue are marked `last_recorded_mid` (inferred). When a position pays the same either way, the winner does not change A's P&L, but it can change B/C's.

## Code (branch `dev/l5-btc5m-whole-position-completion`, based on 99e4a7bc3)

- `src/l5_whole_position.py`: pure whole-position logic. It values the position by its fee-adjusted settlement payoffs, `payoff_if_up/down = qty_side - total_cost(incl. fees)`, and checks every fill subset of resting orders (2^n vertices, n <= 8, fails closed above that).
- `src/l5_btc5m_controller.py`: `decide()` now wraps `_decide_legacy()`. The wrapper post-processes the result only when `L5_BTC5M_WHOLE_POSITION_MODE` is `STRICT` (B) or `TRAJECTORY` (C). If the variable is absent or has any other value (A), the result is byte-identical to the legacy decision. The wrapper also leaves the result untouched when the legacy hold means "do not trade": book stale or unusable, a venue-constraint hold, unreadable inputs, or window over. It drops back to legacy if any order would fail `_crossing_admitted`.
- `src/l5_btc5m_execution.py`: `completion_taker_fault(..., position=)`. With the flag on, the executor replaces only the per-pair economics tests (`TAKER_PAIR_NOT_PROFITABLE`, `..._AT_VENUE_FEE`, and the dearest-lot/average basis) with the whole-position test. That test uses the executor's own ledger inventory (fees included), the worst executable price (walked depth plus slippage) and the venue fee coefficient (floor 0.11). Unchanged and still enforced: depth walk with the 0.25 haircut, book staleness, `COMPLETION_EXCEEDS_HELD`, `COMPLETION_ALREADY_WORKING`, and the taker notional cap.
- Hard limits are untouched: the $0.10 max taker order (`TAKER_COMPLETION_MAX_USD`; the layer's own taker sizing is also capped at $0.10), the aggregate/window/side/unmatched/loss caps, ownership, reconciliation, the watchdog and the envelope. There is no taker entry, because a cross is only ever a `STRADDLE_COMPLETION` and still needs the existing `taker_completion_only` / `taker_allowed` grant.
- Tests: `tests/test_l5_whole_position.py` has 22 tests and includes the 1505z case. Harness: `scripts/l5_btc5m_whole_position_replay.py` and `scripts/l5_btc5m_whole_position_report.py`.

### Variant rules

| | completion | extends once paired |
|---|---|---|
| A (OFF) | legacy per-pair caps | legacy |
| B STRICT | If worst < margin: a taker on the side that wins less. It is the max-min quantity over all resting subsets, priced on the executable offer and depth (haircut 0.25), at the worst-point fee over [ask, limit], under the $0.10 cap. It is accepted only if worst after >= margin (0.0005) and worst improves. Otherwise a post-only completion at the own bid, under the same test. Legacy proposals on that side are replaced. | Flat/one-sided: legacy, unchanged, so accumulation is never stopped. Paired with worst < 0: only legs that hold or raise the worst over every subset (closes the heavy-side resting-quote bypass, the 1505z UP 0.30 rung). Paired with worst >= 0: no order whose any fill subset takes worst < 0. Last 60 s: no worst-lowering extends. |
| C TRAJECTORY | same as B | Same as B, except that once win/win the worst over subsets may dip to the EXISTING -0.02 allowance. This is allowed only if a taker recovery priced on the current recorded executable offer/depth, fee and $0.10 cap would lift the worst subset back to >= 0, with >= 30 s left. |

### Legacy pair-cost restrictions that conflict with whole-position economics, and how the candidate handles each (flag on)

| # | restriction (location at 99e4a7bc3) | conflict | candidate |
|---|---|---|---|
| 1 | `straddle_max_completed_pair_cost` maker cap: `_cpx = floor(cap - held_avg)` sets `RESTS_AT_CAP`/`NOT_QUOTED`, and `_pair_block` then gives `PAIR_COST_ABOVE_CAP` (controller ~2063-2085, ~2369) | prices one pair vs held average; at 1505z it rested DOWN at 0.71 while the executable price was 0.76 | The whole-position completion replaces that side's legacy proposals. The cap still governs legacy legs that are not replaced. |
| 2 | `_completion_cross` `OFFER_ABOVE_CEILING` / `NO_MARGIN_OVER_RESTING` / `PAIR_ABOVE_TARGET_ALL_IN` (~1820-1870) | crossing allowed only below the per-pair ceiling | bypassed for the whole-position taker. Its economics are the two settlement payoffs. |
| 3 | `trajectory_quantity` `TRAJECTORY_PAIR_COST_ABOVE_CAP` (partner planned at `0.96 - k`) (~1523) | sizing refuses a leg whose hypothetical pair is > 0.96 even if the whole position stays positive | Left in place for legacy sizing. Completion is no longer routed through it, and B/C judge extends on subset payoffs. |
| 4 | executor `taker_completion_ok(basis_px, worst)` gives `TAKER_PAIR_NOT_PROFITABLE`, plus the venue-fee repeat, using DEAREST-lot/average basis (~1440-1520) | marginal basis, not whole position (audit finding 3) | Replaced by `l5_whole_position.taker_fault` on the ledger position, only when the flag is on. |
| 5 | `COMPLETION_PAIR_COST_MAX = 0.90` clamp on `L5_BTC5M_COMPLETION_PAIR_COST` (execution ~331-361, 1228-1235) | legacy completion budget | Unchanged (it bounds legacy completion only). It is not used by whole-position completion. |
| 6 | `straddle_pair_ceiling` sum-of-quotes `PAIR_ABOVE_CEILING` (controller ~2092) | quotes both legs as a pair | unchanged (entry quoting) |
| 7 | `_completion_cross` / `hedge_block` `PAIR_ABOVE_TARGET` (~2746, ~3106) | per-pair targets | unchanged; superseded for completion by #1 |
| 8 | `_lock_protect` + `trajectory_floor` one-dip (~1452-1520) | protects only orders it sizes; the resting-quote path could add heavy-side legs | B/C apply subset checks to **every** non-completion BUY. |
| 9 | `pmus_l5_payoff.buy_plan` HOLD `negative_edge_not_a_hedge` (seen as `PAYOFF_NO_QUANTITY` at 1505z 15:07:33-43) | mid-edge test refuses completions bought above mid | The whole-position completion bypasses it; its admission is worst >= margin after fees. |


Generated 2026-12-04T15:34Z from Railway logs (read-only).

## Fidelity gate: variant A fill model vs venue order records

| window | live orders (non-rejected) | post-only rejects | actually filled | optimistic TP/FP/FN/TN | queue-aware TP/FP/FN/TN |
|---|---|---|---|---|---|
| 1405z | 24 | 6 | 15 | 9/2/6/7 | 6/1/9/8 |
| 1410z | 1 | 1 | 0 | 0/0/0/1 | 0/0/0/1 |
| 1505z | 21 | 7 | 15 | 9/1/6/5 | 4/1/11/5 |
| 1510z | 29 | 15 | 25 | 14/2/11/2 | 14/1/11/3 |
| 1515z | 5 | 4 | 3 | 1/0/2/2 | 0/0/3/2 |
| 1520z | 14 | 7 | 11 | 3/0/8/3 | 3/0/8/3 |
| 1525z | 14 | 7 | 12 | 7/1/5/1 | 6/1/6/1 |
| 1530z | 0 | 0 | 0 | 0/0/0/0 | 0/0/0/0 |

- optimistic: match 64/108 = 59%; recall of real fills 43/81 = 53%

- queue: match 56/108 = 52%; recall of real fills 33/81 = 41%

## Variant A replay vs venue (inventory and settlement)

| window | A replay inventory | venue-reconciled inventory | A replay P&L | venue settlement_pnl | tail fills added |
|---|---|---|---|---|---|
| 1405z | UP 0.28/0.2220 DN 0.36/0.0456 | UP 0.28/0.2220 DN 0.36/0.0456 | +0.0124 | None | 0 |
| 1410z | UP 0/0 DN 0/0 | UP 0/0 DN 0/0 | +0.0000 | None | 0 |
| 1505z | UP 0.38/0.094100 DN 0.32/0.235700 | UP 0.38/0.094100 DN 0.32/0.235700 | -0.0098 | -0.009800 | 0 |
| 1510z | UP 0.48/0.213200 DN 0.48/0.242100 | UP 0.48/0.213200 DN 0.48/0.242100 | +0.0247 | 0.024700 | 1 |
| 1515z | UP 0.05/0.048500 DN 0.31/0.003600 | UP 0.05/0.048500 DN 0.31/0.003600 | -0.0021 | -0.002100 | 0 |
| 1520z | UP 0.45/0.104800 DN 0.45/0.294200 | UP 0.45/0.104800 DN 0.45/0.294200 | +0.0510 | None | 0 |
| 1525z | UP 0.32/0.097200 DN 0.23/0.141700 | UP 0.32/0.097200 DN 0.23/0.141700 | -0.0089 | -0.008900 | 0 |
| 1530z | UP 0.08/0.030400 DN 0/0 | UP None/None DN None/None | -0.0304 | None | 0 |

### Aggregate, taker fee coef 0.095

| variant | P&L (settle, after modelled fees) | residual losses | losing win. | worst win. | win/win est/kept/lost (by t<=270) | fills (cf) | P&L from cf fills | capital $ | qty bought | worst-case exposure |
|---|---|---|---|---|---|---|---|---|---|---|
| A/pessimistic | +0.0369 | -0.0512 | 4/8 | -0.0304 | 6/3/3 (2) | 82 (0) | +0.0000 | 1.7731 | 4.19 | -0.0497 |
| B/pessimistic **UNDER-TRADES** | -0.0104 | -0.0304 | 1/8 | -0.0304 | 5/5/0 (5) | 11 (0) | +0.0000 | 0.3804 | 0.82 | -0.0497 |
| B/queue **UNDER-TRADES** | -0.0196 | -0.0304 | 1/8 | -0.0304 | 5/5/0 (5) | 16 (1) | -0.0090 | 0.4296 | 1.02 | -0.0497 |
| B/optimistic **UNDER-TRADES** | -0.0196 | -0.0304 | 1/8 | -0.0304 | 5/5/0 (5) | 16 (1) | -0.0090 | 0.4296 | 1.02 | -0.0497 |
| C/pessimistic | +0.0338 | -0.0304 | 1/8 | -0.0304 | 5/4/1 (4) | 58 (4) | -0.0033 | 1.0762 | 2.37 | -0.0497 |
| C/queue | +0.0135 | -0.0456 | 2/8 | -0.0304 | 5/4/1 (4) | 68 (6) | -0.0132 | 1.2165 | 2.71 | -0.0497 |
| C/optimistic | +0.0135 | -0.0456 | 2/8 | -0.0304 | 5/4/1 (4) | 68 (6) | -0.0132 | 1.2165 | 2.71 | -0.0497 |

### Aggregate, taker fee coef 0.07

| variant | P&L (settle, after modelled fees) | residual losses | losing win. | worst win. | win/win est/kept/lost (by t<=270) | fills (cf) | P&L from cf fills | capital $ | qty bought | worst-case exposure |
|---|---|---|---|---|---|---|---|---|---|---|
| A/pessimistic | +0.0369 | -0.0512 | 4/8 | -0.0304 | 6/3/3 (2) | 82 (0) | +0.0000 | 1.7731 | 4.19 | -0.0497 |
| B/pessimistic **UNDER-TRADES** | -0.0104 | -0.0304 | 1/8 | -0.0304 | 5/5/0 (5) | 11 (0) | +0.0000 | 0.3804 | 0.82 | -0.0497 |
| B/queue **UNDER-TRADES** | -0.0196 | -0.0304 | 1/8 | -0.0304 | 5/5/0 (5) | 16 (1) | -0.0090 | 0.4296 | 1.02 | -0.0497 |
| B/optimistic **UNDER-TRADES** | -0.0196 | -0.0304 | 1/8 | -0.0304 | 5/5/0 (5) | 16 (1) | -0.0090 | 0.4296 | 1.02 | -0.0497 |
| C/pessimistic | +0.0342 | -0.0304 | 1/8 | -0.0304 | 5/4/1 (4) | 58 (4) | -0.0029 | 1.0758 | 2.37 | -0.0497 |
| C/queue | +0.0140 | -0.0455 | 2/8 | -0.0304 | 5/4/1 (4) | 68 (6) | -0.0127 | 1.2160 | 2.71 | -0.0497 |
| C/optimistic | +0.0140 | -0.0455 | 2/8 | -0.0304 | 5/4/1 (4) | 68 (6) | -0.0127 | 1.2160 | 2.71 | -0.0497 |

## Per window (P&L after modelled fees)

| window | winner (source) | blocked/unlogged s | A actual P&L | B pess | B queue | B opt | C pess | C queue | C opt | A fills | B fills | C fills (pess) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1405z | UP (last_recorded_mid) | 0.0 | +0.0124 | +0.0098 | +0.0006 | +0.0006 | +0.0015 | +0.0015 | +0.0015 | 15 | 2 | 14 |
| 1410z | DOWN (last_recorded_mid) | 12.9 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | 0 | 0 | 0 |
| 1505z | DOWN (venue_settlement_pnl) | 0.0 | -0.0098 | +0.0006 | +0.0006 | +0.0006 | +0.0052 | -0.0152 | -0.0152 | 15 | 2 | 3 |
| 1510z | DOWN (last_recorded_mid) | 11.6 | +0.0247 | +0.0032 | +0.0032 | +0.0032 | +0.0395 | +0.0395 | +0.0395 | 25 | 2 | 22 |
| 1515z | UP (venue_settlement_pnl) | 206.8 | -0.0021 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | 3 | 0 | 0 |
| 1520z | DOWN (last_recorded_mid) | 0.0 | +0.0510 | +0.0036 | +0.0036 | +0.0036 | +0.0092 | +0.0092 | +0.0092 | 11 | 2 | 9 |
| 1525z | DOWN (venue_settlement_pnl) | 20.2 | -0.0089 | +0.0028 | +0.0028 | +0.0028 | +0.0088 | +0.0088 | +0.0088 | 12 | 2 | 9 |
| 1530z | DOWN (last_recorded_mid) | 170.8 | -0.0304 | -0.0304 | -0.0304 | -0.0304 | -0.0304 | -0.0304 | -0.0304 | 1 | 1 | 1 |

## Legacy orders refused by B/C (pessimistic)

| variant | refusal | count |
|---|---|---|
| B | WIN_WIN_PROTECT | 69 |
| B | END_OF_WINDOW_NO_EXTEND | 12 |
| B | REPLACED_BY_CF_COMPLETION | 11 |
| C | PAIRED_LOSING_NO_DEEPEN | 12 |
| C | END_OF_WINDOW_NO_EXTEND | 11 |
| C | REPLACED_BY_CF_COMPLETION | 9 |
| C | RECOVERY_NOT_CREDIBLE | 3 |
| C | TRAJECTORY_DIP_EXCEEDED | 1 |

## Executable whole-position recoveries not taken by legacy (actual inventory)

23 steps

| window | utc | t s | side | exec ask | displayed own depth | qty | fee/sh | payoffs before (UP/DN) | after | legacy why | side refusals | supported by next recorded step |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1405z | 14:06:04 | 64.62 | DOWN | 0.2500 | 78.7000 | 0.02 | 0.0178 | 0.0186/-0.0014 | 0.0132/0.0132 | HEAVY_SIDE_BELOW_COST | {"DOWN": null, "UP": "HEAVY_SIDE_BELOW_COST"} | True |
| 1405z | 14:06:09 | 69.79 | DOWN | 0.2500 | 1060.0000 | 0.02 | 0.0178 | 0.0186/-0.0014 | 0.0132/0.0132 | HEAVY_SIDE_BELOW_COST | {"DOWN": null, "UP": "HEAVY_SIDE_BELOW_COST"} | False |
| 1405z | 14:06:15 | 74.91 | DOWN | 0.3100 | 19.5400 | 0.02 | 0.0203 | 0.0186/-0.0014 | 0.0120/0.0120 | HEAVY_SIDE_BELOW_COST | {"DOWN": null, "UP": "HEAVY_SIDE_BELOW_COST"} | True |
| 1405z | 14:06:20 | 80.03 | DOWN | 0.2200 | 1162.0400 | 0.02 | 0.0163 | 0.0186/-0.0014 | 0.0139/0.0139 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1405z | 14:06:25 | 85.16 | DOWN | 0.2200 | 1538.7600 | 0.02 | 0.0163 | 0.0186/-0.0014 | 0.0139/0.0139 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1405z | 14:06:37 | 97.22 | DOWN | 0.2700 | 1137.1400 | 0.02 | 0.0187 | 0.0192/-0.0008 | 0.0134/0.0134 | REQUOTE_CANCEL_PENDING | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "HEAVY_SIDE_BELOW_COST"} | True |
| 1405z | 14:06:42 | 102.53 | DOWN | 0.2000 | 15.0000 | 0.02 | 0.0152 | 0.0192/-0.0008 | 0.0149/0.0149 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1405z | 14:07:07 | 126.83 | DOWN | 0.0800 | 1137.0000 | 0.02 | 0.0070 | 0.0168/-0.0032 | 0.0151/0.0151 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1405z | 14:07:12 | 132.12 | DOWN | 0.0500 | 1225.1900 | 0.02 | 0.0045 | 0.0168/-0.0032 | 0.0157/0.0157 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1405z | 14:07:17 | 137.26 | DOWN | 0.0400 | 3264.8100 | 0.02 | 0.0036 | 0.0168/-0.0032 | 0.0159/0.0159 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1405z | 14:07:45 | 165.26 | DOWN | 0.1000 | 15.0000 | 0.02 | 0.0086 | 0.0168/-0.0032 | 0.0146/0.0146 | REQUOTE_CANCEL_PENDING | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | False |
| 1405z | 14:07:50 | 170.52 | DOWN | 0.1500 | 1089.0500 | 0.02 | 0.0121 | 0.0168/-0.0032 | 0.0136/0.0136 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1505z | 15:07:33 | 152.56 | UP | 0.2500 | 1194.4500 | 0.02 | 0.0178 | -0.009000/0.011000 | 0.0056/0.0056 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | True |
| 1505z | 15:07:38 | 158.07 | UP | 0.1900 | 1086.0000 | 0.02 | 0.0146 | -0.009000/0.011000 | 0.0069/0.0069 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | True |
| 1505z | 15:07:43 | 163.49 | UP | 0.1500 | 1057.4100 | 0.02 | 0.0121 | -0.009000/0.011000 | 0.0078/0.0078 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | False |
| 1505z | 15:08:20 | 200.32 | DOWN | 0.7600 | 162.0000 | 0.06 | 0.0173 | 0.050200/-0.009800 | 0.0036/0.0036 | REQUOTE_CANCEL_PENDING | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "HEAVY_SIDE_BELOW_COST"} | False |
| 1510z | 15:10:58 | 56.89 | UP | 0.3700 | 456.3400 | 0.01 | 0.0221 | -0.004500/0.015500 | 0.0016/0.0116 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | False |
| 1510z | 15:11:03 | 63.52 | UP | 0.4000 | 251.0000 | 0.01 | 0.0228 | -0.004500/0.015500 | 0.0013/0.0113 | HEAVY_SIDE_BELOW_COST | {"DOWN": "HEAVY_SIDE_BELOW_COST", "UP": null} | True |
| 1510z | 15:13:00 | 179.67 | DOWN | 0.3500 | 265.6300 | 0.03 | 0.0216 | 0.031900/-0.008100 | 0.0208/0.0108 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | False |
| 1510z | 15:13:29 | 209.75 | DOWN | 0.3800 | 363.6500 | 0.05 | 0.0224 | 0.039500/-0.010500 | 0.0194/0.0194 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1510z | 15:13:35 | 214.9 | DOWN | 0.1800 | 28.0400 | 0.04 | 0.0140 | 0.039500/-0.010500 | 0.0317/0.0217 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | True |
| 1525z | 15:26:03 | 62.64 | DOWN | 0.5500 | 531.8700 | 0.05 | 0.0235 | 0.032800/-0.017200 | 0.0041/0.0041 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | False |
| 1525z | 15:29:14 | 254.26 | UP | 0.2300 | 80.0000 | 0.02 | 0.0168 | -0.005200/0.014800 | 0.0099/0.0099 | STRADDLE_COMPLETING_CROSS | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | True |


## Replay rules and caveats

- **Data.** Only recorded executable data is used: `depth_at_decision` top of book at each ~5 s `L5_BTC5M_STEP` (YES bid and ask with displayed shares; DOWN's own ask is 1 - YES bid with the YES bid's size). On top of that: the recorded placements, cancels and fills; the venue order records in `L5_BTC5M_SESSION_REPORT`; and the venue `settlement_pnl` from `L5_BTC5M_MIDWINDOW_SETTLEMENT`. No deeper rungs were logged, so the depth walk is a single level with a 0.25 haircut.
- **Actual orders under B/C.** A live order that B/C would also have placed is credited with exactly its live fills. Dropped orders get nothing. **The replay cannot generate the new legacy legs** the controller would have placed from a different counterfactual state, so B/C accumulation and fill counts are lower bounds. This is why B in particular looks so small.
- **Counterfactual taker.** It is decided on step i's book. It fills only if the next recorded step's own ask is <= its limit and the displayed size x 0.25 >= qty. It is charged at the limit plus coef x p(1-p). Otherwise it is void. This is pessimistic: a real IOC would execute on the decision-step book within milliseconds. The 1505z 15:08:20 DOWN 0.76 completion is **not** credited, because the next step's DOWN ask was 0.86.
- **Counterfactual maker**, three ways:
  - optimistic: fills when a later own ask <= its price;
  - queue-aware: fills when a later own ask < its price, or own ask == its price with zero queue ahead (it improved the bid); queue ahead is the recorded own-bid shares at that price when placed, joining at the back;
  - pessimistic: never fills.
  The fidelity gate shows this model is weak on live orders (about 52-59% match). Any P&L that depends on counterfactual maker fills is low-confidence.
- **Fees.** Maker fees were 0.0000 at venue rounding. Taker fees are modelled at coef 0.095, with 0.07 as a sensitivity run; they are never assumed zero. The executor itself uses the venue coefficient with a 0.11 floor.
- **Settlement winner.** The winner comes from venue `settlement_pnl` matched to the actual final payoffs. When the venue figure is absent, or the actual position paid the same either way (1510z, 1520z), it comes from the last recorded mid and is labelled `last_recorded_mid`. Labelled windows make B/C P&L conditional on that inference; A's P&L is unaffected when its payoffs were equal.
- **Blocked or unlogged time** is shown per window. 1515z lost about 140 s+ to the account-attestation block, and 1530z about 170 s. Neither controller is credited or blamed for those seconds.
- **Win/win** is reported established (at any step), kept at close, and held at t <= 270 s. A close-time balancing fill (1510z) counts as kept at close, but it may be luck.
- **Settled is not realized.** A's figures are venue settlement arithmetic on confirmed fills. They are realized only once the redemption is credited. B and C are counterfactual and never realized.
