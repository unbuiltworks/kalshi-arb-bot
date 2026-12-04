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
