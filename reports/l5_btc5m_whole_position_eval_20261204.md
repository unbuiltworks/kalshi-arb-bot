# L5 BTC5m: whole-position completion, variants A/B/C/D/D'/E (2026-12-04)

**Status: DEV ONLY. Nothing here was deployed, armed or configured.** The live campaign (service l5-btc5m-live, deployment e38cf464, SHA 99e4a7bc3) was only read through its logs.

**Labels.** "A actual" is venue-confirmed fills and venue settlement arithmetic. A settled window is not the same as realized profit: it becomes realized only once the venue credits the redemption. Every B/C/D/D'/E figure is a **counterfactual replay** and is never realized. Windows without a venue settlement (L5_LIVE_SETTLED, VENUE_SETTLEMENT_PX) are UNSCORED: they are excluded from every total and listed separately. No winner is inferred. When a position pays the same either way, the winner does not change A's P&L, but it can change B/C's.

## Code (branch `claude/l5-btc5m-whole-position-1796399132`, based on 99e4a7bc3)

- `src/l5_whole_position.py`: pure whole-position logic. It values the position by its fee-adjusted settlement payoffs, `payoff_if_up/down = qty_side - total_cost(incl. fees)`, and checks every fill subset of resting orders (2^n vertices, n <= 8, fails closed above that).
- `src/l5_btc5m_controller.py`: `decide()` now wraps `_decide_legacy()`. The wrapper post-processes the result only when `L5_BTC5M_WHOLE_POSITION_MODE` is `STRICT` (B), `TRAJECTORY` (C), `COMPLETION_ONLY` (D), `COMPLETION_REPLAN` (D', corrected D) or `RECOVERY_GUARD` (E). If the variable is absent or has any other value (A), the result is byte-identical to the legacy decision. The wrapper also leaves the result untouched when the legacy hold means "do not trade": book stale or unusable, a venue-constraint hold, unreadable inputs, or window over. It drops back to legacy if any order would fail `_crossing_admitted`.
- `src/l5_btc5m_execution.py`: `completion_taker_fault(..., position=)`. With the flag on, the executor replaces only the per-pair economics tests (`TAKER_PAIR_NOT_PROFITABLE`, `..._AT_VENUE_FEE`, and the dearest-lot/average basis) with the whole-position test. That test uses the executor's own ledger inventory (fees included), the worst executable price (walked depth plus slippage) and the venue fee coefficient (floor 0.11). Unchanged and still enforced: depth walk with the 0.25 haircut, book staleness, `COMPLETION_EXCEEDS_HELD`, `COMPLETION_ALREADY_WORKING`, and the taker notional cap.
- Hard limits are untouched: the $0.10 max taker order (`TAKER_COMPLETION_MAX_USD`; the layer's own taker sizing is also capped at $0.10), the aggregate/window/side/unmatched/loss caps, ownership, reconciliation, the watchdog and the envelope. There is no taker entry, because a cross is only ever a `STRADDLE_COMPLETION` and still needs the existing `taker_completion_only` / `taker_allowed` grant.
- Tests: `tests/test_l5_whole_position.py` (32, incl. 1505z/1510z/1540z E scenarios) and `tests/test_l5_whole_position_replan.py` (32: the 21 recorded ACTIONABLE completion steps of 12-04 0335z/0415z/1505z/1525z, cancel latency, liquidity loss before the cross, partial and late full fill of the cancelled order, 0.11 fee-floor borderline at 1525z t91, executor-constant drift). Harness: `scripts/l5_btc5m_whole_position_replay.py` and `scripts/l5_btc5m_whole_position_report.py`.

### Variant rules

| | completion | extends once paired |
|---|---|---|
| A (OFF) | legacy per-pair caps | legacy |
| B STRICT | If worst < margin: a taker on the side that wins less. It is the max-min quantity over all resting subsets, priced on the executable offer and depth (haircut 0.25), at the worst-point fee over [ask, limit], under the $0.10 cap. It is accepted only if worst after >= margin (0.0005) and worst improves. Otherwise a post-only completion at the own bid, under the same test. Legacy proposals on that side are replaced. | Flat/one-sided: legacy, unchanged, so accumulation is never stopped. Paired with worst < 0: only legs that hold or raise the worst over every subset (closes the heavy-side resting-quote bypass, the 1505z UP 0.30 rung). Paired with worst >= 0: no order whose any fill subset takes worst < 0. Last 60 s: no worst-lowering extends. |
| D COMPLETION_ONLY | same completion as B | legacy accumulation, exactly as A |
| D' COMPLETION_REPLAN (corrected D) | as D, planned at the executor's fee floor (0.11) and slippage (1 tick). If the completion fails only because the light side's own resting order is counted as possibly filling with the taker: CANCEL it this step and place nothing; while the cancel is unconfirmed it stays counted and nothing is placed; after venue confirmation, re-plan from the reconciled inventory (any late/partial fill included) on a fresh book. | legacy accumulation, exactly as A (except the hold steps) |
| E RECOVERY_GUARD | as D | adds allowed if they keep the guarantee, or are openings, or their edge vs mid pays for the guarantee they spend (recovery priced on executable offer/depth/fee/cap, time-scaled) |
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

## FINAL comparison, campaign 1405z–1700z (2026-12-04)

The campaign hard-stopped at 17:05Z. Logs were read through 17:05:10Z: deployment e38cf464, plus the service view after the disarm. Venue resolutions come from L5_LIVE_SETTLED (VENUE_SETTLEMENT_PX), and 1700z settled DOWN at 17:06:00Z.

**Scoring.**
- **25 venue-settled windows are scored.**
- **UNSCORED:** 1410z, which had no venue figure and no fills.
- **Counterfactuals:** every C/D/D'/E figure is a counterfactual replay, never realized.
- **A:**
  - "A actual" is the replay of the venue-confirmed fills. It matches venue reconciliation.
  - It charges the modelled taker fee on A's own crosses (19 takers, 0.0079 at coefficient 0.095), so that A and the variants are compared on the same fee basis. The venue printed a commission of 0.0000 on these crosses.
  - A on the venue's own settlement figures is **+0.0420**. The 20 windows with a MIDWINDOW figure use it, and the rest use the replay.

### Headline (coefficient 0.095, scored windows)

| variant | net P&L, **pessimistic** maker rule (primary) | queue-aware | optimistic | residual losses (pess.) | losing windows | worst window | win/win est/kept/lost | fills (cf) | capital $ | takers | taker fees | worst-case exposure |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A actual | **+0.0350** | – | – | −0.2216 | 10/25 | −0.0468 | 17/9/8 | 209 (0) | 4.2550 | 19 | 0.0079 | −0.0618 |
| B (rejected reference, under-trades) | +0.0165 | −0.0311 | −0.0311 | −0.1627 | 4/25 | −0.0468 | 18/17/1 | 56 (3) | 1.7535 | 6 | 0.0022 | −0.0618 |
| C | +0.0097 | −0.0771 | −0.0771 | −0.2106 | 9/25 | −0.0468 | 18/11/7 | 164 (14) | 3.2603 | 25 | 0.0098 | −0.0618 |
| D | +0.0845 | −0.0848 | −0.0848 | −0.2334 | 12/25 | −0.0468 | 18/7/11 | 207 (15) | 4.2655 | 28 | 0.0157 | −0.1249 |
| **D' (corrected D)** | **+0.1058** | **+0.0091** | +0.0090 | −0.2358 | 11/25 | −0.0468 | 19/9/10 | 203 (21) | 4.2942 | 36 | 0.0259 | −0.0931 |
| E (under-trades) | −0.0344 | −0.0851 | −0.0851 | −0.2325 | 8/25 | −0.0553 | 18/12/6 | 121 (10) | 3.1344 | 12 | 0.0099 | −0.1340 |

At coefficient 0.07 (pessimistic): A +0.0372, C +0.0307, D +0.0904, D' +0.1004, E −0.0302.

### Reading

1. **D' beats A only under the pessimistic maker rule.**
   - Pessimistic (primary): +0.1058 vs +0.0350, Δ +0.0708.
   - Queue-aware: +0.0091 vs +0.0350, Δ −0.0259. When counterfactual maker completions are allowed to fill, they fill on adverse moves.
   - **The sign of D' − A therefore depends on the fill model,** and the fill model is the weakest part of the harness (fidelity gate: queue-aware matches about 52% of A's real maker fills).
   - D has the same pattern, more strongly: +0.0845 pessimistic and −0.0848 queue-aware.
2. **D' does not reduce the tail or the residual losses.**
   - The worst window (1620z −0.0468), 1545z/1550z (−0.0448/−0.0459) and 1630z (−0.0252) are identical in every variant. They are single-leg trend losses with no decision-time completion.
   - Residual losses: −0.2358 vs A's −0.2216.
   - Win/win kept: 9 of 19 vs A's 9 of 17.
   - D' takes more taker risk: 36 takers and 0.0259 in fees vs A's 19 and 0.0079.
3. **E is not recommended.** It is worse than A under every fill rule: −0.0344 pessimistic and −0.0851 queue-aware. Its higher win/win rate comes from trading less (121 fills vs 209), not from better economics.
4. **B stays rejected.** It trades about a quarter as much as A (56 fills vs 209) and nets less.
5. **Dependence on hypothetical fills.**
   - D' makes 21 counterfactual fills (taker completions charged at the limit, filling only if the next recorded ask is at or below it with depth × 0.25).
   - The replan cancel is assumed confirmed at the next step (about 5 s). Recorded confirmations took 5–42 s.
   - The pessimistic headline already gives counterfactual makers zero fills, so the remaining hypothetical part of D' is its taker fills and the confirmation timing.

### D' vs A by window (pessimistic, coefficient 0.095)

| window | winner | A actual | D' | Δ | D' replans | note |
|---|---|---|---|---|---|---|
| 1405z | UP | +0.0123 | −0.0049 | −0.0172 | 3 | 3 live orders cancelled for replan, 2 held placements; legacy accumulation diverged |
| 1505z | DOWN | −0.0098 | −0.0192 | −0.0094 | 3 | completion captured, yet net worse than A and D (path differs after the 3 cancels) |
| 1510z | UP | +0.0225 | +0.0387 | +0.0162 | 1 | |
| 1515z | UP | −0.0021 | −0.0021 | 0 | 0 | |
| 1520z | DOWN | +0.0510 | +0.0510 | 0 | 1 | |
| 1525z | DOWN | −0.0092 | +0.0049 | +0.0141 | 1 | §9 ACTIONABLE completion captured |
| 1530z | DOWN | +0.0032 | +0.0032 | 0 | 0 | |
| 1535z | UP | +0.0014 | +0.0014 | 0 | 0 | |
| 1540z | UP | +0.0118 | −0.0016 | −0.0134 | 1 | |
| 1545z | DOWN | −0.0448 | −0.0448 | 0 | 0 | single-leg trend loss |
| 1550z | UP | −0.0459 | −0.0459 | 0 | 0 | single-leg trend loss |
| 1555z | DOWN | +0.0006 | +0.0312 | +0.0306 | 0 | no replan; its taker completion replaced 3 live light-side fills that settled losing (D replaced 2) |
| 1600z | UP | +0.0009 | +0.0041 | +0.0032 | 1 | |
| 1605z | UP | +0.0263 | +0.0281 | +0.0018 | 0 | |
| 1610z | UP | +0.0268 | +0.0259 | −0.0009 | 0 | |
| 1615z | DOWN | −0.0104 | +0.0139 | +0.0243 | 0 | |
| 1620z | DOWN | −0.0468 | −0.0468 | 0 | 0 | single-leg trend loss |
| 1625z | UP | −0.0136 | −0.0136 | 0 | 3 | replans did not convert |
| 1630z | DOWN | −0.0252 | −0.0252 | 0 | 0 | single leg |
| 1635z | UP | +0.0057 | +0.0005 | −0.0052 | 2 | |
| 1640z | DOWN | +0.0477 | +0.0477 | 0 | 0 | single leg, won |
| 1645z | UP | +0.0068 | −0.0179 | −0.0247 | 5 | 5 replans cancelled 6 live orders |
| 1650z | UP | +0.0138 | +0.0177 | +0.0039 | 1 | |
| 1655z | DOWN | +0.0259 | +0.0734 | +0.0475 | 1 | |
| 1700z | DOWN | −0.0138 | −0.0138 | 0 | 0 | |
| **total** | | **+0.0350** | **+0.1058** | **+0.0708** | 28 | |

- **Concentration:** D' gains in 10 windows and loses in 7.
- **Three windows (1555z, 1615z, 1655z) give +0.1024,** which is more than the whole net difference.
- **The replan helps or hurts depending on what the held legacy legs would have done:** see 1405z and 1645z.
- **Sample size:** n = 25. This is not enough evidence to call D' superior. It is evidence that the corrected completion path works mechanically (tests) and does not worsen the tail.


**1555z reconciliation.** Venue resolution DOWN (L5_LIVE_SETTLED yes_value 0.0000, VENUE_SETTLEMENT_PX, logged 16:00:50Z). The live settlement_pnl is **+0.0010**, and that venue figure is A's actual result for 1555z. The earlier −0.0036 was the worse-outcome placeholder used while the window had no venue resolution, so it is withdrawn. The replay's +0.0006 is 0.0004 lower because it adds the modelled taker fee to cost. The venue settlement_pnl excludes commissions, which are reported on separate lines. The harness marks this as "MISMATCH vs pnl" for exactly that reason. It is not an inventory difference: the replayed quantities equal the venue's.

Generated 2026-12-04T17:08Z from Railway logs (read-only).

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
| 1530z | 4 | 3 | 2 | 1/0/1/2 | 1/0/1/2 |
| 1535z | 7 | 6 | 5 | 2/0/3/2 | 2/0/3/2 |
| 1540z | 25 | 11 | 21 | 8/1/13/3 | 8/0/13/4 |
| 1545z | 4 | 0 | 1 | 1/0/0/3 | 1/0/0/3 |
| 1550z | 3 | 2 | 1 | 1/0/0/2 | 1/0/0/2 |
| 1555z | 21 | 9 | 15 | 7/1/8/5 | 7/1/8/5 |
| 1600z | 11 | 3 | 10 | 6/0/4/1 | 6/0/4/1 |
| 1605z | 11 | 6 | 9 | 6/1/3/1 | 5/1/4/1 |
| 1610z | 4 | 1 | 3 | 2/0/1/1 | 2/0/1/1 |
| 1615z | 6 | 5 | 3 | 2/1/1/2 | 2/1/1/2 |
| 1620z | 4 | 0 | 1 | 1/0/0/3 | 1/0/0/3 |
| 1625z | 12 | 3 | 8 | 4/1/4/3 | 4/0/4/4 |
| 1630z | 4 | 1 | 1 | 1/0/0/3 | 1/0/0/3 |
| 1635z | 9 | 11 | 8 | 4/0/4/1 | 4/0/4/1 |
| 1640z | 2 | 1 | 1 | 1/0/0/1 | 1/0/0/1 |
| 1645z | 20 | 6 | 15 | 11/0/4/5 | 8/0/7/5 |
| 1650z | 8 | 2 | 7 | 3/0/4/1 | 3/0/4/1 |
| 1655z | 10 | 7 | 9 | 3/0/6/1 | 3/0/6/1 |
| 1700z | 11 | 3 | 8 | 6/0/2/3 | 6/0/2/3 |

- optimistic: match 177/284 = 62%; recall of real fills 113/209 = 54%

- queue: match 167/284 = 59%; recall of real fills 99/209 = 47%

## Variant A replay vs venue (inventory and settlement)

| window | A replay inventory | venue-reconciled inventory | A replay P&L | venue settlement_pnl | tail fills added |
|---|---|---|---|---|---|
| 1405z | UP 0.28/0.2220 DN 0.36/0.045690250 | UP 0.28/0.2220 DN 0.36/0.0456 | +0.0123 | None | 0 |
| 1410z | UP 0/0 DN 0/0 | UP 0/0 DN 0/0 | +0.0000 | None | 0 |
| 1505z | UP 0.38/0.094100 DN 0.32/0.235700 | UP 0.38/0.094100 DN 0.32/0.235700 | -0.0098 | -0.009800 | 0 |
| 1510z | UP 0.48/0.213200 DN 0.48/0.2443051400000 | UP 0.48/0.213200 DN 0.48/0.242100 | +0.0225 | 0.024700 | 1 |
| 1515z | UP 0.05/0.048500 DN 0.31/0.003600 | UP 0.05/0.048500 DN 0.31/0.003600 | -0.0021 | -0.002100 | 0 |
| 1520z | UP 0.45/0.104800 DN 0.45/0.294200 | UP 0.45/0.104800 DN 0.45/0.294200 | +0.0510 | None | 0 |
| 1525z | UP 0.32/0.0975465600000 DN 0.23/0.141700 | UP 0.32/0.097200 DN 0.23/0.141700 | -0.0092 | -0.008900 | 0 |
| 1530z | UP 0.08/0.030400 DN 0.08/0.0464 | UP 0.08/0.030400 DN 0.08/0.046400 | +0.0032 | 0.003200 | 1 |
| 1535z | UP 0.09/0.066800 DN 0.11/0.021800 | UP 0.09/0.066800 DN 0.11/0.021800 | +0.0014 | 0.001400 | 0 |
| 1540z | UP 0.30/0.193300 DN 0.41/0.0948646150000 | UP 0.30/0.193300 DN 0.41/0.093400 | +0.0118 | 0.013300 | 0 |
| 1545z | UP 0.07/0.044800 DN 0/0 | UP 0.07/0.044800 DN 0/0 | -0.0448 | -0.044800 | 0 |
| 1550z | UP 0/0 DN 0.09/0.045900 | UP 0/0 DN 0.09/0.045900 | -0.0459 | None | 0 |
| 1555z | UP 0.29/0.169900 DN 0.27/0.0995386150000 | UP 0.29/0.169900 DN 0.27/0.099100 | +0.0006 | 0.001000 | 0 |
| 1600z | UP 0.16/0.083200 DN 0.18/0.0758680900000 | UP 0.16/0.083200 DN 0.18/0.075600 | +0.0009 | 0.001200 | 1 |
| 1605z | UP 0.20/0.1160571000000 DN 0.16/0.0576260400000 | UP 0.20/0.114900 DN 0.16/0.057300 | +0.0263 | None | 2 |
| 1610z | UP 0.08/0.048000 DN 0.34/0.0052211600000 | UP 0.08/0.048000 DN 0.34/0.005000 | +0.0268 | 0.027000 | 0 |
| 1615z | UP 0.13/0.037700 DN 0.07/0.042700 | UP 0.13/0.037700 DN 0.07/0.042700 | -0.0104 | -0.010400 | 0 |
| 1620z | UP 0.09/0.046800 DN 0/0 | UP 0.09/0.046800 DN 0/0 | -0.0468 | -0.046800 | 0 |
| 1625z | UP 0.17/0.079700 DN 0.23/0.103900 | UP 0.17/0.079700 DN 0.23/0.103900 | -0.0136 | -0.013600 | 0 |
| 1630z | UP 0.07/0.025200 DN 0/0 | UP 0.07/0.025200 DN 0/0 | -0.0252 | -0.025200 | 0 |
| 1635z | UP 0.17/0.100000 DN 0.17/0.064342250 | UP 0.17/0.100000 DN 0.17/0.063700 | +0.0057 | 0.006300 | 2 |
| 1640z | UP 0/0 DN 0.09/0.042300 | UP 0/0 DN 0.09/0.042300 | +0.0477 | 0.047700 | 0 |
| 1645z | UP 0.28/0.144500 DN 0.30/0.128700 | UP 0.28/0.144500 DN 0.30/0.128700 | +0.0068 | 0.006800 | 1 |
| 1650z | UP 0.17/0.090100 DN 0.15/0.0661073200000 | UP 0.17/0.090100 DN 0.15/0.065000 | +0.0138 | 0.014900 | 1 |
| 1655z | UP 0.15/0.091000 DN 0.17/0.0531112200000 | UP 0.15/0.091000 DN 0.17/0.052800 | +0.0259 | 0.026200 | 1 |
| 1700z | UP 0.22/0.089200 DN 0.18/0.104600 | UP 0.22/0.089200 DN 0.18/0.104600 | -0.0138 | None | 0 |

UNSCORED (no venue settlement; excluded from every total): 1410z (indeterminate(no venue figure), A fills 0)

### Aggregate (scored windows), taker fee coef 0.095

| variant | P&L (settle, after modelled fees; indeterminate windows at worse outcome) | same, indeterminate at better outcome | residual losses | losing win. | worst win. | win/win est/kept/lost (by t<=270) | fills (cf) | P&L from cf fills | capital $ | qty bought | worst-case exposure |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A/pessimistic | +0.0350 | +0.0350 | -0.2216 | 10/25 | -0.0468 | 17/9/8 (9) | 209 (0) | +0.0000 | 4.2550 | 9.83 | -0.0618 |
| B/pessimistic **UNDER-TRADES** | +0.0165 | +0.0165 | -0.1627 | 4/25 | -0.0468 | 18/17/1 (18) | 56 (3) | -0.0236 | 1.7535 | 4.08 | -0.0618 |
| B/queue **UNDER-TRADES** | -0.0311 | -0.0311 | -0.1928 | 5/25 | -0.0468 | 18/16/2 (18) | 60 (4) | -0.0450 | 1.8011 | 4.19 | -0.0610 |
| B/optimistic **UNDER-TRADES** | -0.0311 | -0.0311 | -0.1928 | 5/25 | -0.0468 | 18/16/2 (18) | 60 (4) | -0.0450 | 1.8011 | 4.19 | -0.0610 |
| C/pessimistic | +0.0097 | +0.0097 | -0.2106 | 9/25 | -0.0468 | 18/11/7 (12) | 164 (14) | -0.0839 | 3.2603 | 7.43 | -0.0618 |
| C/queue | -0.0771 | -0.0771 | -0.2782 | 12/25 | -0.0468 | 18/9/9 (12) | 177 (17) | -0.1282 | 3.4671 | 7.82 | -0.0610 |
| C/optimistic | -0.0771 | -0.0771 | -0.2782 | 12/25 | -0.0468 | 18/9/9 (12) | 177 (17) | -0.1282 | 3.4671 | 7.82 | -0.0610 |
| D/pessimistic | +0.0845 | +0.0845 | -0.2334 | 12/25 | -0.0468 | 18/7/11 (8) | 207 (15) | -0.1076 | 4.2655 | 9.93 | -0.1249 |
| D/queue | -0.0848 | -0.0848 | -0.2990 | 15/25 | -0.0468 | 18/6/12 (9) | 216 (18) | -0.2138 | 4.4348 | 10.22 | -0.1249 |
| D/optimistic | -0.0848 | -0.0848 | -0.2990 | 15/25 | -0.0468 | 18/6/12 (9) | 216 (18) | -0.2138 | 4.4348 | 10.22 | -0.1249 |
| Dp/pessimistic | +0.1058 | +0.1058 | -0.2358 | 11/25 | -0.0468 | 19/9/10 (10) | 203 (21) | -0.0704 | 4.2942 | 9.90 | -0.0931 |
| Dp/queue | +0.0091 | +0.0091 | -0.2803 | 13/25 | -0.0468 | 19/8/11 (10) | 216 (29) | -0.0942 | 4.4409 | 10.13 | -0.0931 |
| Dp/optimistic | +0.0090 | +0.0090 | -0.2804 | 13/25 | -0.0468 | 19/8/11 (10) | 218 (30) | -0.0998 | 4.4610 | 10.17 | -0.0931 |
| E/pessimistic **UNDER-TRADES** | -0.0344 | -0.0344 | -0.2325 | 8/25 | -0.0553 | 18/12/6 (13) | 121 (10) | -0.0902 | 3.1344 | 6.71 | -0.1340 |
| E/queue **UNDER-TRADES** | -0.0851 | -0.0851 | -0.2345 | 9/25 | -0.0468 | 18/12/6 (14) | 122 (13) | -0.1460 | 3.1951 | 6.70 | -0.1340 |
| E/optimistic **UNDER-TRADES** | -0.0851 | -0.0851 | -0.2345 | 9/25 | -0.0468 | 18/12/6 (14) | 122 (13) | -0.1460 | 3.1951 | 6.70 | -0.1340 |

### Tail / loss distribution and taker usage (coef 0.095, pessimistic maker rule)

| variant | takers (live+cf) | taker fees @coef | per-window P&L, sorted (scored windows) |
|---|---|---|---|
| A | 19 | 0.0079 | -0.0468 -0.0459 -0.0448 -0.0252 -0.0138 -0.0136 -0.0104 -0.0098 -0.0092 -0.0021 +0.0006 +0.0009 +0.0014 +0.0032 +0.0057 +0.0068 +0.0118 +0.0123 +0.0138 +0.0225 +0.0259 +0.0263 +0.0268 +0.0477 +0.0510 |
| B | 6 | 0.0022 | -0.0468 -0.0459 -0.0448 -0.0252 +0.0000 +0.0006 +0.0006 +0.0007 +0.0008 +0.0008 +0.0009 +0.0009 +0.0009 +0.0016 +0.0028 +0.0032 +0.0032 +0.0032 +0.0036 +0.0070 +0.0082 +0.0098 +0.0268 +0.0477 +0.0559 |
| C | 25 | 0.0098 | -0.0468 -0.0459 -0.0448 -0.0252 -0.0138 -0.0135 -0.0104 -0.0059 -0.0043 +0.0000 +0.0006 +0.0009 +0.0014 +0.0014 +0.0032 +0.0036 +0.0052 +0.0082 +0.0088 +0.0092 +0.0153 +0.0268 +0.0321 +0.0477 +0.0559 |
| D | 28 | 0.0157 | -0.0468 -0.0459 -0.0448 -0.0252 -0.0152 -0.0138 -0.0136 -0.0104 -0.0090 -0.0043 -0.0023 -0.0021 +0.0014 +0.0032 +0.0050 +0.0120 +0.0161 +0.0259 +0.0268 +0.0286 +0.0313 +0.0326 +0.0366 +0.0477 +0.0510 |
| D' | 36 | 0.0259 | -0.0468 -0.0459 -0.0448 -0.0252 -0.0192 -0.0179 -0.0138 -0.0136 -0.0049 -0.0021 -0.0016 +0.0005 +0.0014 +0.0032 +0.0041 +0.0049 +0.0139 +0.0177 +0.0259 +0.0281 +0.0312 +0.0387 +0.0477 +0.0510 +0.0734 |
| E | 12 | 0.0099 | -0.0553 -0.0468 -0.0459 -0.0448 -0.0252 -0.0094 -0.0039 -0.0012 +0.0005 +0.0006 +0.0007 +0.0016 +0.0021 +0.0028 +0.0032 +0.0051 +0.0056 +0.0067 +0.0070 +0.0071 +0.0120 +0.0259 +0.0294 +0.0402 +0.0477 |

### Size scaling (linear in order size at the same prices, fees at coefficient, no rounding benefit; maker fills at larger size are NOT evidenced)

| variant | x1 | x2 | x5 | x10 | taker fills exceeding recorded depth x0.25 at x2/x5/x10 |
|---|---|---|---|---|---|
| A | +0.0350 | +0.0700 | +0.1751 | +0.3502 | 0/0/0 |
| C | +0.0097 | +0.0194 | +0.0484 | +0.0968 | 0/0/0 |
| D | +0.0845 | +0.1691 | +0.4227 | +0.8454 | 0/0/1 |
| D' | +0.1058 | +0.2116 | +0.5290 | +1.0579 | 0/0/0 |
| E | -0.0344 | -0.0689 | -0.1721 | -0.3443 | 0/0/0 |

### Aggregate (scored windows), taker fee coef 0.07

| variant | P&L (settle, after modelled fees; indeterminate windows at worse outcome) | same, indeterminate at better outcome | residual losses | losing win. | worst win. | win/win est/kept/lost (by t<=270) | fills (cf) | P&L from cf fills | capital $ | qty bought | worst-case exposure |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A/pessimistic | +0.0372 | +0.0372 | -0.2216 | 10/25 | -0.0468 | 17/9/8 (9) | 209 (0) | +0.0000 | 4.2528 | 9.83 | -0.0618 |
| B/pessimistic **UNDER-TRADES** | +0.0171 | +0.0171 | -0.1627 | 4/25 | -0.0468 | 18/17/1 (18) | 56 (3) | -0.0232 | 1.7529 | 4.08 | -0.0618 |
| B/queue **UNDER-TRADES** | -0.0309 | -0.0309 | -0.1928 | 5/25 | -0.0468 | 18/16/2 (18) | 60 (4) | -0.0450 | 1.8009 | 4.19 | -0.0610 |
| B/optimistic **UNDER-TRADES** | -0.0309 | -0.0309 | -0.1928 | 5/25 | -0.0468 | 18/16/2 (18) | 60 (4) | -0.0450 | 1.8009 | 4.19 | -0.0610 |
| C/pessimistic | +0.0307 | +0.0307 | -0.2047 | 8/25 | -0.0468 | 18/11/7 (13) | 168 (15) | -0.1001 | 3.2993 | 7.57 | -0.0618 |
| C/queue | -0.0566 | -0.0566 | -0.2722 | 11/25 | -0.0468 | 18/9/9 (13) | 181 (18) | -0.1448 | 3.5066 | 7.96 | -0.0610 |
| C/optimistic | -0.0566 | -0.0566 | -0.2722 | 11/25 | -0.0468 | 18/9/9 (13) | 181 (18) | -0.1448 | 3.5066 | 7.96 | -0.0610 |
| D/pessimistic | +0.0904 | +0.0904 | -0.2395 | 13/25 | -0.0468 | 18/6/12 (8) | 209 (16) | -0.1257 | 4.2596 | 9.95 | -0.1249 |
| D/queue | -0.0817 | -0.0817 | -0.2987 | 15/25 | -0.0468 | 18/6/12 (9) | 216 (18) | -0.2126 | 4.4317 | 10.22 | -0.1249 |
| D/optimistic | -0.0817 | -0.0817 | -0.2987 | 15/25 | -0.0468 | 18/6/12 (9) | 216 (18) | -0.2126 | 4.4317 | 10.22 | -0.1249 |
| Dp/pessimistic | +0.1004 | +0.1004 | -0.2302 | 11/25 | -0.0468 | 19/9/10 (11) | 209 (24) | -0.0568 | 4.3696 | 10.00 | -0.0931 |
| Dp/queue | +0.0245 | +0.0245 | -0.2799 | 13/25 | -0.0468 | 19/8/11 (10) | 214 (27) | -0.0809 | 4.4055 | 10.09 | -0.0931 |
| Dp/optimistic | +0.0244 | +0.0244 | -0.2800 | 13/25 | -0.0468 | 19/8/11 (10) | 216 (28) | -0.0863 | 4.4256 | 10.13 | -0.0931 |
| E/pessimistic **UNDER-TRADES** | -0.0302 | -0.0302 | -0.2322 | 8/25 | -0.0553 | 18/12/6 (13) | 123 (10) | -0.0877 | 3.1502 | 6.75 | -0.1340 |
| E/queue **UNDER-TRADES** | -0.0815 | -0.0815 | -0.2342 | 9/25 | -0.0468 | 18/12/6 (14) | 124 (13) | -0.1441 | 3.2115 | 6.74 | -0.1340 |
| E/optimistic **UNDER-TRADES** | -0.0815 | -0.0815 | -0.2342 | 9/25 | -0.0468 | 18/12/6 (14) | 124 (13) | -0.1441 | 3.2115 | 6.74 | -0.1340 |

| variant | x1 | x2 | x5 | x10 | taker fills exceeding recorded depth x0.25 at x2/x5/x10 |
|---|---|---|---|---|---|
| A | +0.0372 | +0.0743 | +0.1859 | +0.3717 | 0/0/0 |
| C | +0.0307 | +0.0614 | +0.1534 | +0.3069 | 0/0/0 |
| D | +0.0904 | +0.1808 | +0.4521 | +0.9042 | 0/0/1 |
| D' | +0.1004 | +0.2009 | +0.5022 | +1.0044 | 0/0/0 |
| E | -0.0302 | -0.0603 | -0.1508 | -0.3017 | 0/0/0 |

## Per window (P&L after modelled fees)

| window | winner (source) | blocked/unlogged s | A actual P&L | B pess | B queue | B opt | C pess | C queue | C opt | D pess | D queue | D opt | D' pess | D' queue | D' opt | E pess | E queue | E opt | A fills | B fills | C fills | D fills | D' fills | E fills (pess) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1405z | UP (venue_settlement_px) | 0.0 | +0.0123 | +0.0098 | +0.0005 | +0.0005 | +0.0014 | +0.0014 | +0.0014 | +0.0050 | +0.0050 | +0.0050 | -0.0049 | -0.0024 | -0.0024 | +0.0056 | +0.0056 | +0.0056 | 15 | 2 | 14 | 13 | 12 | 12 |
| 1410z | ? (indeterminate(no venue figure)) | 12.9 | +0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | +0.0000..+0.0000 | 0 | 0 | 0 | 0 | 0 | 0 |
| 1505z | DOWN (venue_settlement_px+pnl_consistent) | 0.0 | -0.0098 | +0.0006 | +0.0006 | +0.0006 | +0.0052 | -0.0152 | -0.0152 | -0.0152 | -0.0152 | -0.0152 | -0.0192 | -0.0188 | -0.0190 | +0.0021 | +0.0021 | +0.0021 | 15 | 2 | 3 | 16 | 13 | 12 |
| 1510z | UP (venue_settlement_px(MISMATCH vs pnl 0.024700)) | 11.6 | +0.0225 | +0.0032 | +0.0032 | +0.0032 | +0.0321 | +0.0299 | +0.0299 | +0.0326 | +0.0087 | +0.0087 | +0.0387 | +0.0387 | +0.0387 | -0.0039 | -0.0039 | -0.0039 | 25 | 2 | 19 | 24 | 27 | 11 |
| 1515z | UP (venue_settlement_px+pnl_consistent) | 206.8 | -0.0021 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | +0.0000 | -0.0021 | -0.0021 | -0.0021 | -0.0021 | -0.0021 | -0.0021 | +0.0005 | +0.0005 | +0.0005 | 3 | 0 | 0 | 3 | 3 | 2 |
| 1520z | DOWN (venue_settlement_px) | 0.0 | +0.0510 | +0.0036 | +0.0036 | +0.0036 | +0.0092 | +0.0092 | +0.0092 | +0.0510 | +0.0510 | +0.0510 | +0.0510 | +0.0510 | +0.0510 | +0.0402 | +0.0101 | +0.0101 | 11 | 2 | 9 | 11 | 11 | 10 |
| 1525z | DOWN (venue_settlement_px(MISMATCH vs pnl -0.008900)) | 20.2 | -0.0092 | +0.0028 | +0.0028 | +0.0028 | +0.0088 | +0.0088 | +0.0088 | -0.0090 | -0.0090 | -0.0090 | +0.0049 | +0.0007 | +0.0007 | +0.0067 | +0.0067 | +0.0067 | 12 | 2 | 9 | 12 | 11 | 7 |
| 1530z | DOWN (venue_settlement_px+pnl_consistent) | 170.8 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | 2 | 2 | 2 | 2 | 2 | 2 |
| 1535z | UP (venue_settlement_px+pnl_consistent) | 9.9 | +0.0014 | +0.0008 | +0.0008 | +0.0008 | +0.0014 | +0.0014 | +0.0014 | +0.0014 | +0.0014 | +0.0014 | +0.0014 | +0.0014 | +0.0014 | +0.0028 | +0.0028 | +0.0028 | 5 | 3 | 5 | 5 | 5 | 2 |
| 1540z | UP (venue_settlement_px(MISMATCH vs pnl 0.013300)) | 1.7 | +0.0118 | +0.0006 | +0.0006 | +0.0006 | +0.0006 | +0.0006 | +0.0006 | -0.0023 | -0.0023 | -0.0023 | -0.0016 | -0.0025 | -0.0025 | +0.0006 | +0.0006 | +0.0006 | 21 | 4 | 22 | 24 | 22 | 4 |
| 1545z | DOWN (venue_settlement_px+pnl_consistent) | 18.3 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | -0.0448 | 1 | 1 | 1 | 1 | 1 | 1 |
| 1550z | UP (venue_settlement_px) | 0.0 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | -0.0459 | 1 | 1 | 1 | 1 | 1 | 1 |
| 1555z | DOWN (venue_settlement_px(MISMATCH vs pnl 0.001000)) | 0.0 | +0.0006 | +0.0009 | +0.0009 | +0.0009 | +0.0153 | +0.0153 | +0.0153 | +0.0161 | +0.0161 | +0.0161 | +0.0312 | +0.0046 | +0.0046 | +0.0071 | +0.0005 | +0.0005 | 15 | 2 | 13 | 14 | 13 | 3 |
| 1600z | UP (venue_settlement_px(MISMATCH vs pnl 0.001200)) | 179.3 | +0.0009 | +0.0016 | +0.0016 | +0.0016 | -0.0043 | -0.0043 | -0.0043 | -0.0043 | -0.0043 | -0.0043 | +0.0041 | +0.0009 | +0.0009 | +0.0016 | +0.0016 | +0.0016 | 10 | 2 | 11 | 11 | 9 | 2 |
| 1605z | UP (venue_settlement_px) | 173.5 | +0.0263 | +0.0007 | +0.0007 | +0.0007 | -0.0059 | -0.0059 | -0.0059 | +0.0286 | +0.0286 | +0.0286 | +0.0281 | +0.0281 | +0.0281 | +0.0007 | +0.0007 | +0.0007 | 9 | 2 | 4 | 11 | 11 | 2 |
| 1610z | UP (venue_settlement_px(MISMATCH vs pnl 0.027000)) | 162.7 | +0.0268 | +0.0268 | +0.0268 | +0.0268 | +0.0268 | +0.0268 | +0.0268 | +0.0268 | +0.0268 | +0.0268 | +0.0259 | +0.0259 | +0.0259 | +0.0294 | +0.0294 | +0.0294 | 3 | 3 | 3 | 3 | 3 | 2 |
| 1615z | DOWN (venue_settlement_px+pnl_consistent) | 165.6 | -0.0104 | +0.0070 | +0.0070 | +0.0070 | -0.0104 | -0.0104 | -0.0104 | -0.0104 | -0.0104 | -0.0104 | +0.0139 | +0.0139 | +0.0139 | +0.0070 | +0.0070 | +0.0070 | 3 | 2 | 3 | 3 | 4 | 2 |
| 1620z | DOWN (venue_settlement_px+pnl_consistent) | 0.3 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | 1 | 1 | 1 | 1 | 1 | 1 |
| 1625z | UP (venue_settlement_px+pnl_consistent) | 0.0 | -0.0136 | +0.0009 | +0.0009 | +0.0009 | -0.0135 | -0.0135 | -0.0135 | -0.0136 | -0.0136 | -0.0136 | -0.0136 | -0.0136 | -0.0136 | -0.0094 | -0.0094 | -0.0094 | 8 | 2 | 7 | 8 | 8 | 6 |
| 1630z | DOWN (venue_settlement_px+pnl_consistent) | 4.2 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | -0.0252 | 1 | 1 | 1 | 1 | 1 | 1 |
| 1635z | UP (venue_settlement_px(MISMATCH vs pnl 0.006300)) | 0.0 | +0.0057 | +0.0082 | -0.0301 | -0.0301 | +0.0082 | -0.0285 | -0.0285 | +0.0120 | -0.0354 | -0.0354 | +0.0005 | -0.0356 | -0.0356 | +0.0120 | -0.0329 | -0.0329 | 8 | 6 | 6 | 7 | 8 | 7 |
| 1640z | DOWN (venue_settlement_px+pnl_consistent) | 188.5 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | +0.0477 | 1 | 1 | 1 | 1 | 1 | 1 |
| 1645z | UP (venue_settlement_px+pnl_consistent) | 0.0 | +0.0068 | +0.0008 | +0.0008 | +0.0008 | +0.0036 | -0.0240 | -0.0240 | +0.0366 | -0.0240 | -0.0240 | -0.0179 | -0.0226 | -0.0226 | -0.0553 | -0.0244 | -0.0244 | 15 | 2 | 12 | 13 | 15 | 12 |
| 1650z | UP (venue_settlement_px(MISMATCH vs pnl 0.014900)) | 10.5 | +0.0138 | +0.0009 | +0.0009 | +0.0009 | +0.0009 | +0.0009 | +0.0009 | +0.0313 | -0.0062 | -0.0062 | +0.0177 | -0.0062 | -0.0062 | +0.0051 | +0.0051 | +0.0051 | 7 | 2 | 2 | 5 | 6 | 3 |
| 1655z | DOWN (venue_settlement_px(MISMATCH vs pnl 0.026200)) | 168.4 | +0.0259 | +0.0559 | +0.0559 | +0.0559 | +0.0559 | +0.0559 | +0.0559 | +0.0259 | +0.0259 | +0.0259 | +0.0734 | +0.0734 | +0.0734 | +0.0259 | +0.0259 | +0.0259 | 9 | 7 | 7 | 9 | 7 | 9 |
| 1700z | DOWN (venue_settlement_px) | 7.8 | -0.0138 | +0.0032 | +0.0032 | +0.0032 | -0.0138 | -0.0138 | -0.0138 | -0.0138 | -0.0138 | -0.0138 | -0.0138 | -0.0138 | -0.0138 | -0.0012 | -0.0012 | -0.0012 | 8 | 2 | 8 | 8 | 8 | 6 |

## Legacy orders refused by B/C (pessimistic)

| variant | refusal | count |
|---|---|---|
| B | WIN_WIN_PROTECT | 164 |
| B | END_OF_WINDOW_NO_EXTEND | 23 |
| B | REPLACED_BY_CF_COMPLETION | 14 |
| B | PAIRED_LOSING_NO_DEEPEN | 1 |
| C | PAIRED_LOSING_NO_DEEPEN | 22 |
| C | REPLACED_BY_CF_COMPLETION | 21 |
| C | END_OF_WINDOW_NO_EXTEND | 20 |
| C | RECOVERY_NOT_CREDIBLE | 10 |
| C | TRAJECTORY_DIP_EXCEEDED | 2 |
| D | REPLACED_BY_CF_COMPLETION | 20 |
| D' | CANCELLED_FOR_REPLAN | 24 |
| D' | REPLACED_BY_CF_COMPLETION | 17 |
| D' | REPLAN_HOLD | 8 |
| E | RECOVERY_COST_EXCEEDS_VALUE | 80 |
| E | RECOVERY_BELOW_ZERO | 15 |
| E | REPLACED_BY_CF_COMPLETION | 14 |
| E | RECOVERY_ILLIQUID | 5 |
| E | RECOVERY_OVER_TAKER_CAP | 4 |

## Time not available to trade (from step log)

| window | late start s | gaps>15s s | after last step s | BOOK_UNUSABLE steps (s) | cancel-pending steps (s) | recoveries at cancel-pending (executable next step) |
|---|---|---|---|---|---|---|
| 1405z | 0 | 0 | 27.5 | 9 (46.8) | 8 (41.6) | 2 (1) |
| 1410z | 17.7 | 0 | 271.9 | 0 (0.0) | 0 (0.0) | 0 (0) |
| 1505z | 0 | 0 | 26.9 | 7 (36.4) | 5 (26.0) | 1 (0) |
| 1510z | 16.4 | 0 | 24.9 | 0 (0.0) | 4 (20.8) | 0 (0) |
| 1515z | 211.6 | 0 | 29.3 | 2 (10.4) | 2 (10.4) | 0 (0) |
| 1520z | 3.7 | 0 | 25.5 | 13 (67.6) | 3 (15.6) | 0 (0) |
| 1525z | 25.0 | 0 | 28.2 | 0 (0.0) | 1 (5.2) | 0 (0) |
| 1530z | 15.2 | 167.4 | 26.0 | 7 (36.4) | 2 (10.4) | 0 (0) |
| 1535z | 6.4 | 15.4 | 27.7 | 24 (124.8) | 1 (5.2) | 0 (0) |
| 1540z | 6.5 | 0 | 26.0 | 6 (31.2) | 3 (15.6) | 1 (0) |
| 1545z | 23.1 | 0 | 28.5 | 2 (10.4) | 1 (5.2) | 0 (0) |
| 1550z | 1.1 | 0 | 28.5 | 12 (62.4) | 1 (5.2) | 0 (0) |
| 1555z | 1.1 | 0 | 27.6 | 3 (15.6) | 4 (20.8) | 1 (1) |
| 1600z | 19.0 | 172.1 | 28.3 | 0 (0.0) | 0 (0.0) | 0 (0) |
| 1605z | 10.5 | 174.7 | 28.1 | 0 (0.0) | 0 (0.0) | 0 (0) |
| 1610z | 11.7 | 162.9 | 29.3 | 14 (72.8) | 0 (0.0) | 0 (0) |
| 1615z | 2.4 | 175.0 | 25.6 | 6 (31.2) | 1 (5.2) | 0 (0) |
| 1620z | 5.1 | 0 | 25.9 | 15 (78.0) | 1 (5.2) | 0 (0) |
| 1625z | 1.7 | 0 | 26.1 | 5 (26.0) | 3 (15.6) | 0 (0) |
| 1630z | 9.0 | 0 | 26.9 | 25 (130.0) | 2 (10.4) | 0 (0) |
| 1635z | 1.1 | 0 | 26.8 | 0 (0.0) | 2 (10.4) | 0 (0) |
| 1640z | 10.9 | 196.3 | 25.6 | 11 (57.2) | 0 (0.0) | 0 (0) |
| 1645z | 0 | 0 | 24.9 | 8 (41.6) | 4 (20.8) | 1 (0) |
| 1650z | 15.3 | 0 | 26.3 | 0 (0.0) | 0 (0.0) | 0 (0) |
| 1655z | 7.5 | 172.8 | 27.5 | 0 (0.0) | 0 (0.0) | 0 (0) |
| 1700z | 12.6 | 0 | 28.4 | 11 (57.2) | 2 (10.4) | 0 (0) |

## Which of A's fills B/C refuse


### C: live FILLED orders it would refuse

| window | created | side | px | qty | refusal | settled contribution |
|---|---|---|---|---|---|---|
| 1405z | 14:05:30 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1405z | 14:05:37 | DOWN | 0.17 | 0.11 | REPLACED_BY_CF_COMPLETION | -0.0187 |
| 1405z | 14:05:42 | UP | 0.79 | 0.11 | PAIRED_LOSING_NO_DEEPEN | +0.0231 |
| 1505z | 15:07:27 | DOWN | 0.73 | 0.02 | PAIRED_LOSING_NO_DEEPEN | +0.0054 |
| 1505z | 15:07:43 | UP | 0.14 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0028 |
| 1505z | 15:06:19 | DOWN | 0.70 | 0.02 | PAIRED_LOSING_NO_DEEPEN | +0.0060 |
| 1505z | 15:05:11 | UP | 0.22 | 0.09 | RECOVERY_NOT_CREDIBLE | -0.0198 |
| 1505z | 15:06:02 | DOWN | 0.71 | 0.05 | PAIRED_LOSING_NO_DEEPEN | +0.0145 |
| 1505z | 15:06:25 | UP | 0.21 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0042 |
| 1505z | 15:05:50 | UP | 0.35 | 0.05 | REPLACED_BY_CF_COMPLETION | -0.0175 |
| 1505z | 15:06:59 | DOWN | 0.75 | 0.02 | PAIRED_LOSING_NO_DEEPEN | +0.0050 |
| 1505z | 15:07:05 | DOWN | 0.71 | 0.06 | PAIRED_LOSING_NO_DEEPEN | +0.0174 |
| 1505z | 15:08:13 | UP | 0.30 | 0.06 | REPLACED_BY_CF_COMPLETION | -0.0180 |
| 1505z | 15:06:58 | UP | 0.24 | 0.08 | REPLACED_BY_CF_COMPLETION | -0.0192 |
| 1505z | 15:05:18 | DOWN | 0.74 | 0.07 | PAIRED_LOSING_NO_DEEPEN | +0.0182 |
| 1510z | 15:14:13 | DOWN | 0.56 | 0.01 | END_OF_WINDOW_NO_EXTEND | -0.0056 |
| 1510z | 15:14:30 | DOWN | 0.50 | 0.08 | END_OF_WINDOW_NO_EXTEND | -0.0400 |
| 1510z | 15:14:24 | UP | 0.63 | 0.03 | END_OF_WINDOW_NO_EXTEND | +0.0111 |
| 1510z | 15:13:12 | UP | 0.65 | 0.03 | PAIRED_LOSING_NO_DEEPEN | +0.0105 |
| 1510z | 15:13:05 | UP | 0.54 | 0.03 | PAIRED_LOSING_NO_DEEPEN | +0.0138 |
| 1510z | 15:10:58 | UP | 0.35 | 0.02 | REPLACED_BY_CF_COMPLETION | +0.0130 |
| 1510z | 15:14:19 | UP | 0.70 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0060 |
| 1510z | 15:13:00 | DOWN | 0.36 | 0.04 | REPLACED_BY_CF_COMPLETION | -0.0144 |
| 1515z | 15:19:13 | UP | 0.97 | 0.05 | END_OF_WINDOW_NO_EXTEND | +0.0015 |
| 1515z | 15:19:15 | DOWN | 0.02 | 0.05 | END_OF_WINDOW_NO_EXTEND | -0.0010 |
| 1515z | 15:19:20 | DOWN | 0.01 | 0.26 | END_OF_WINDOW_NO_EXTEND | -0.0026 |
| 1520z | 15:22:01 | DOWN | 0.72 | 0.22 | TRAJECTORY_DIP_EXCEEDED | +0.0616 |
| 1520z | 15:21:54 | UP | 0.09 | 0.22 | RECOVERY_NOT_CREDIBLE | -0.0198 |
| 1525z | 15:29:20 | UP | 0.21 | 0.09 | END_OF_WINDOW_NO_EXTEND | -0.0189 |
| 1525z | 15:29:09 | DOWN | 0.70 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0060 |
| 1525z | 15:29:14 | UP | 0.24 | 0.02 | END_OF_WINDOW_NO_EXTEND | -0.0048 |
| 1540z | 15:41:37 | UP | 0.64 | 0.03 | RECOVERY_NOT_CREDIBLE | +0.0108 |
| 1540z | 15:41:49 | DOWN | 0.21 | 0.03 | RECOVERY_NOT_CREDIBLE | -0.0063 |
| 1540z | 15:41:32 | DOWN | 0.30 | 0.02 | PAIRED_LOSING_NO_DEEPEN | -0.0060 |
| 1555z | 15:56:11 | UP | 0.55 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0165 |
| 1555z | 15:56:44 | DOWN | 0.43 | 0.02 | PAIRED_LOSING_NO_DEEPEN | +0.0114 |
| 1555z | 15:56:42 | UP | 0.56 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0168 |
| 1555z | 15:56:24 | UP | 0.54 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0162 |
| 1605z | 16:08:51 | DOWN | 0.26 | 0.02 | RECOVERY_NOT_CREDIBLE | -0.0052 |
| 1605z | 16:09:03 | UP | 0.85 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0030 |
| 1605z | 16:05:38 | UP | 0.42 | 0.05 | TRAJECTORY_DIP_EXCEEDED | +0.0290 |
| 1605z | 16:05:44 | UP | 0.41 | 0.04 | RECOVERY_NOT_CREDIBLE | +0.0236 |
| 1605z | 16:05:27 | DOWN | 0.35 | 0.05 | RECOVERY_NOT_CREDIBLE | -0.0175 |
| 1610z | 16:13:18 | DOWN | 0.04 | 0.08 | REPLACED_BY_CF_COMPLETION | -0.0032 |
| 1625z | 16:25:53 | UP | 0.45 | 0.01 | PAIRED_LOSING_NO_DEEPEN | +0.0055 |
| 1625z | 16:25:47 | DOWN | 0.45 | 0.04 | RECOVERY_NOT_CREDIBLE | -0.0180 |
| 1635z | 16:35:41 | DOWN | 0.37 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0111 |
| 1635z | 16:35:48 | DOWN | 0.41 | 0.04 | REPLACED_BY_CF_COMPLETION | -0.0164 |
| 1635z | 16:39:10 | UP | 0.81 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0038 |
| 1645z | 16:47:18 | DOWN | 0.44 | 0.05 | REPLACED_BY_CF_COMPLETION | -0.0220 |
| 1645z | 16:47:06 | UP | 0.34 | 0.05 | PAIRED_LOSING_NO_DEEPEN | +0.0330 |
| 1645z | 16:47:51 | DOWN | 0.39 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0078 |
| 1650z | 16:54:11 | DOWN | 0.33 | 0.04 | END_OF_WINDOW_NO_EXTEND | -0.0132 |
| 1650z | 16:54:28 | UP | 0.79 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0042 |
| 1650z | 16:54:16 | UP | 0.73 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0054 |
| 1650z | 16:50:30 | UP | 0.48 | 0.04 | RECOVERY_NOT_CREDIBLE | +0.0208 |
| 1650z | 16:54:23 | DOWN | 0.18 | 0.02 | END_OF_WINDOW_NO_EXTEND | -0.0036 |
| 1655z | 16:59:02 | UP | 0.62 | 0.02 | END_OF_WINDOW_NO_EXTEND | -0.0124 |
| 1655z | 16:58:27 | UP | 0.88 | 0.02 | PAIRED_LOSING_NO_DEEPEN | -0.0176 |

C refuses 59 filled live orders; their settled contribution -0.0571 (profitable +0.3636, loss-making -0.4207). Note: a single leg's contribution depends on the winner; legs are complements, so per-leg sums are attribution, not a stand-alone P&L.

### D: live FILLED orders it would refuse

| window | created | side | px | qty | refusal | settled contribution |
|---|---|---|---|---|---|---|
| 1405z | 14:05:30 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1405z | 14:05:37 | DOWN | 0.17 | 0.11 | REPLACED_BY_CF_COMPLETION | -0.0187 |
| 1405z | 14:05:59 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1405z | 14:06:42 | DOWN | 0.19 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0038 |
| 1510z | 15:13:35 | DOWN | 0.19 | 0.05 | REPLACED_BY_CF_COMPLETION | -0.0095 |
| 1510z | 15:10:58 | UP | 0.35 | 0.02 | REPLACED_BY_CF_COMPLETION | +0.0130 |
| 1510z | 15:13:00 | DOWN | 0.36 | 0.04 | REPLACED_BY_CF_COMPLETION | -0.0144 |
| 1525z | 15:29:14 | UP | 0.24 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0048 |
| 1555z | 15:56:11 | UP | 0.55 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0165 |
| 1555z | 15:56:24 | UP | 0.54 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0162 |
| 1610z | 16:13:18 | DOWN | 0.04 | 0.08 | REPLACED_BY_CF_COMPLETION | -0.0032 |
| 1635z | 16:35:41 | DOWN | 0.37 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0111 |
| 1635z | 16:35:48 | DOWN | 0.41 | 0.04 | REPLACED_BY_CF_COMPLETION | -0.0164 |
| 1645z | 16:47:18 | DOWN | 0.44 | 0.05 | REPLACED_BY_CF_COMPLETION | -0.0220 |
| 1645z | 16:47:51 | DOWN | 0.39 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0078 |
| 1650z | 16:54:11 | DOWN | 0.33 | 0.04 | REPLACED_BY_CF_COMPLETION | -0.0132 |
| 1650z | 16:54:23 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |

D refuses 17 filled live orders; their settled contribution -0.1554 (profitable +0.0130, loss-making -0.1684). Note: a single leg's contribution depends on the winner; legs are complements, so per-leg sums are attribution, not a stand-alone P&L.

### D': live FILLED orders it would refuse

| window | created | side | px | qty | refusal | settled contribution |
|---|---|---|---|---|---|---|
| 1405z | 14:07:38 | UP | 0.95 | 0.02 | REPLACED_BY_CF_COMPLETION | +0.0010 |
| 1405z | 14:05:30 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1405z | 14:05:37 | DOWN | 0.17 | 0.11 | REPLACED_BY_CF_COMPLETION | -0.0187 |
| 1405z | 14:05:59 | DOWN | 0.18 | 0.02 | REPLAN_HOLD | -0.0036 |
| 1405z | 14:05:58 | UP | 0.80 | 0.02 | REPLAN_HOLD | +0.0040 |
| 1505z | 15:06:59 | DOWN | 0.75 | 0.02 | REPLAN_HOLD | +0.0050 |
| 1505z | 15:06:58 | UP | 0.24 | 0.08 | REPLAN_HOLD | -0.0192 |
| 1510z | 15:14:30 | DOWN | 0.50 | 0.08 | REPLACED_BY_CF_COMPLETION | -0.0400 |
| 1510z | 15:10:58 | UP | 0.35 | 0.02 | REPLACED_BY_CF_COMPLETION | +0.0130 |
| 1525z | 15:29:20 | UP | 0.21 | 0.09 | REPLACED_BY_CF_COMPLETION | -0.0189 |
| 1540z | 15:41:25 | DOWN | 0.32 | 0.02 | REPLAN_HOLD | -0.0064 |
| 1555z | 15:56:11 | UP | 0.55 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0165 |
| 1555z | 15:57:12 | UP | 0.77 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0154 |
| 1555z | 15:56:24 | UP | 0.54 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0162 |
| 1600z | 16:03:46 | DOWN | 0.21 | 0.02 | REPLAN_HOLD | -0.0042 |
| 1610z | 16:13:18 | DOWN | 0.04 | 0.08 | REPLACED_BY_CF_COMPLETION | -0.0032 |
| 1635z | 16:35:41 | DOWN | 0.37 | 0.03 | REPLAN_HOLD | -0.0111 |
| 1645z | 16:47:18 | DOWN | 0.44 | 0.05 | REPLACED_BY_CF_COMPLETION | -0.0220 |
| 1650z | 16:54:23 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1655z | 16:58:15 | UP | 0.89 | 0.02 | REPLAN_HOLD | -0.0178 |
| 1655z | 16:58:22 | DOWN | 0.09 | 0.02 | REPLACED_BY_CF_COMPLETION | +0.0182 |

D' refuses 21 filled live orders; their settled contribution -0.1792 (profitable +0.0412, loss-making -0.2204). Note: a single leg's contribution depends on the winner; legs are complements, so per-leg sums are attribution, not a stand-alone P&L.

### E: live FILLED orders it would refuse

| window | created | side | px | qty | refusal | settled contribution |
|---|---|---|---|---|---|---|
| 1405z | 14:05:30 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1405z | 14:07:17 | DOWN | 0.05 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0010 |
| 1405z | 14:05:37 | DOWN | 0.17 | 0.11 | REPLACED_BY_CF_COMPLETION | -0.0187 |
| 1405z | 14:05:59 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1405z | 14:07:50 | DOWN | 0.14 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0028 |
| 1405z | 14:06:42 | DOWN | 0.19 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0038 |
| 1505z | 15:07:43 | UP | 0.14 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0028 |
| 1505z | 15:05:11 | UP | 0.22 | 0.09 | RECOVERY_BELOW_ZERO | -0.0198 |
| 1505z | 15:08:13 | UP | 0.30 | 0.06 | RECOVERY_COST_EXCEEDS_VALUE | -0.0180 |
| 1505z | 15:05:13 | DOWN | 0.77 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0046 |
| 1510z | 15:13:13 | DOWN | 0.36 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0108 |
| 1510z | 15:14:13 | DOWN | 0.56 | 0.01 | RECOVERY_COST_EXCEEDS_VALUE | -0.0056 |
| 1510z | 15:10:39 | DOWN | 0.71 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0142 |
| 1510z | 15:11:36 | DOWN | 0.67 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0134 |
| 1510z | 15:14:30 | DOWN | 0.50 | 0.08 | RECOVERY_ILLIQUID | -0.0400 |
| 1510z | 15:14:24 | UP | 0.63 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0111 |
| 1510z | 15:13:35 | DOWN | 0.19 | 0.05 | RECOVERY_COST_EXCEEDS_VALUE | -0.0095 |
| 1510z | 15:11:35 | UP | 0.31 | 0.06 | RECOVERY_BELOW_ZERO | +0.0414 |
| 1510z | 15:13:12 | UP | 0.65 | 0.03 | RECOVERY_ILLIQUID | +0.0105 |
| 1510z | 15:13:05 | UP | 0.54 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0138 |
| 1510z | 15:13:24 | UP | 0.67 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0066 |
| 1510z | 15:14:12 | UP | 0.42 | 0.04 | RECOVERY_COST_EXCEEDS_VALUE | +0.0232 |
| 1510z | 15:14:19 | UP | 0.70 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0060 |
| 1510z | 15:10:37 | UP | 0.28 | 0.07 | RECOVERY_COST_EXCEEDS_VALUE | +0.0504 |
| 1510z | 15:13:00 | DOWN | 0.36 | 0.04 | RECOVERY_ILLIQUID | -0.0144 |
| 1515z | 15:19:20 | DOWN | 0.01 | 0.26 | RECOVERY_OVER_TAKER_CAP | -0.0026 |
| 1520z | 15:21:54 | UP | 0.09 | 0.22 | RECOVERY_OVER_TAKER_CAP | -0.0198 |
| 1520z | 15:21:14 | DOWN | 0.48 | 0.04 | RECOVERY_COST_EXCEEDS_VALUE | +0.0208 |
| 1525z | 15:26:13 | UP | 0.32 | 0.06 | RECOVERY_COST_EXCEEDS_VALUE | -0.0192 |
| 1525z | 15:26:08 | DOWN | 0.57 | 0.05 | RECOVERY_COST_EXCEEDS_VALUE | +0.0215 |
| 1525z | 15:25:56 | UP | 0.40 | 0.05 | RECOVERY_COST_EXCEEDS_VALUE | -0.0200 |
| 1525z | 15:29:20 | UP | 0.21 | 0.09 | RECOVERY_COST_EXCEEDS_VALUE | -0.0189 |
| 1525z | 15:26:15 | DOWN | 0.67 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0066 |
| 1525z | 15:29:14 | UP | 0.24 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0048 |
| 1535z | 15:36:07 | DOWN | 0.08 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0016 |
| 1535z | 15:36:00 | DOWN | 0.10 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0020 |
| 1535z | 15:35:53 | UP | 0.89 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0022 |
| 1540z | 15:42:26 | UP | 0.86 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0028 |
| 1540z | 15:42:07 | UP | 0.85 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0030 |
| 1540z | 15:41:07 | DOWN | 0.33 | 0.03 | RECOVERY_BELOW_ZERO | -0.0099 |
| 1540z | 15:41:37 | UP | 0.64 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0108 |
| 1540z | 15:41:13 | UP | 0.76 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0048 |
| 1540z | 15:43:26 | DOWN | 0.01 | 0.11 | RECOVERY_OVER_TAKER_CAP | -0.0011 |
| 1540z | 15:41:25 | DOWN | 0.32 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0064 |
| 1540z | 15:41:49 | DOWN | 0.21 | 0.03 | RECOVERY_BELOW_ZERO | -0.0063 |
| 1540z | 15:40:47 | DOWN | 0.37 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0111 |
| 1540z | 15:42:33 | DOWN | 0.10 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0020 |
| 1540z | 15:40:53 | UP | 0.51 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0147 |
| 1540z | 15:41:55 | UP | 0.83 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0034 |
| 1540z | 15:43:21 | DOWN | 0.03 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0006 |
| 1540z | 15:40:40 | UP | 0.56 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0132 |
| 1540z | 15:41:30 | UP | 0.69 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0062 |
| 1540z | 15:41:32 | DOWN | 0.30 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0060 |
| 1540z | 15:42:08 | DOWN | 0.14 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0028 |
| 1540z | 15:42:02 | DOWN | 0.14 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0028 |
| 1555z | 15:55:42 | UP | 0.66 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0198 |
| 1555z | 15:56:11 | UP | 0.55 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0165 |
| 1555z | 15:56:44 | DOWN | 0.43 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0114 |
| 1555z | 15:56:42 | UP | 0.56 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0168 |
| 1555z | 15:56:37 | DOWN | 0.36 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0192 |
| 1555z | 15:56:06 | UP | 0.53 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0159 |
| 1555z | 15:55:16 | UP | 0.66 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0198 |
| 1555z | 15:55:24 | DOWN | 0.21 | 0.03 | RECOVERY_BELOW_ZERO | +0.0237 |
| 1555z | 15:55:44 | DOWN | 0.32 | 0.06 | RECOVERY_BELOW_ZERO | +0.0408 |
| 1555z | 15:57:12 | UP | 0.77 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0154 |
| 1555z | 15:56:24 | UP | 0.54 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0162 |
| 1555z | 15:56:19 | DOWN | 0.38 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0186 |
| 1600z | 16:03:46 | DOWN | 0.21 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0042 |
| 1600z | 16:00:36 | DOWN | 0.52 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | -0.0156 |
| 1600z | 16:03:53 | DOWN | 0.19 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0038 |
| 1600z | 16:00:34 | UP | 0.47 | 0.04 | RECOVERY_COST_EXCEEDS_VALUE | +0.0212 |
| 1600z | 16:00:48 | DOWN | 0.48 | 0.01 | RECOVERY_COST_EXCEEDS_VALUE | -0.0048 |
| 1600z | 16:03:52 | UP | 0.80 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0040 |
| 1600z | 16:03:40 | UP | 0.74 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0052 |
| 1600z | 16:04:00 | DOWN | 0.16 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0032 |
| 1605z | 16:08:51 | DOWN | 0.26 | 0.02 | RECOVERY_BELOW_ZERO | -0.0052 |
| 1605z | 16:09:03 | UP | 0.85 | 0.02 | RECOVERY_ILLIQUID | +0.0030 |
| 1605z | 16:05:38 | UP | 0.42 | 0.05 | RECOVERY_BELOW_ZERO | +0.0290 |
| 1605z | 16:05:44 | UP | 0.41 | 0.04 | RECOVERY_BELOW_ZERO | +0.0236 |
| 1605z | 16:05:27 | DOWN | 0.35 | 0.05 | RECOVERY_BELOW_ZERO | -0.0175 |
| 1605z | 16:05:45 | DOWN | 0.58 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | -0.0116 |
| 1605z | 16:08:50 | UP | 0.75 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0050 |
| 1610z | 16:13:24 | DOWN | 0.01 | 0.26 | RECOVERY_OVER_TAKER_CAP | -0.0026 |
| 1610z | 16:13:18 | DOWN | 0.04 | 0.08 | REPLACED_BY_CF_COMPLETION | -0.0032 |
| 1615z | 16:18:35 | UP | 0.29 | 0.06 | RECOVERY_COST_EXCEEDS_VALUE | -0.0174 |
| 1625z | 16:25:47 | DOWN | 0.45 | 0.04 | RECOVERY_BELOW_ZERO | -0.0180 |
| 1625z | 16:25:46 | UP | 0.54 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0138 |
| 1635z | 16:35:41 | DOWN | 0.37 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0111 |
| 1635z | 16:35:48 | DOWN | 0.41 | 0.04 | REPLACED_BY_CF_COMPLETION | -0.0164 |
| 1645z | 16:45:41 | UP | 0.57 | 0.03 | RECOVERY_COST_EXCEEDS_VALUE | +0.0129 |
| 1645z | 16:47:06 | UP | 0.34 | 0.05 | REPLACED_BY_CF_COMPLETION | +0.0330 |
| 1645z | 16:47:01 | UP | 0.46 | 0.03 | REPLACED_BY_CF_COMPLETION | +0.0162 |
| 1650z | 16:54:11 | DOWN | 0.33 | 0.04 | RECOVERY_BELOW_ZERO | -0.0132 |
| 1650z | 16:54:16 | UP | 0.73 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0054 |
| 1650z | 16:50:30 | UP | 0.48 | 0.04 | RECOVERY_BELOW_ZERO | +0.0208 |
| 1650z | 16:54:23 | DOWN | 0.18 | 0.02 | RECOVERY_BELOW_ZERO | -0.0036 |
| 1700z | 17:00:47 | UP | 0.32 | 0.06 | RECOVERY_COST_EXCEEDS_VALUE | -0.0192 |
| 1700z | 17:00:48 | DOWN | 0.67 | 0.02 | RECOVERY_COST_EXCEEDS_VALUE | +0.0066 |

E refuses 98 filled live orders; their settled contribution -0.0199 (profitable +0.5910, loss-making -0.6109). Note: a single leg's contribution depends on the winner; legs are complements, so per-leg sums are attribution, not a stand-alone P&L.

### B: live FILLED orders it would refuse

| window | created | side | px | qty | refusal | settled contribution |
|---|---|---|---|---|---|---|
| 1405z | 14:07:38 | UP | 0.95 | 0.02 | WIN_WIN_PROTECT | +0.0010 |
| 1405z | 14:05:30 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1405z | 14:07:17 | DOWN | 0.05 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0010 |
| 1405z | 14:05:37 | DOWN | 0.17 | 0.11 | REPLACED_BY_CF_COMPLETION | -0.0187 |
| 1405z | 14:08:20 | DOWN | 0.02 | 0.08 | REPLACED_BY_CF_COMPLETION | -0.0016 |
| 1405z | 14:05:35 | UP | 0.80 | 0.02 | WIN_WIN_PROTECT | +0.0040 |
| 1405z | 14:05:59 | DOWN | 0.18 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0036 |
| 1405z | 14:07:50 | DOWN | 0.14 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0028 |
| 1405z | 14:05:58 | UP | 0.80 | 0.02 | WIN_WIN_PROTECT | +0.0040 |
| 1405z | 14:05:42 | UP | 0.79 | 0.11 | WIN_WIN_PROTECT | +0.0231 |
| 1405z | 14:07:00 | UP | 0.93 | 0.02 | WIN_WIN_PROTECT | +0.0014 |
| 1405z | 14:06:42 | DOWN | 0.19 | 0.02 | REPLACED_BY_CF_COMPLETION | -0.0038 |
| 1405z | 14:06:30 | UP | 0.79 | 0.02 | WIN_WIN_PROTECT | +0.0042 |
| 1505z | 15:07:27 | DOWN | 0.73 | 0.02 | WIN_WIN_PROTECT | +0.0054 |
| 1505z | 15:07:43 | UP | 0.14 | 0.02 | WIN_WIN_PROTECT | -0.0028 |
| 1505z | 15:06:19 | DOWN | 0.70 | 0.02 | WIN_WIN_PROTECT | +0.0060 |
| 1505z | 15:05:11 | UP | 0.22 | 0.09 | WIN_WIN_PROTECT | -0.0198 |
| 1505z | 15:06:02 | DOWN | 0.71 | 0.05 | WIN_WIN_PROTECT | +0.0145 |
| 1505z | 15:06:25 | UP | 0.21 | 0.02 | WIN_WIN_PROTECT | -0.0042 |
| 1505z | 15:05:50 | UP | 0.35 | 0.05 | WIN_WIN_PROTECT | -0.0175 |
| 1505z | 15:06:59 | DOWN | 0.75 | 0.02 | WIN_WIN_PROTECT | +0.0050 |
| 1505z | 15:07:05 | DOWN | 0.71 | 0.06 | WIN_WIN_PROTECT | +0.0174 |
| 1505z | 15:08:13 | UP | 0.30 | 0.06 | WIN_WIN_PROTECT | -0.0180 |
| 1505z | 15:06:58 | UP | 0.24 | 0.08 | WIN_WIN_PROTECT | -0.0192 |
| 1505z | 15:05:13 | DOWN | 0.77 | 0.02 | WIN_WIN_PROTECT | +0.0046 |
| 1505z | 15:05:18 | DOWN | 0.74 | 0.07 | WIN_WIN_PROTECT | +0.0182 |
| 1510z | 15:13:13 | DOWN | 0.36 | 0.03 | WIN_WIN_PROTECT | -0.0108 |
| 1510z | 15:14:13 | DOWN | 0.56 | 0.01 | END_OF_WINDOW_NO_EXTEND | -0.0056 |
| 1510z | 15:10:51 | DOWN | 0.67 | 0.02 | WIN_WIN_PROTECT | -0.0134 |
| 1510z | 15:11:42 | DOWN | 0.62 | 0.04 | WIN_WIN_PROTECT | -0.0248 |
| 1510z | 15:12:30 | DOWN | 0.57 | 0.02 | WIN_WIN_PROTECT | -0.0114 |
| 1510z | 15:10:39 | DOWN | 0.71 | 0.02 | WIN_WIN_PROTECT | -0.0142 |
| 1510z | 15:11:36 | DOWN | 0.67 | 0.02 | WIN_WIN_PROTECT | -0.0134 |
| 1510z | 15:14:30 | DOWN | 0.50 | 0.08 | END_OF_WINDOW_NO_EXTEND | -0.0400 |
| 1510z | 15:14:24 | UP | 0.63 | 0.03 | END_OF_WINDOW_NO_EXTEND | +0.0111 |
| 1510z | 15:13:35 | DOWN | 0.19 | 0.05 | WIN_WIN_PROTECT | -0.0095 |
| 1510z | 15:11:35 | UP | 0.31 | 0.06 | WIN_WIN_PROTECT | +0.0414 |
| 1510z | 15:13:12 | UP | 0.65 | 0.03 | WIN_WIN_PROTECT | +0.0105 |
| 1510z | 15:13:05 | UP | 0.54 | 0.03 | WIN_WIN_PROTECT | +0.0138 |
| 1510z | 15:13:24 | UP | 0.67 | 0.02 | WIN_WIN_PROTECT | +0.0066 |
| 1510z | 15:10:58 | UP | 0.35 | 0.02 | WIN_WIN_PROTECT | +0.0130 |
| 1510z | 15:14:12 | UP | 0.42 | 0.04 | END_OF_WINDOW_NO_EXTEND | +0.0232 |
| 1510z | 15:10:44 | DOWN | 0.61 | 0.05 | WIN_WIN_PROTECT | -0.0305 |
| 1510z | 15:14:19 | UP | 0.70 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0060 |
| 1510z | 15:12:28 | UP | 0.42 | 0.04 | WIN_WIN_PROTECT | +0.0232 |
| 1510z | 15:10:37 | UP | 0.28 | 0.07 | WIN_WIN_PROTECT | +0.0504 |
| 1510z | 15:13:00 | DOWN | 0.36 | 0.04 | WIN_WIN_PROTECT | -0.0144 |
| 1510z | 15:12:53 | UP | 0.49 | 0.04 | WIN_WIN_PROTECT | +0.0204 |
| 1510z | 15:12:47 | DOWN | 0.60 | 0.02 | WIN_WIN_PROTECT | -0.0120 |
| 1515z | 15:19:13 | UP | 0.97 | 0.05 | END_OF_WINDOW_NO_EXTEND | +0.0015 |
| 1515z | 15:19:15 | DOWN | 0.02 | 0.05 | END_OF_WINDOW_NO_EXTEND | -0.0010 |
| 1515z | 15:19:20 | DOWN | 0.01 | 0.26 | END_OF_WINDOW_NO_EXTEND | -0.0026 |
| 1520z | 15:22:08 | DOWN | 0.74 | 0.01 | WIN_WIN_PROTECT | +0.0026 |
| 1520z | 15:22:01 | DOWN | 0.72 | 0.22 | WIN_WIN_PROTECT | +0.0616 |
| 1520z | 15:22:07 | UP | 0.23 | 0.08 | WIN_WIN_PROTECT | -0.0184 |
| 1520z | 15:22:22 | DOWN | 0.78 | 0.02 | WIN_WIN_PROTECT | +0.0044 |
| 1520z | 15:22:13 | DOWN | 0.72 | 0.07 | WIN_WIN_PROTECT | +0.0196 |
| 1520z | 15:21:54 | UP | 0.09 | 0.22 | WIN_WIN_PROTECT | -0.0198 |
| 1520z | 15:22:20 | UP | 0.21 | 0.02 | WIN_WIN_PROTECT | -0.0042 |
| 1520z | 15:21:19 | UP | 0.48 | 0.04 | WIN_WIN_PROTECT | -0.0192 |
| 1520z | 15:21:14 | DOWN | 0.48 | 0.04 | WIN_WIN_PROTECT | +0.0208 |
| 1525z | 15:26:13 | UP | 0.32 | 0.06 | WIN_WIN_PROTECT | -0.0192 |
| 1525z | 15:26:08 | DOWN | 0.57 | 0.05 | WIN_WIN_PROTECT | +0.0215 |
| 1525z | 15:26:37 | DOWN | 0.60 | 0.03 | WIN_WIN_PROTECT | +0.0120 |
| 1525z | 15:26:43 | UP | 0.35 | 0.03 | WIN_WIN_PROTECT | -0.0105 |
| 1525z | 15:25:56 | UP | 0.40 | 0.05 | WIN_WIN_PROTECT | -0.0200 |
| 1525z | 15:29:20 | UP | 0.21 | 0.09 | END_OF_WINDOW_NO_EXTEND | -0.0189 |
| 1525z | 15:29:09 | DOWN | 0.70 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0060 |
| 1525z | 15:26:20 | DOWN | 0.61 | 0.04 | WIN_WIN_PROTECT | +0.0156 |
| 1525z | 15:26:15 | DOWN | 0.67 | 0.02 | WIN_WIN_PROTECT | +0.0066 |
| 1525z | 15:29:14 | UP | 0.24 | 0.02 | END_OF_WINDOW_NO_EXTEND | -0.0048 |
| 1535z | 15:36:07 | DOWN | 0.08 | 0.02 | WIN_WIN_PROTECT | -0.0016 |
| 1535z | 15:35:53 | UP | 0.89 | 0.02 | WIN_WIN_PROTECT | +0.0022 |
| 1540z | 15:42:26 | UP | 0.86 | 0.02 | WIN_WIN_PROTECT | +0.0028 |
| 1540z | 15:42:07 | UP | 0.85 | 0.02 | WIN_WIN_PROTECT | +0.0030 |
| 1540z | 15:42:38 | UP | 0.95 | 0.02 | WIN_WIN_PROTECT | +0.0010 |
| 1540z | 15:41:07 | DOWN | 0.33 | 0.03 | WIN_WIN_PROTECT | -0.0099 |
| 1540z | 15:41:37 | UP | 0.64 | 0.03 | WIN_WIN_PROTECT | +0.0108 |
| 1540z | 15:41:13 | UP | 0.76 | 0.02 | WIN_WIN_PROTECT | +0.0048 |
| 1540z | 15:43:26 | DOWN | 0.01 | 0.11 | WIN_WIN_PROTECT | -0.0011 |
| 1540z | 15:41:25 | DOWN | 0.32 | 0.02 | WIN_WIN_PROTECT | -0.0064 |
| 1540z | 15:41:49 | DOWN | 0.21 | 0.03 | WIN_WIN_PROTECT | -0.0063 |
| 1540z | 15:40:47 | DOWN | 0.37 | 0.03 | WIN_WIN_PROTECT | -0.0111 |
| 1540z | 15:42:33 | DOWN | 0.10 | 0.02 | WIN_WIN_PROTECT | -0.0020 |
| 1540z | 15:40:53 | UP | 0.51 | 0.03 | WIN_WIN_PROTECT | +0.0147 |
| 1540z | 15:41:55 | UP | 0.83 | 0.02 | WIN_WIN_PROTECT | +0.0034 |
| 1540z | 15:40:40 | UP | 0.56 | 0.03 | WIN_WIN_PROTECT | +0.0132 |
| 1540z | 15:41:30 | UP | 0.69 | 0.02 | WIN_WIN_PROTECT | +0.0062 |
| 1540z | 15:41:32 | DOWN | 0.30 | 0.02 | WIN_WIN_PROTECT | -0.0060 |
| 1540z | 15:42:08 | DOWN | 0.14 | 0.02 | WIN_WIN_PROTECT | -0.0028 |
| 1540z | 15:42:02 | DOWN | 0.14 | 0.02 | WIN_WIN_PROTECT | -0.0028 |
| 1555z | 15:55:42 | UP | 0.66 | 0.03 | WIN_WIN_PROTECT | -0.0198 |
| 1555z | 15:56:11 | UP | 0.55 | 0.03 | WIN_WIN_PROTECT | -0.0165 |
| 1555z | 15:56:44 | DOWN | 0.43 | 0.02 | WIN_WIN_PROTECT | +0.0114 |
| 1555z | 15:56:42 | UP | 0.56 | 0.03 | WIN_WIN_PROTECT | -0.0168 |
| 1555z | 15:56:37 | DOWN | 0.36 | 0.03 | WIN_WIN_PROTECT | +0.0192 |
| 1555z | 15:56:06 | UP | 0.53 | 0.03 | WIN_WIN_PROTECT | -0.0159 |
| 1555z | 15:56:49 | DOWN | 0.38 | 0.01 | WIN_WIN_PROTECT | +0.0062 |
| 1555z | 15:55:16 | UP | 0.66 | 0.03 | WIN_WIN_PROTECT | -0.0198 |
| 1555z | 15:55:24 | DOWN | 0.21 | 0.03 | WIN_WIN_PROTECT | +0.0237 |
| 1555z | 15:55:44 | DOWN | 0.32 | 0.06 | WIN_WIN_PROTECT | +0.0408 |
| 1555z | 15:57:12 | UP | 0.77 | 0.02 | WIN_WIN_PROTECT | -0.0154 |
| 1555z | 15:56:24 | UP | 0.54 | 0.03 | WIN_WIN_PROTECT | -0.0162 |
| 1555z | 15:56:19 | DOWN | 0.38 | 0.03 | WIN_WIN_PROTECT | +0.0186 |
| 1600z | 16:03:46 | DOWN | 0.21 | 0.02 | WIN_WIN_PROTECT | -0.0042 |
| 1600z | 16:00:36 | DOWN | 0.52 | 0.03 | WIN_WIN_PROTECT | -0.0156 |
| 1600z | 16:03:53 | DOWN | 0.19 | 0.02 | WIN_WIN_PROTECT | -0.0038 |
| 1600z | 16:00:34 | UP | 0.47 | 0.04 | WIN_WIN_PROTECT | +0.0212 |
| 1600z | 16:00:48 | DOWN | 0.48 | 0.01 | WIN_WIN_PROTECT | -0.0048 |
| 1600z | 16:03:52 | UP | 0.80 | 0.02 | WIN_WIN_PROTECT | +0.0040 |
| 1600z | 16:03:40 | UP | 0.74 | 0.02 | WIN_WIN_PROTECT | +0.0052 |
| 1600z | 16:04:00 | DOWN | 0.16 | 0.02 | WIN_WIN_PROTECT | -0.0032 |
| 1605z | 16:08:51 | DOWN | 0.26 | 0.02 | WIN_WIN_PROTECT | -0.0052 |
| 1605z | 16:09:03 | UP | 0.85 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0030 |
| 1605z | 16:05:38 | UP | 0.42 | 0.05 | WIN_WIN_PROTECT | +0.0290 |
| 1605z | 16:05:44 | UP | 0.41 | 0.04 | WIN_WIN_PROTECT | +0.0236 |
| 1605z | 16:05:27 | DOWN | 0.35 | 0.05 | WIN_WIN_PROTECT | -0.0175 |
| 1605z | 16:05:45 | DOWN | 0.58 | 0.02 | WIN_WIN_PROTECT | -0.0116 |
| 1605z | 16:08:50 | UP | 0.75 | 0.02 | WIN_WIN_PROTECT | +0.0050 |
| 1610z | 16:13:18 | DOWN | 0.04 | 0.08 | REPLACED_BY_CF_COMPLETION | -0.0032 |
| 1615z | 16:18:35 | UP | 0.29 | 0.06 | WIN_WIN_PROTECT | -0.0174 |
| 1625z | 16:25:53 | UP | 0.45 | 0.01 | WIN_WIN_PROTECT | +0.0055 |
| 1625z | 16:26:26 | DOWN | 0.49 | 0.04 | WIN_WIN_PROTECT | -0.0196 |
| 1625z | 16:26:53 | DOWN | 0.31 | 0.06 | WIN_WIN_PROTECT | -0.0186 |
| 1625z | 16:25:47 | DOWN | 0.45 | 0.04 | WIN_WIN_PROTECT | -0.0180 |
| 1625z | 16:25:46 | UP | 0.54 | 0.03 | WIN_WIN_PROTECT | +0.0138 |
| 1625z | 16:26:14 | UP | 0.44 | 0.04 | WIN_WIN_PROTECT | +0.0224 |
| 1635z | 16:35:41 | DOWN | 0.37 | 0.03 | REPLACED_BY_CF_COMPLETION | -0.0111 |
| 1635z | 16:35:48 | DOWN | 0.41 | 0.04 | REPLACED_BY_CF_COMPLETION | -0.0164 |
| 1635z | 16:39:10 | UP | 0.81 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0038 |
| 1645z | 16:46:03 | UP | 0.63 | 0.03 | WIN_WIN_PROTECT | +0.0111 |
| 1645z | 16:46:05 | DOWN | 0.36 | 0.05 | WIN_WIN_PROTECT | -0.0180 |
| 1645z | 16:45:41 | UP | 0.57 | 0.03 | WIN_WIN_PROTECT | +0.0129 |
| 1645z | 16:45:48 | DOWN | 0.39 | 0.03 | WIN_WIN_PROTECT | -0.0117 |
| 1645z | 16:47:18 | DOWN | 0.44 | 0.05 | WIN_WIN_PROTECT | -0.0220 |
| 1645z | 16:47:06 | UP | 0.34 | 0.05 | WIN_WIN_PROTECT | +0.0330 |
| 1645z | 16:46:38 | UP | 0.53 | 0.01 | WIN_WIN_PROTECT | +0.0047 |
| 1645z | 16:46:31 | UP | 0.52 | 0.03 | WIN_WIN_PROTECT | +0.0144 |
| 1645z | 16:47:51 | DOWN | 0.39 | 0.02 | WIN_WIN_PROTECT | -0.0078 |
| 1645z | 16:46:10 | UP | 0.56 | 0.02 | WIN_WIN_PROTECT | +0.0088 |
| 1645z | 16:46:33 | DOWN | 0.47 | 0.04 | WIN_WIN_PROTECT | -0.0188 |
| 1645z | 16:47:01 | UP | 0.46 | 0.03 | WIN_WIN_PROTECT | +0.0162 |
| 1645z | 16:46:45 | DOWN | 0.56 | 0.03 | WIN_WIN_PROTECT | -0.0168 |
| 1650z | 16:54:11 | DOWN | 0.33 | 0.04 | END_OF_WINDOW_NO_EXTEND | -0.0132 |
| 1650z | 16:54:28 | UP | 0.79 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0042 |
| 1650z | 16:54:16 | UP | 0.73 | 0.02 | END_OF_WINDOW_NO_EXTEND | +0.0054 |
| 1650z | 16:50:30 | UP | 0.48 | 0.04 | WIN_WIN_PROTECT | +0.0208 |
| 1650z | 16:54:23 | DOWN | 0.18 | 0.02 | END_OF_WINDOW_NO_EXTEND | -0.0036 |
| 1655z | 16:59:02 | UP | 0.62 | 0.02 | END_OF_WINDOW_NO_EXTEND | -0.0124 |
| 1655z | 16:58:27 | UP | 0.88 | 0.02 | PAIRED_LOSING_NO_DEEPEN | -0.0176 |
| 1700z | 17:01:13 | UP | 0.48 | 0.04 | WIN_WIN_PROTECT | -0.0192 |
| 1700z | 17:01:00 | UP | 0.47 | 0.04 | WIN_WIN_PROTECT | -0.0188 |
| 1700z | 17:01:08 | DOWN | 0.57 | 0.04 | WIN_WIN_PROTECT | +0.0172 |
| 1700z | 17:00:55 | DOWN | 0.59 | 0.04 | WIN_WIN_PROTECT | +0.0164 |
| 1700z | 17:00:47 | UP | 0.32 | 0.06 | WIN_WIN_PROTECT | -0.0192 |
| 1700z | 17:00:48 | DOWN | 0.67 | 0.02 | WIN_WIN_PROTECT | +0.0066 |

B refuses 156 filled live orders; their settled contribution -0.0041 (profitable +0.9908, loss-making -0.9949). Note: a single leg's contribution depends on the winner; legs are complements, so per-leg sums are attribution, not a stand-alone P&L.

## Executable whole-position recoveries not taken by legacy (actual inventory)

54 steps

| window | utc | t s | side | exec ask | displayed own depth | qty | fee/sh | payoffs before (UP/DN) | after | legacy why | side refusals | legacy working on that side | legacy crossed | supported by next recorded step |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1405z | 14:06:04 | 64.62 | DOWN | 0.2500 | 78.7000 | 0.02 | 0.0178 | 0.0186/-0.0014 | 0.0132/0.0132 | HEAVY_SIDE_BELOW_COST | {"DOWN": null, "UP": "HEAVY_SIDE_BELOW_COST"} | 0.18 | False | True |
| 1405z | 14:06:09 | 69.79 | DOWN | 0.2500 | 1060.0000 | 0.02 | 0.0178 | 0.0186/-0.0014 | 0.0132/0.0132 | HEAVY_SIDE_BELOW_COST | {"DOWN": null, "UP": "HEAVY_SIDE_BELOW_COST"} | 0.18 | False | False |
| 1405z | 14:06:15 | 74.91 | DOWN | 0.3100 | 19.5400 | 0.02 | 0.0203 | 0.0186/-0.0014 | 0.0120/0.0120 | HEAVY_SIDE_BELOW_COST | {"DOWN": null, "UP": "HEAVY_SIDE_BELOW_COST"} | 0.18 | False | True |
| 1405z | 14:06:20 | 80.03 | DOWN | 0.2200 | 1162.0400 | 0.02 | 0.0163 | 0.0186/-0.0014 | 0.0139/0.0139 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.18 | False | True |
| 1405z | 14:06:25 | 85.16 | DOWN | 0.2200 | 1538.7600 | 0.02 | 0.0163 | 0.0186/-0.0014 | 0.0139/0.0139 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.18 | False | True |
| 1405z | 14:06:37 | 97.22 | DOWN | 0.2700 | 1137.1400 | 0.02 | 0.0187 | 0.0192/-0.0008 | 0.0134/0.0134 | REQUOTE_CANCEL_PENDING | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "HEAVY_SIDE_BELOW_COST"} | - | False | True |
| 1405z | 14:06:42 | 102.53 | DOWN | 0.2000 | 15.0000 | 0.02 | 0.0152 | 0.0192/-0.0008 | 0.0149/0.0149 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.19 | False | True |
| 1405z | 14:07:07 | 126.83 | DOWN | 0.0800 | 1137.0000 | 0.02 | 0.0070 | 0.0168/-0.0032 | 0.0151/0.0151 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1405z | 14:07:12 | 132.12 | DOWN | 0.0500 | 1225.1900 | 0.02 | 0.0045 | 0.0168/-0.0032 | 0.0157/0.0157 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1405z | 14:07:17 | 137.26 | DOWN | 0.0400 | 3264.8100 | 0.02 | 0.0036 | 0.0168/-0.0032 | 0.0159/0.0159 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.05 | True | True |
| 1405z | 14:07:45 | 165.26 | DOWN | 0.1000 | 15.0000 | 0.02 | 0.0086 | 0.0168/-0.0032 | 0.0146/0.0146 | REQUOTE_CANCEL_PENDING | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1405z | 14:07:50 | 170.52 | DOWN | 0.1500 | 1089.0500 | 0.02 | 0.0121 | 0.0168/-0.0032 | 0.0136/0.0136 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.14 | False | True |
| 1505z | 15:07:33 | 152.56 | UP | 0.2500 | 1194.4500 | 0.02 | 0.0178 | -0.009000/0.011000 | 0.0056/0.0056 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | - | False | True |
| 1505z | 15:07:38 | 158.07 | UP | 0.1900 | 1086.0000 | 0.02 | 0.0146 | -0.009000/0.011000 | 0.0069/0.0069 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | - | False | True |
| 1505z | 15:07:43 | 163.49 | UP | 0.1500 | 1057.4100 | 0.02 | 0.0121 | -0.009000/0.011000 | 0.0078/0.0078 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | 0.14 | False | False |
| 1505z | 15:08:20 | 200.32 | DOWN | 0.7600 | 162.0000 | 0.06 | 0.0173 | 0.050200/-0.009800 | 0.0036/0.0036 | REQUOTE_CANCEL_PENDING | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "HEAVY_SIDE_BELOW_COST"} | - | False | False |
| 1510z | 15:10:58 | 56.89 | UP | 0.3700 | 456.3400 | 0.01 | 0.0221 | -0.004500/0.015500 | 0.0016/0.0116 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | 0.35 | False | False |
| 1510z | 15:11:03 | 63.52 | UP | 0.4000 | 251.0000 | 0.01 | 0.0228 | -0.004500/0.015500 | 0.0013/0.0113 | HEAVY_SIDE_BELOW_COST | {"DOWN": "HEAVY_SIDE_BELOW_COST", "UP": null} | 0.35 | False | True |
| 1510z | 15:13:00 | 179.67 | DOWN | 0.3500 | 265.6300 | 0.03 | 0.0216 | 0.031900/-0.008100 | 0.0208/0.0108 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.36 | True | False |
| 1510z | 15:13:29 | 209.75 | DOWN | 0.3800 | 363.6500 | 0.05 | 0.0224 | 0.039500/-0.010500 | 0.0194/0.0194 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1510z | 15:13:35 | 214.9 | DOWN | 0.1800 | 28.0400 | 0.04 | 0.0140 | 0.039500/-0.010500 | 0.0317/0.0217 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.19 | True | True |
| 1525z | 15:26:03 | 62.64 | DOWN | 0.5500 | 531.8700 | 0.05 | 0.0235 | 0.032800/-0.017200 | 0.0041/0.0041 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1525z | 15:29:14 | 254.26 | UP | 0.2300 | 80.0000 | 0.02 | 0.0168 | -0.005200/0.014800 | 0.0099/0.0099 | STRADDLE_COMPLETING_CROSS | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | 0.24 | True | True |
| 1540z | 15:41:02 | 60.38 | DOWN | 0.4500 | 13.6900 | 0.03 | 0.0235 | 0.017700/-0.012300 | 0.0035/0.0035 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1540z | 15:41:07 | 67.37 | DOWN | 0.3200 | 344.5400 | 0.02 | 0.0207 | 0.017700/-0.012300 | 0.0109/0.0009 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.33 | True | True |
| 1540z | 15:41:20 | 79.71 | DOWN | 0.2900 | 1.8200 | 0.02 | 0.0196 | 0.012900/-0.007100 | 0.0067/0.0067 | STRADDLE_COMPLETING_CROSS | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1540z | 15:41:44 | 104.22 | DOWN | 0.2400 | 298.4200 | 0.03 | 0.0173 | 0.017500/-0.012500 | 0.0098/0.0098 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1540z | 15:41:49 | 109.41 | DOWN | 0.2000 | 380.0000 | 0.03 | 0.0152 | 0.017500/-0.012500 | 0.0110/0.0110 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.21 | True | True |
| 1540z | 15:42:02 | 121.62 | DOWN | 0.1300 | 80.0100 | 0.02 | 0.0107 | 0.015200/-0.004800 | 0.0124/0.0124 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.14 | True | False |
| 1540z | 15:42:33 | 153.13 | DOWN | 0.0900 | 761.7900 | 0.02 | 0.0078 | 0.015400/-0.004600 | 0.0134/0.0134 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.10 | True | True |
| 1540z | 15:42:45 | 165.48 | DOWN | 0.0400 | 593.4800 | 0.02 | 0.0036 | 0.014800/-0.005200 | 0.0139/0.0139 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1540z | 15:42:50 | 170.69 | DOWN | 0.0600 | 274.8900 | 0.02 | 0.0054 | 0.014800/-0.005200 | 0.0135/0.0135 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1540z | 15:42:55 | 175.77 | DOWN | 0.0400 | 1134.0400 | 0.02 | 0.0036 | 0.014800/-0.005200 | 0.0139/0.0139 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1540z | 15:43:00 | 180.84 | DOWN | 0.0400 | 1840.7700 | 0.02 | 0.0036 | 0.014800/-0.005200 | 0.0139/0.0139 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1540z | 15:43:05 | 185.92 | DOWN | 0.0400 | 380.7100 | 0.02 | 0.0036 | 0.014800/-0.005200 | 0.0139/0.0139 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1540z | 15:43:11 | 191.0 | DOWN | 0.0300 | 1004.4400 | 0.02 | 0.0028 | 0.014800/-0.005200 | 0.0141/0.0141 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1540z | 15:43:16 | 196.08 | DOWN | 0.0400 | 486.3000 | 0.02 | 0.0036 | 0.014800/-0.005200 | 0.0139/0.0139 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1540z | 15:43:21 | 201.16 | DOWN | 0.0200 | 1539.9200 | 0.02 | 0.0019 | 0.014800/-0.005200 | 0.0144/0.0144 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.03 | True | True |
| 1555z | 15:56:01 | 60.11 | UP | 0.6700 | 1022.7500 | 0.03 | 0.0210 | -0.003600/0.026400 | 0.0057/0.0057 | HEAVY_SIDE_BELOW_COST | {"DOWN": "HEAVY_SIDE_BELOW_COST", "UP": null} | - | False | False |
| 1555z | 15:56:19 | 78.56 | DOWN | 0.3900 | 7.7000 | 0.02 | 0.0226 | 0.024000/-0.006000 | 0.0157/0.0057 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.38 | False | False |
| 1555z | 15:56:31 | 91.08 | DOWN | 0.5000 | 357.0200 | 0.03 | 0.0238 | 0.026400/-0.003600 | 0.0107/0.0107 | REQUOTE_CANCEL_PENDING | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "HEAVY_SIDE_BELOW_COST"} | - | False | True |
| 1555z | 15:56:37 | 96.62 | DOWN | 0.3700 | 61.9000 | 0.02 | 0.0221 | 0.026400/-0.003600 | 0.0186/0.0086 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.36 | False | False |
| 1600z | 16:00:42 | 41.12 | DOWN | 0.5000 | 532.0000 | 0.01 | 0.0238 | 0.007200/-0.002800 | 0.0020/0.0020 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1605z | 16:05:33 | 32.04 | UP | 0.5100 | 352.6100 | 0.05 | 0.0237 | -0.016800/0.033200 | 0.0065/0.0065 | PAYOFF_NO_QUANTITY | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | - | False | True |
| 1610z | 16:13:18 | 198.6 | DOWN | 0.0300 | 547.0000 | 0.08 | 0.0028 | 0.032000/-0.048000 | 0.0294/0.0294 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.04 | True | True |
| 1615z | 16:15:30 | 29.28 | DOWN | 0.6200 | 1101.8400 | 0.07 | 0.0224 | 0.049700/-0.020300 | 0.0047/0.0047 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1635z | 16:39:17 | 257.51 | DOWN | 0.2400 | 250.0000 | 0.02 | 0.0173 | 0.008900/-0.011100 | 0.0038/0.0038 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1635z | 16:39:23 | 262.71 | DOWN | 0.3500 | 288.0000 | 0.02 | 0.0216 | 0.008900/-0.011100 | 0.0015/0.0015 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1645z | 16:46:55 | 115.77 | UP | 0.4100 | 1.0000 | 0.03 | 0.0230 | -0.012600/0.017400 | 0.0044/0.0044 | STRADDLE_COMPLETING_CROSS | {"DOWN": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge", "UP": null} | - | False | False |
| 1645z | 16:47:13 | 133.13 | DOWN | 0.6700 | 85.5000 | 0.05 | 0.0210 | 0.036600/-0.013400 | 0.0020/0.0020 | REQUOTE_CANCEL_PENDING | {"DOWN": "REQUOTE_CANCEL_PENDING", "UP": "HEAVY_SIDE_BELOW_COST"} | - | False | False |
| 1650z | 16:50:37 | 37.08 | DOWN | 0.4400 | 1058.0000 | 0.04 | 0.0234 | 0.021700/-0.018300 | 0.0032/0.0032 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1650z | 16:50:43 | 42.82 | DOWN | 0.4600 | 179.0000 | 0.04 | 0.0236 | 0.021700/-0.018300 | 0.0024/0.0024 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | False |
| 1650z | 16:54:05 | 245.22 | DOWN | 0.4400 | 350.0000 | 0.04 | 0.0234 | 0.021700/-0.018300 | 0.0032/0.0032 | PAYOFF_NO_QUANTITY | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | - | False | True |
| 1650z | 16:54:23 | 262.99 | DOWN | 0.1700 | 336.4100 | 0.02 | 0.0134 | 0.014300/-0.005700 | 0.0106/0.0106 | STRADDLE_COMPLETING_CROSS | {"DOWN": null, "UP": "PAYOFF_NO_QUANTITY:HOLD:negative_edge_not_a_hedge"} | 0.18 | True | False |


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
