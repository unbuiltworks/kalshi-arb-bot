# PMUS_EDGE_TAKER bounded live probe: authorization package (5 Dec 2026)

> **NOT AUTHORIZED. This needs separate, explicit owner approval.**
>
> Nothing in this package has been deployed, armed or set. No Railway variable or service was changed and no order was placed, previewed or cancelled. Railway was used read-only: service, deployment and variable *names*, plus logs. The deploy steps in section 9 are written down only.

Status labels used here: **replay → shadow/paper → live probe → submitted → filled → settled → realized**. Every P&L figure below is PAPER on displayed public books unless it says otherwise. None of it is realized.

## 1. What this probe is for

The strategy is the intl→PMUS price-convergence taker (`PMUS_EDGE_TAKER`).
- **Entry.** An IOC limit BUY at the PMUS ask, when the fresh international Polymarket CLOB fair beats the ask by at least the class threshold after fees. The threshold is 3c for US sports and 2c for tennis singles.
- **Exit.** A position-reducing IOC SELL at the bid. It fires when the remaining edge is ≤ 0, at 30 s unless the remaining edge is at least 1c, and at 300 s at the latest.

The probe has a narrow purpose. It proves the live mechanics: IOC entry, held-quantity SELL, fee per fill, reconciliation and the durable stops. It also compares each live action against the frozen rule. It is **not** meant to show profitability: at the sizes the risk budget allows, P&L per trip is about $0.001–$0.01.

## 2. Root cause: why the 2–4 Dec campaign made zero taker trades

The campaign did run. Release `release/pmus-edge-taker-86601f8a8` at SHA `09425965d` was deployed on `pmus-spring-l5-probe`, and windows 1, 2 and 4 opened. It sent **zero** taker orders: no `TAKER_TRADE`, `TAKER_HALT` or `round_trip_ok` line appears in any deployment's logs. The "never authorized or run" wording in the intl-lead report is wrong: the windows ran but made no taker trades.

| # | Cause | Evidence (Railway logs, read-only) |
|---|---|---|
| 1 | **Market selection.** Every window was an NBA game. The replay had no NBA support: ENGINE trades exist only in CBB (1.60 round trips per market-hour), CFB (1.32) and tennis (1.15). NFL showed 0 in 10 market-hours and the US-pro tape 0 in 27. | Window 1 (DEN-PHI): 69 sampled evaluations, all `edge_below_threshold`, max +0.5c. Window 4 (CLE-CHI): 108 `edge_below_threshold` (max +2c, median −1.2c) against a 3c threshold. |
| 2 | **Operations.** Windows 3 (tennis) and 5 never opened. The lock still read the old window end. Only about 4.5–5 eligible market-hours ran. | `submission_lock` reads `window_ended`. |
| 3 | **Account-risk reader unreadable.** It blocked window 2 for about an hour. | `ACCOUNT_RISK_SAYS_UNREADABLE` → `new_block:account_risk`, 03:41–04:35Z on 3 Dec. |
| 4 | **The taker-only switch leaked.** `PMUS_EDGE_TAKER_ONLY` was checked only inside the best-bid pass. Maker paths (`rn1_open` / trading-led) still sent bids, and one 0.4 YES @0.27 maker fill left a position open. The taker then logged `position_open` for the rest of the window. | MIN-LAC: `FILL_MARKOUT` 0.4 @0.27 at 05:48 (order E3D1YTHG15P9), `ORDER` `rn1_open` lane `trading_led` at 0.89–0.91 around 06:00, `position_open` from 04:57. |
| 5 | **Late-game and band gates.** `late:Q4` cut the NBA windows short, and a fair band wider than 5c gave `no_fresh_intl_fair`. | Window 2 from 05:23; window 4: 6 `late:Q4`, 12 `no_fresh_intl_fair`. |
| — | Not causes. | Fair age was fresh and causal: age 0 in 36 of 69 samples, p90 0.4 s. There were no IOC misses or exit failures, because no taker order was ever sent. |

## 3. Release candidate (local only, not pushed)

| Item | Value |
|---|---|
| Base (deployed now) | `09425965d52868e9c5fe2f5f74f2a9a65cde6d90` (`release/pmus-edge-taker-86601f8a8`, Railway deployment `4ea51db3`, SUCCESS since 3 Dec 12:09Z) |
| RC commit | **`d40c7ebc1b28720445fb4ae139d2ad93843f49f7`**, branch `l5-edge-taker-rc` (2 commits: `8b65b0194` + `d40c7ebc1`), worktree `/home/user/wt-edge` |
| Bundle | `reports/evidence/edge_taker_rc_20261205/l5-edge-taker-rc.bundle`, sha256 `ef403e036abf84eae6145f510677cac2a1fc10881d59a7db93ee8a6a6f1f3909`. Verified with `git bundle verify` against the base: it requires `09425965d`. |
| Patch | `reports/evidence/edge_taker_rc_20261205/l5-edge-taker-rc-d40c7ebc1.patch` (2-patch mbox), sha256 `c9fb7b8fa892b3c4cf13c158e03a8139915ed3d70f3c34d30b6f050971375241`. Applied to a clean `09425965d` checkout with `git am`, it gives the identical tree `e03c7f758b3a96414c48e0e69e34059bddbc3b13`. |
| Diff | `src/pmus_sports_two_sided.py` +187/−3; `tests/test_pmus_edge_taker_rc.py` +706 (new) |
| Rollback | Redeploy Railway deployment `4ea51db3` (SHA `09425965d`) with `PMUS_EDGE_TAKER=0` and `PMUS_TWO_SIDED_SUBMISSION_LOCK=1` |

### Changes

Every change is default-off or behaviour-preserving. ENGINE defaults are frozen and asserted in tests.

1. **Taker-only place gate.** With `PMUS_EDGE_TAKER_ONLY=1`, `Engine.place` refuses every stage not prefixed `edge_taker_` and logs `place_refused_taker_only`. In `d40c7ebc1` this holds whatever `PMUS_EDGE_TAKER` is set to, so with the taker off no order path remains. This fixes cause 4. Cancels are unaffected. An AST test pins down that orders reach the venue only through `Engine.place`, after this gate.
2. **`PMUS_EDGE_TAKER_EXACT_DECISION_FEE=1`.** The entry edge and expected round trip use the unrounded fee θ·p·(1−p) per contract. A minimum-size order is charged $0.00 after banker's rounding, and without this flag the 3c/2c thresholds would admit trades the replayed rule never took. Accounting still uses the rounded per-order charge, recorded in `fee_pc_charged`.
3. **`PMUS_EDGE_TAKER_STRICT_RISK=1`.** Three effects:
   - The cumulative stop reserves `max_usd + ceil_cent(θ_cons·max_usd + 0.005)` for the next entry, with θ_cons = `PMUS_EDGE_TAKER_FEE_THETA_CONS` (default 0.11, the market's published app coefficient).
   - It also counts every still-held taker position in any market at entry cost plus fee. An exit that never fills settles at $0. This check declines new entries without latching (`cumulative_loss_room_open`).
   - A taker position that disappears without our SELL fill latches `position_left_without_exit:<slug>`.
4. **`PMUS_EDGE_TAKER_DEPTH_MATCH=1`.** Displayed depth from a different touch never sizes an entry. Such an entry is declined and logged once per mismatch as `TAKER_DEPTH_MISMATCH`.
5. **Durable stop.** `Book.save()` runs immediately after an exit fill is added to the cumulative taker net. A crash before the next periodic save can no longer lose it.
6. **`EDGE_TAKER_CONFIG` boot line.** It lists the switches that make the taker inert, with `inert` null when none do:
   - `PMUS_EDGE_TAKER_not_1`;
   - `PMUS_TWO_SIDED_ALLOW_TAKER_not_1`;
   - `PMUS_BEST_BID_MODE_not_1:taker_pass_never_runs`;
   - `PMUS_LIVE_FAIR_not_1:intl_fair_has_no_age`.

   It also prints `locked_now` (the submission-lock state at boot), the persisted `{trades, net, halt, halt_t}` and `open_worst_usd`. Preflight reads this line.

### Tests

- **New file.** `tests/test_pmus_edge_taker_rc.py` has 44 tests, all passing. The venue is mocked at the client boundary: `FakeVenue` for the engine, and the `_T` transport for `pmus_micro_executor.place_limit_buy`.
- **Existing edge-taker suites** (`test_pmus_edge_taker.py`, `test_pmus_edge_taker_ioc.py`, `test_pmus_sports_live_fair.py`, `test_pmus_fees.py`): 79 passed before and after the change.
- **Full suite** (`pytest tests/ -q -n 4`):
  - RC: **12 failed, 8636 passed**, 27 skipped, 1 xfailed.
  - Base `09425965d`: **12 failed, 8592 passed**.
  - The two failing sets are identical, so there are no new failures. They are all pre-existing and outside the taker: `test_deploy_fallthrough_guard` ×2, `test_pmus_spring_l5_deploy::test_watch_patterns_cover_every_file_the_image_copies`, `test_pmus_spring_probe_readiness` ×6, `test_probe_image_completeness` ×1, `test_shutdown_settlement_liveness` ×2.

### Issue #251 checklist → evidence

| Checklist item | Covered by |
|---|---|
| Causal receive timestamps | `test_intl_silence_ages_the_fair_until_the_taker_refuses_it`. Age is local receive time. Silence over 10 s is refused, and a heartbeat never refreshes the age. Also the existing `test_pmus_intl_snapshot_refresh.py::test_changed_snapshot_age_is_its_own_timestamp` and `test_heartbeat_or_cached_price_never_refreshes_age`. |
| Identical contract / settlement mapping | `test_reversed_outcome_order_is_refused` (reversed, label-only and closed markets are refused). Keyless text check of 10 live CBB markets is in §4. |
| Real fee per fill: fractional qty, rounding | `test_exact_decision_fee_*`, `test_default_rounded_fee_admits_a_minimum_size_trade` (documents the default hole), `test_fee_reserve_is_conservative_and_rounded_up` |
| IOC exit depth, partial, refused, suspended | `test_partial_ioc_entry_holds_only_the_fill_and_sells_only_that`, `test_partial_exit_resells_only_the_remainder`, `test_unfilled_ioc_exit_is_resent_not_latched`, `test_exit_preview_rejected_suspended_market_latches_entries`, `test_exit_refused_by_an_engine_gate_latches_entries`, `test_thin_displayed_touch_is_refused_by_the_depth_gate`, `test_depth_touch_mismatch_*` |
| Event correlation | One market at a time (`PMUS_TWO_SIDED_MAX_MARKETS=1`, `PMUS_RN1_PIN`). The strict open-position worst case counts held taker positions in any market: `test_strict_counts_held_taker_positions_elsewhere`. |
| Fresh prospective count | §5 |
| Frozen ENGINE defaults | `test_config_check_logged_at_boot_and_defaults_frozen` |
| `PMUS_LIVE_FAIR` fail-closed freshness | `test_intl_silence_*`, `test_intl_wide_or_unknown_age_is_refused_by_the_taker`, `test_config_check_names_every_inert_switch` (LIVE_FAIR off makes the taker inert) |
| Transport preview IOC | `test_venue_fractional_ioc_buy_and_held_sell_bodies`, `test_venue_stale_taker_prices_send_nothing`, and the existing `test_pmus_edge_taker_ioc.py` (a contradicting preview sends nothing) |
| Terminal partial fills | `test_venue_terminal_partial_ioc_status`: CANCELED/EXPIRED with cumQuantity 0.50 is booked closed at 0.50, and PARTIALLY/PENDING stays open. Plus the engine partial tests above. |
| Held-quantity SELL | `test_partial_ioc_entry_holds_only_the_fill_and_sells_only_that`, plus the existing `test_sell_bounded_to_held_and_pair_cap_guard_unchanged` and `test_grace_sell_cannot_exceed_held` |
| Entry reserved loss incl. fees and exit failures | `test_strict_reserve_counts_the_entry_fee`, `test_strict_counts_held_taker_positions_elsewhere`, `test_open_worst_ignores_closed_states_and_default_is_unchanged` |
| Durable stop across restart | `test_exit_net_is_durable_before_anything_else_runs` (the process is killed after the fill is read and the net is reloaded from disk), `test_halt_latch_is_on_disk_and_blocks_after_restart`, existing `test_latch_and_counters_survive_a_new_window_and_restart` |
| Stale / disconnected fair | `test_intl_silence_*` |
| Contract-rules mapping | `test_reversed_outcome_order_is_refused`, existing `test_pmus_sports_xv.py::test_token_resolution_*`, `test_pmus_sports_intl_names.py` |
| Hard expiry | Existing `test_exit_allowed_in_grace_after_window_end_entries_not`, `test_grace_permits_only_a_position_reducing_sell`, `test_after_grace_position_stays_tracked_and_unlatched` |
| Watchdog / shared halt | Existing `test_emergency_halt_and_latch_prevent_entries`, `test_grace_does_not_override_emergency_halt_or_latch`. The loop-stall watchdog (`PMUS_TWO_SIDED_LOOP_STALL_S`, 120 s) is unchanged. |
| Feasible venue minimum within the risk budget, else BLOCK | §6 |

## 4. Keyless venue verification (public endpoints only)

| Item | Result | Source |
|---|---|---|
| PMUS book latency | p50 0.068–0.071 s, p90 ≤ 0.233 s (12 segments) | Prospective sampler, `gateway.polymarket.us/v1/markets/{slug}/book` |
| Intl CLOB book latency | p50 0.163–0.166 s, p90 ≤ 0.329 s | `clob.polymarket.com/book` |
| Intl changed-book exchange age | p50 0.081–0.127 s, p90 ≤ 0.758 s | Sampler; the engine's age is local receive time, which is causal |
| Minimum size / tick | `minimumTradeQty` 0.01, `orderPriceMinTickSize` 0.01, prices 0.01–0.99 | `/v1/market/slug/{slug}` |
| Fractional orders accepted on this account | Yes. Taker fills of 0.02–0.05 contracts occurred on 4 Dec (BTC5m lane, same account), with venue fee $0.00 on each. | `reports/l5_btc5m_1510z_and_taker_audit_20261204.md` §B |
| Fee schedule actually applied | API taker θ 0.0695 per fill, banker's-rounded to the cent (`src/pmus_fees`), so small fills are charged $0.00 (matches the 4 Dec rows). The market metadata `feeCoefficient` is 0.11 (app tier 1). Account evidence from 14–15 Nov implies 0.085–0.095. The probe reserves fees at **0.11**, the highest of these, and the 70% API rebate is never counted. | Market metadata, `src/pmus_fees.py`, venue rows |
| Executable depth | The engine requires at least 10 displayed contracts on the side's own (exit) touch (`PMUS_TWO_SIDED_MIN_TOUCH_QTY`) and sizes at most min(displayed entry, displayed exit). In the full forward sample at N = $0.09, 35 rule-passing samples had fewer than 10 contracts on the exit touch and were refused by that gate. No trip was limited by displayed size. | Sampler `bid_qty` / `ask_qty` |
| Held-quantity SELL support | **Not keyless-verifiable.** The body (`ORDER_ACTION_SELL`, venue SELL_LONG/SELL_SHORT) has been seen on this account's manual orders, but the bot has **never** sent one. A rejected preview raises `Halt` → `exit_refused` latch, and the position is held to settlement, which is the worst case already reserved. The first live SELL is a probe success criterion. | `src/l5_order_body.py` |
| Settlement mapping | 10 of 10 live CBB markets: PMUS YES = intl first outcome (same team), winner including overtime on both. Edge-case difference: PMUS settles a game postponed beyond 48 h at the last fair price, while intl resolves 50-50 if the game is cancelled or abandoned. A ≤300 s taker hold is exposed to this only if a game is abandoned while held, and the loss is still bounded by the reserved entry cost. | `reports/evidence/edge_taker_rc_20261205/settlement_text_compare.json` |

### Verification for the N = $0.09 probe (6 Dec, RC `d40c7ebc1`)

| Item | Evidence | Status |
|---|---|---|
| Venue minimum order quantity | Market metadata gives `minimumTradeQty` 0.01 and `orderPriceMinTickSize` 0.01. The engine refuses q < max(0.01, `spec.min_qty`), and `Venue.spec` reads `minimumTradeQty` (`_spec_fetch`). | Verified (keyless) |
| Minimum notional | The public market metadata has **no** notional field; the only size fields are `minimumTradeQty`, the tick and `feeCoefficient`. This account's BTC5m lane got a taker fill of **0.02 contracts at an own price of 0.03, $0.0006 notional** (order E48W007G15P7, 1405z on 4 Dec), plus 0.03–0.05-contract taker fills at $0.009–$0.014 (`reports/l5_btc5m_1510z_and_taker_audit_20261204.md` §B). | No minimum notional at or above $0.0006 (account evidence) |
| Fee rounding at q ≈ 0.10–0.18 | θ·p(1−p)·q ≤ 0.0695 × 0.25 × 0.18 = $0.0031, which banker's-rounds to **$0.00** at every price. In the forward walk at N = $0.09, 38 of 159 of the fills are charged a nonzero fee (q > 0.29 at low prices). Venue evidence: the 4 Dec taker fills of 0.02–0.05 contracts were each charged fee 0 (fills in whole cents). The decision uses the unrounded fee (`test_exact_decision_fee_refuses_what_rounding_would_admit`), and the reserve uses θ 0.11 rounded up. | Verified (code + venue rows). Exact venue rounding at exactly half a cent cannot be verified without live; immaterial. |
| Executable entry and exit depth at q | The engine requires at least 10 contracts on the exit touch (`depth_block`, `test_thin_displayed_touch_is_refused_by_the_depth_gate`). Size is capped at min(displayed entry, displayed exit), and depth from another touch is refused (`test_depth_touch_mismatch_*`). Forward sample: 35 rule-passing samples were gated by the 10-contract touch; no trip was size-limited (mean q 0.32 against touches of at least 10). | Verified (displayed book, paper); queue position and latency cannot be verified without live |
| Fair-value freshness | Age is the local receive time; silence over 10 s is refused (`test_intl_silence_ages_the_fair_until_the_taker_refuses_it`, `test_pmus_intl_snapshot_refresh.py`). Forward: intl changed-book exchange age p90 ≤ 0.76 s. | Verified (tests + keyless) |
| Market mapping | `resolve_token` refuses reversed, label-only and closed markets (`test_reversed_outcome_order_is_refused`). 10 of 10 CBB settlement texts agree on winner and overtime. | Verified (tests + keyless); the pin is re-checked at preflight |
| Partial-fill reconciliation | A terminal CANCELED or EXPIRED order with a partial `cumQuantity` is booked at that partial (`test_venue_terminal_partial_ioc_status`). A partial IOC entry sells only the held quantity, and a partial exit re-sells the remainder (`test_partial_*`). | Verified (tests); a live partial cannot be verified without live |
| Position-reducing SELL | Body: `ORDER_ACTION_SELL`, IOC, not post-only (`test_sell_body_and_default_buy_body_unchanged`, `test_venue_fractional_ioc_buy_and_held_sell_bodies`). Bound to the held quantity (`test_sell_bounded_to_held_and_pair_cap_guard_unchanged`, `test_grace_sell_cannot_exceed_held`). A rejected preview raises Halt, which gives `exit_refused`, latches and holds the position inside the reserve (`test_exit_preview_rejected_suspended_market_latches_entries`, `test_venue_stale_taker_prices_send_nothing`). | Verified (tests). Venue acceptance of the bot's first SELL **cannot be verified without live**. |
| No leakage into maker execution | With `PMUS_EDGE_TAKER_ONLY=1`, every non-`edge_taker_*` stage is refused at `Engine.place`, whether the taker is on or off. That covers `rn1_open`/extend/complete, trading-led, two-sided open and complete, recovery, crypto and reward stages, with BUY and SELL, post-only or not (`test_taker_only_refuses_every_other_stage_even_with_taker_off`). AST check: the venue order call is reached only from `Engine.place` after the gate, batched intents are queued only there, and the micro executor is called only from `Venue` (`test_every_order_leaves_through_engine_place_only`). The L5 spring rungs cannot run, because two_sided mode execs the engine alone (`test_only_the_two_sided_engine_runs_in_this_service`). | Verified (tests + code) |
| Persistent risk stops across restart | The cumulative net is saved at the exit fill, before anything else (`test_exit_net_is_durable_before_anything_else_runs`). The halt latch is on disk and blocks after a restart (`test_halt_latch_is_on_disk_and_blocks_after_restart`, `test_latch_and_counters_survive_a_new_window_and_restart`). The position-left latch is persisted. | Verified (tests) |
| Independent watchdog | `l5-halt-watchdog` (fb038b8c, deployment c3720459, `release/l5-halt-watchdog-0ffb75bac`) logged `L5_WATCHDOG_SWEEP` every ~20 s, 23:58–00:12Z, with:<br>• `cancel_enabled: true`;<br>• `managed_lanes: ["http://pmus-spring-l5-probe.railway.internal:8090:OK:0"]`;<br>• registries `pmus-spring-l5-probe:8090:OK`, `l5-btc5m-live:8090:OK`, `l5-pmus-live:8081:OK`;<br>• `max_order_age_s: 300`, `open_orders: 0`.<br>Code at 0ffb75bac (`src/l5_watchdog.py` `Watchdog.sweep`): it reads every open order on the account. Orders attested by a fresh managed lane are exempt only from the age rule. A latched HALT cancels all targets (`emergency_cancel`), and an unattested order older than 300 s is cancelled. | Verified (logs + code); an actual cancel of this lane's order cannot be verified without live |

## 5. Prospective (forward) sample, PAPER: CBB in-play, 5 Dec 23:00Z to 6 Dec 02:00Z

**Sample.** This is a keyless forward sample from 12 segments of 15 min:
- 20,583 samples over 25.17 market-hours, on 33 live mapped CBB moneylines;
- each market polled about every 4 s;
- 0 request errors;
- latency p50 0.07 s for PMUS and 0.16 s for intl; intl changed-book exchange age p50 0.08–0.13 s, p90 ≤ 0.76 s.

No other league had a live mapped moneyline in that window.

**Method.** `scripts/intl_lead/et_prospective_live_size.py` re-decides every sample with the frozen rule at the **exact live size**:
- the decision uses the **unrounded** fee (`EXACT_DECISION_FEE`);
- the engine's 10-contract exit-touch gate applies;
- q = floor_0.01(min(N / ask, displayed entry, displayed exit));
- one position per market;
- the exit rule is walked on later samples of the same market.

Each fill's fee is banker's-rounded to the cent, as the venue does, at θ 0.0695 (API schedule) and at θ 0.11 (conservative). The unrounded θ 0.0695 fee is shown as well.

**Status: PAPER** on displayed public books. These are not fills and not realized.

**Statistics.**
- They use closed trips. Trips still open when the sample ended are censored and reported apart.
- CIs are 95% market-clustered bootstrap intervals of net per trip.
- "Per market-hour" is per pinned market, which is what a one-market probe runs.

Because the decision uses the exact fee, the **same 82 trips** (77 closed) are taken at every size. The rows differ only in quantity and fee rounding.

| Size | Mean q | Closed trips (win share, API / θ 0.11) | Gross ¢/contract | Net ¢/contract: API rounded / θ 0.11 rounded / unrounded θ 0.0695 | Net $/trip, API (CI) | Net $/trip, θ 0.11 (CI) | $/market-hour, API / θ 0.11 | Fills charged > $0 (API) |
|---|---|---|---|---|---|---|---|---|
| **Venue minimum, q = 0.01** | 0.010 | 77 (96.1% / 96.1%) | 11.52 | **11.52 / 11.52 / 9.02** | 0.00115 (0.00094–0.00132) | 0.00115 (0.00094–0.00132) | 0.0035 / 0.0035 | **0 of 159** |
| **Live N = $0.09** | 0.321 | 77 (96.1% / 90.9%) | 10.11 | **8.62 / 7.13 / 7.97** | **0.0278 (0.0208–0.0342)** | **0.0230 (0.0161–0.0292)** | **0.085 / 0.070** | 38 of 159 |
| Frozen default N = $1 (reference) | 1.706 | 77 (96.1% / 92.2%) | 11.66 | 9.21 / 7.65 / 9.11 | 0.159 (0.121–0.191) | 0.132 (0.095–0.164) | 0.485 / 0.403 | 154 of 164 |
| N = $0.09, next-sample latency stress | 0.323 | 54 (94.4% / 90.7%); 23 IOC entries missed | 10.35 | 8.85 / 7.36 / 8.19 | 0.0285 (0.0196–0.0364) | 0.0237 (0.0154–0.0313) | 0.061 / 0.051 | 27 of 112 |

In the latency-stress row, an IOC fills only if the next sample, about 4 s later, still shows the price.

**Entries.**
- Entry rate is 3.26 per market-hour (2.30 under the latency stress).
- 35 rule-passing samples were refused by the 10-contract touch gate.
- Exits: 51 `edge_gone`, 26 `exit_timer`, 5 open at the end.
- At N = $0.09 the worst closed trip was −$0.021, with 3 losers out of 77. The 5 censored trips have a worst case of −$0.44 if marked at $0.
- Trips came from 19 markets. Two markets (SAMF-TENTCH 14, TEMPL-PENN 11) supplied about a third of them.

**Verdict at N = $0.09.** On PAPER, the rule is **net-profitable after per-fill rounding under both fee views**:
- **API:** +$0.0278 per trip (CI +$0.021 to +$0.034);
- **θ 0.11:** +$0.0230 per trip (CI +$0.016 to +$0.029);
- about $0.085 / $0.070 per pinned market-hour.
- The latency stress keeps it positive: +$0.0285 / +$0.0237 per trip, with fewer trips.

**Fee rounding versus price convergence.**
- **Convergence is most of the gross.** It is 10–11.7¢ per contract at every size, and the unrounded-fee net is 8.0–9.1¢ per contract at every size.
- **At the venue minimum (q = 0.01), every fee rounds to $0.00 under both θ values.** That adds **2.5¢ per contract** at θ 0.0695 (11.52 against 9.02), about 22% of the net. At θ 0.11 it adds about **4.0¢**, since the unrounded θ 0.11 net would be about 7.6¢. This is the paper edge that **would not survive at a larger size**.
- **At N = $0.09,** rounding adds 0.65¢ per contract at θ 0.0695 (8.62 against 7.97, about 7.5% of the net). At θ 0.11 the rounded net (7.13¢) is already below the unrounded θ 0.0695 net. At N = $1 rounding is negligible (0.1¢).
- **The decision never relies on rounding.** `EXACT_DECISION_FEE` uses the unrounded fee, so no trip is admitted because a fee rounds to $0.

**Probe expectation.** A 2-hour single-market window is about 6.5 PAPER trips, roughly +$0.18 (API) or +$0.15 (θ 0.11). That is far below the noise floor for judging profitability. The probe measures fills, latency, the SELL path and action-by-action agreement; it does not measure profit.

**Caveats.**
- One Saturday evening of CBB only.
- Displayed-book paper fills, with no queue or adverse-selection modelling.
- Very large edges (up to 41¢ in seg12) may be books that were not actually executable.
- The live comparison is the test.

**Files** in `reports/evidence/edge_taker_rc_20261205/`:
- `prospective_live_size_q0.01.json`, `prospective_live_size_N0.09.json` and `prospective_live_size_N1.json` (per-trip detail);
- `prospective_paper.json` (earlier coarse walk at the paper size: 84 entries in 23.55 market-hours).

## 6. Risk fit

**Room.** The binding gate is the account's equity-baseline room on the shared account: max drawdown $0.60 from baseline $293.675, and $0.4571 room at 20:59Z on 5 Dec. The BTC5m campaign (`l5-btc5m-live`, loss ceiling $0.40) runs on the same account until 00:00Z.

```
R      = equity-baseline room read from a FRESH account heartbeat after the BTC5m campaign
         has closed, settled and reconciled (no open BTC5m exposure)
       = 0.60 - (293.675 - equity_after_BTC5m)          [no baseline reset]
CUM    = PMUS_EDGE_TAKER_CUM_LOSS_STOP = floor_cent(R - 0.02)      (0.02 margin, as in BTC5m)
N      = PMUS_EDGE_TAKER_MAX_USD   (entry notional per trip)
W(N)   = worst case of one trip = N + ceil_cent(0.11 * N + 0.005)
         (exit never fills, position settles at $0, entry fee at theta 0.11)
entry k+1 is allowed only while  net_realized - open_worst - W(N) > -CUM   (STRICT_RISK)
=> worst-case trips before the latch: k_max = ceil(CUM / W) - 1
Choose the largest N with 3 * W(N) < CUM (three worst-case trips); else N = 0.01 if W(0.01) < CUM; else BLOCKED.
```

The minimum feasible trip is N = $0.01. That is at least 0.01 contracts at any price ≤ 0.99, and the venue minimum is 0.01. Its worst case is W(0.01) = 0.01 + 0.01 = **$0.02**.

| R (post-BTC5m room) | CUM_LOSS_STOP | MAX_USD N | W(N) | worst-case trips k_max | q at 0.50 / 0.90 | Verdict |
|---|---|---|---|---|---|---|
| 0.05 | 0.03 | 0.01 | 0.02 | 1 | 0.02 / 0.01 | Feasible but minimal: one worst-case trip. Recommend **do not run**, because one trip validates almost nothing. |
| 0.15 | 0.13 | 0.03 | 0.04 | 3 | 0.06 / 0.03 | Feasible (mechanics probe) |
| 0.30 | 0.28 | 0.07 | 0.09 | 3 | 0.14 / 0.07 | Feasible |
| 0.457 | 0.43 | 0.12 | 0.14 | 3 | 0.24 / 0.13 | Feasible, but only if BTC5m closes flat. The account room is otherwise smaller. |

**Fitted at the BTC5m close (fresh account heartbeat, 2026-12-06 00:01:58Z).**

The BTC5m guard A/B closed: 24/24 windows settled, realized −$0.0681, lane disarmed. The heartbeat shows:
- `live_orders` 0, account exposure 0 (`markets_counted` [] account-wide, manual and L5 alike), unresolved 0/0;
- equity $293.4641 against baseline $293.675, giving **R = $0.3891**. There was no baseline reset.

| R | CUM_LOSS_STOP | **MAX_USD N** | W(N) | worst-case trips k_max | RT_LOSS_STOP | q at 0.50 / 0.90 | Verdict |
|---|---|---|---|---|---|---|---|
| **0.3891** | **0.36** | **0.09** | **0.11** | **3** | **0.05** | 0.18 / 0.10 | **Feasible (mechanics probe)** |

- N = 0.10 fails the rule: W = 0.12, and 3 × 0.12 is not < 0.36.
- **R must be re-read at preflight.** If it is lower, recompute with the formula above; never higher than this row without a fresh read.
- The 3 Dec MIN-LAC 0.4 YES residual no longer appears in account exposure (0 markets counted account-wide at 00:01:58Z). Preflight still re-checks venue positions.

If the fresh R at preflight is below **$0.05**, CUM is ≤ $0.02 = W(0.01) and the probe is **BLOCKED**.

**Other settings at each R:**
- `PMUS_EDGE_TAKER_RT_LOSS_STOP = max(0.01, ceil_cent(N/2))`. Any single round trip losing half its notional latches.
- `PMUS_EDGE_TAKER_MAX_TRADES = persisted_trades + 10`. The counter is persisted and never reset, so read it from `EDGE_TAKER_CONFIG`.

**Limits that stay unchanged:**
- The account's own equity-baseline gate still refuses independently.
- The account exposure cap ($3.00) is unchanged.
- There is no baseline reset and no capital increase.

## 7. Exact configuration (pmus-spring-l5-probe, on top of what is set now)

| Variable | Value |
|---|---|
| `PMUS_SPORTS_MODE` | `two_sided` (the engine runs alone; check that it is already set) |
| `PMUS_EDGE_TAKER` | `1` |
| `PMUS_TWO_SIDED_ALLOW_TAKER` | `1` |
| `PMUS_EDGE_TAKER_ONLY` | `1` |
| `PMUS_BEST_BID_MODE` | `1` (the taker pass runs inside the best-bid pass) |
| `PMUS_LIVE_FAIR` | `1` |
| `PMUS_LIVE_FAIR_SOURCES` | `intl` |
| `PMUS_TWO_SIDED_INTL_GUARD` | `1` |
| `PMUS_INTL_SNAPSHOT_REFRESH` | `1` |
| `PMUS_EDGE_TAKER_EXACT_DECISION_FEE` | `1` |
| `PMUS_EDGE_TAKER_STRICT_RISK` | `1` |
| `PMUS_EDGE_TAKER_FEE_THETA_CONS` | `0.11` |
| `PMUS_EDGE_TAKER_DEPTH_MATCH` | `1` |
| `PMUS_EDGE_TAKER_MAX_USD` | N from §6: **`0.09`** at R = 0.3891 |
| `PMUS_EDGE_TAKER_CUM_LOSS_STOP` | CUM from §6: **`0.36`** at R = 0.3891 |
| `PMUS_EDGE_TAKER_RT_LOSS_STOP` | `max(0.01, ceil_cent(N/2))`: **`0.05`** |
| `PMUS_EDGE_TAKER_MAX_TRADES` | persisted trades + 10 |
| `PMUS_EDGE_TAKER_EXIT_GRACE_S` | `600` (default) |
| `PMUS_TWO_SIDED_MAX_MARKETS` | `1` |
| `PMUS_RN1_PIN` | exactly one slug, chosen by the slug rule below |
| `PMUS_TWO_SIDED_SUBMISSION_LOCK` | `window:<start>/<end>`, at most 2 h, starting at least 10 min after the deploy is SUCCESS |

`PMUS_EDGE_TAKER_THR_US` and `THR_TENNIS`, `MIN_RT`, `CATCHUP`, `SLIP`, `EXIT_S`, `MAX_HOLD_S`, `HOLD_EDGE`, `MAX_AGE_S` and `MAX_SPREAD` are **not set**. The frozen defaults apply (3c / 2c / 0.5c / 0.6 / 0.5c / 30 s / 300 s / 1c / 10 s / 5c), and nothing is relaxed.

**Slug rule.** Pin exactly one in-play PMUS moneyline that meets all of the following:
- League is CBB, CFB, ATP or WTA singles. These are the only families with replay or prospective support. Never NBA, NFL or NHL, which had 0 replay trades or no tape. Never esports or doubles.
- It resolves through `resolve_token` to an intl token with the same YES team, and the settlement text agrees on winner and overtime.
- At pin time: intl spread ≤ 2c, PMUS spread ≤ 2c, and at least 10 contracts displayed on both PMUS touches.
- At least 60 min of game time remains. For CBB that means first half or early second half; `late:*` blocks entries.

The pin is one slug for the whole window. Re-pinning is a new owner decision.

**One market at a time.** `PMUS_TWO_SIDED_MAX_MARKETS=1`, the pin, and one taker position per market (state machine). `STRICT_RISK` also counts any held taker position anywhere.

**Hard expiry.** The lock window end. From the end, entries are refused. An exit SELL may still be sent for 600 s. After that the lock refuses everything, and a still-held position is kept to settlement. That case is already inside W(N).

**Watchdog.** The loop-stall watchdog latches the halt after 120 s without loop progress. The shared halt (`L5_HALT_URL`) and the safety latch refuse every placement, including a grace SELL.

**No rearm.**
- The taker latch (`edge_taker.halt`) is persisted and cleared only by the owner.
- The service restart policy is NEVER.
- The window is a single fixed interval. A new window needs a new owner approval and a new variable set.
- With `PMUS_SPORTS_MODE=two_sided`, the entrypoint (`src.pmus_l5_continuous_session`) execs only `pmus_sports_two_sided.main()`, so the L5 spring-session rungs never run. Inside the engine, `EDGE_TAKER_ONLY=1` together with the new place gate refuses every maker, completion and recovery stage.

## 8. Preflight (all must pass before setting the window)

1. **BTC5m closed.** The campaign on `l5-btc5m-live` ended at 00:00Z, its positions settled and its report reconciled. Read logs only; do not touch the service.
2. **Fresh account heartbeat.** It must show all of:
   - `live_orders` 0, unresolved 0, latch CLEAR, `operator_halt` false, exposure $0;
   - the equity-baseline room = **R**. Compute CUM, N, RT stop and MAX_TRADES from §6. If R < $0.05, stop: **BLOCKED**.
3. **Account flat** in PMUS sports, with no residual from the 3 Dec MIN-LAC 0.4 YES fill. That position must be settled and reconciled first.
4. **Account-risk reader readable** from `pmus-spring-l5-probe`: no `ACCOUNT_RISK_SAYS_UNREADABLE` or `ACCOUNT_DRAWDOWN_UNREADABLE` in the last 30 min of its logs.
5. **After the deploy (lock still `1`):**
   - `EDGE_TAKER_CONFIG` shows `inert: null`;
   - `taker`, `allow_taker`, `taker_only`, `best_bid_mode`, `live_fair`, `exact_decision_fee`, `strict_risk` and `depth_match` are all true;
   - the persisted `halt` is null and `open_worst_usd` is "0";
   - `cum_loss_stop` and `cfg.max_usd` equal the computed values.
6. **Intl WS connected.** `CANDIDATE_EVAL` for the pinned slug shows a fair `age_s` p90 under 2 s and no `no_fresh_intl_fair` for 5 min.
7. **Pinned slug meets the slug rule** at pin time. Record its book snapshot.

**Advance status (read-only, 2026-12-06 00:10Z).** Items 5–7 still need the deploy and a fresh pre-window re-read.

| Item | Status |
|---|---|
| 1. BTC5m closed | ✅ Disarmed, 24/24 settled, reconciled. See `reports/l5_btc5m_navd_ab_campaign_close_20261206.md`. |
| 2. Heartbeat | ✅ At 00:01:58Z: live orders 0, unresolved 0/0, latch CLEAR, operator halt false, exposure 0, R = 0.3891. |
| 3. Account flat | ✅ Account exposure counts 0 markets. Re-confirm venue positions at preflight. |
| 4. Risk reader | ✅ `pmus-spring-l5-probe` (still `4ea51db3`, `09425965d`) shows no `ACCOUNT_RISK_SAYS_UNREADABLE`, `ACCOUNT_DRAWDOWN_UNREADABLE` or Traceback from 23:40Z to 00:10Z. Re-check within 30 min of the window. |

## 9. Deploy steps (WRITTEN ONLY, NOT RUN): two separate approvals

**Sequencing (owner, issue #251, 2026-12-06T01:04:59Z).** Live tests are **sequential only**:
- The edge-taker probe goes first, as the highest-priority live validation, **alone on the account**.
- No other lane may be armed during it, BTC5m included.
- It needs a fresh account-room read and a separately approved exact SHA and window.
- There is **no concurrent sizing variant**. A "concurrent CUM 0.21 / N 0.04" option was proposed and is **not part of this package**.
- Limits stay N 0.09 / CUM 0.36 / RT 0.05, re-derived from R at preflight and never higher.
- There is no live permission and no baseline reset.

**Step A: disarmed deployment.** This is a separate document and approval: `reports/l5_edge_taker_disarmed_deployment_authorization_20261206.md`.
- Push `release/pmus-edge-taker-rc-d40c7ebc1` from the bundle (HEAD `d40c7ebc1b28720445fb4ae139d2ad93843f49f7`).
- Deploy it on `pmus-spring-l5-probe` with `PMUS_TWO_SIDED_SUBMISSION_LOCK=1`, `PMUS_EDGE_TAKER=0`, `PMUS_TWO_SIDED_ALLOW_TAKER=0` and `PMUS_EDGE_TAKER_ONLY=1`, plus every other §7 value staged.
- Run its §5 checklist over at least 30 min.

Step A authorizes no trading.

**Step B: live window.** This needs Step A verified **and** a separate owner approval of this package.
1. **Re-read R** from a fresh account heartbeat. Recompute with §6 (CUM = floor_cent(R − 0.02); N = largest value with 3·W(N) < CUM).
   - If the result is lower than N = 0.09 / CUM 0.36 / RT 0.05, use the lower values.
   - **Never use higher values** without a new approval.
   - If R < $0.05, stop: BLOCKED.
2. **Preflight 1–4 again,** within 30 min of the window. Check for a flat account, a readable risk reader and the watchdog lane `:OK`. Also check that **no other lane is armed or has open orders** (BTC5m disarmed, `l5-pmus-live` not trading); the probe runs alone on the account.
3. **Choose the pin** under the slug rule. Record the PMUS and intl books and the settlement texts.
4. **Set, in one change** (this redeploys):
   - `PMUS_EDGE_TAKER=1`, `PMUS_TWO_SIDED_ALLOW_TAKER=1`;
   - `PMUS_RN1_PIN=<slug>`;
   - `PMUS_EDGE_TAKER_MAX_TRADES=<persisted trades + 10>`;
   - `PMUS_TWO_SIDED_SUBMISSION_LOCK=window:<start>/<end>`, with start ≥ now + 10 min and end − start ≤ 2 h.

   `PMUS_EDGE_TAKER_ONLY=1` and all other §7 values stay as staged in Step A.
5. **Before the window starts** (the lock still refuses everything):
   - preflight 5 on the new `EDGE_TAKER_CONFIG`: `inert` null, `locked_now.new` true, values as computed;
   - preflight 6 on the pinned slug's `CANDIDATE_EVAL` (`new_block`, fair age p90 under 2 s);
   - zero `ORDER` lines.
6. **During the window,** monitor `TAKER_TRADE`, `TAKER_HALT`, `TAKER_DEPTH_MISMATCH`, `place_refused_*`, `ORDER`, `FILL` and the watchdog sweep. Stop on any §10 stop criterion.
7. **At end + 600 s,** return to the Step A state: `PMUS_TWO_SIDED_SUBMISSION_LOCK=1`, `PMUS_EDGE_TAKER=0`, `PMUS_TWO_SIDED_ALLOW_TAKER=0`, `PMUS_RN1_PIN` removed. Do **not** re-open; a new window needs a new approval. Reconcile with §11.

**Rollback at any point:**
1. Set `PMUS_TWO_SIDED_SUBMISSION_LOCK=1`, `PMUS_EDGE_TAKER=0` and `PMUS_TWO_SIDED_ALLOW_TAKER=0`. On the resulting redeploy the engine refuses every placement and, with `PMUS_EDGE_TAKER_ONLY=1`, has no order path.
2. If the RC itself is suspect, roll back to deployment `4ea51db3` (`09425965d`) and confirm that the lock is `1` afterwards.

## 10. Success and stop criteria

**Success** (probe passes):
- At least one complete round trip: an `edge_taker_open` IOC fill, then an `edge_taker_exit` IOC SELL fill. Both are matched to venue order ids, with `cumQuantity` and `avgPx` equal to the engine's FILL lines.
- The venue fee per fill equals the `pmus_fees` per-fill charge (expected $0.00 at these sizes), and is never above the reserve.
- Zero non-`edge_taker_*` `ORDER` lines in the window.
- Each entry's logged edge, rt, fair age and depth satisfy the frozen rule. Action-by-action, each entry is compared to what the prospective sampler would have done at the same timestamp.
- No `exit_refused` and no `position_left_without_exit`.
- Realized P&L comes from venue cash rows only.

**Stop immediately** (lock `1`, then reconcile). Most of these already latch in code:
- any `TAKER_HALT`;
- `exit_refused` or `position_left_without_exit`;
- any non-taker `ORDER`;
- a fill price worse than the limit;
- a venue fee per fill above the reserve;
- account-risk unreadable for more than 5 min while a position is held;
- realized net ≤ −CUM;
- the hard expiry.

## 11. Reconciliation procedure

1. For each `TAKER_TRADE` `submitted`, `filled` or `exit_filled` line, fetch the venue order by id (authenticated, owner side) and record `state`, `cumQuantity`, `avgPx`, fee and commission.
2. Check the engine `pos`/`cost` against the venue position for the pinned slug.
3. Per round trip: realized = Σ SELL cash − Σ BUY cash − Σ venue fees, from the venue cash/activity rows. Label it realized only once the rows are confirmed. The engine's `net_usd` uses limit prices and is a conservative bound, not realized.
4. A position held past the grace is labelled **held → settled** and is realized only at settlement or redemption.
5. Record maker rebates, liquidity rewards and the 70% API rebate separately and only when credited. They are never netted into trading P&L.
6. Write a per-trip table (side, timing, size, price, fair age, edge, rt, outcome) against the sampler's decision at the same time. That is the action-by-action comparison.

## 12. Open blockers

- **Owner approval.** This package is NOT AUTHORIZED.
- **R is resolved:** $0.3891 at 00:01:58Z after the BTC5m close, giving N = 0.09, CUM 0.36, RT stop 0.05 (§6). Re-read at preflight.
- **The first bot SELL is unproven live** (§4). It fails closed to a held position that is already reserved.
- **Account-risk reader reliability.** It blocked window 2 for about an hour on 3 Dec; preflight 4 checks it.
- **Residual from 3 Dec.** The MIN-LAC 0.4 YES maker fill is not in account exposure at 00:01:58Z (0 markets counted). Preflight re-confirms with venue positions.
- **Forward sample is short.** It covers one evening of CBB (25.2 market-hours, 33 markets). The paper fills are at the displayed book, with one next-sample latency stress and no queue or rejection modelling. At N = $0.09 it is paper-positive under both fee views (§5); realized expectancy is unproven.
- **PMUS WS fallback.** The PMUS WS fell back to gateway polling (196 `ws_stale` lines in window 4). This affects decision freshness only: the client re-reads the live BBO before every taker send, and refuses a BUY below the ask or a SELL above the bid.
