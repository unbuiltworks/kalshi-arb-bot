# Release review: candidate 8ee7023d9 (runtime arm + controlled asymmetric accumulation)

- Branch: `dev/l5-btc5m-cand-rtarm-asym`.
- Base release: `2e76f9333`. Reviewed input: `8d7bdb983`.
- Tested SHA: `8ee7023d9dbd2b517f385f9597f5e1ee9294be1f`. This is the code plus tests. The commit that adds this file changes only this document.
- Date: 2026-12-20. **Offline review only.** Nothing was deployed, armed or sent to a venue.

This review does not approve anything. Live arming, a money-capable deployment and any limit change each still need the owner's explicit approval, given for an exact SHA (see CLAUDE.md, "Authority").

## Fixes made in this review (8d7bdb983 -> 8ee7023d9)

1. **Durable asymmetric floor budget** (`src/l5_btc5m_asym_accum.py`).
   - `floor_spent` per market slug is now stored in `btc5m_asym_floor_spent.json`. By default it sits next to `L5_LIVE_AUTH_LEDGER`; `L5_BTC5M_ASYM_ACCUM_BUDGET_PATH` overrides the location.
   - Writes are read-modify-write under an exclusive flock, then an atomic replace and fsync, then a read-back check.
   - A market is charged when its growth is admitted, before the order exists. The module has no refund path at all, which is stricter than "refund only on a confirmed cancel".
   - Every evaluation reads the ledger and uses max(memory, disk).
   - These cases fail closed with `ERROR_NO_GROWTH`: an unreadable ledger, a corrupt ledger, a ledger that cannot be written, or a missing market slug.
   - Only a slug never seen before starts at 0. The ledger keeps the most recent 256 markets.
2. **Single-process ownership for runtime arm** (`src/l5_btc5m_runtime_arm.py`).
   - `Broker` takes a non-blocking exclusive `fcntl.flock` on `btc5m_runtime_arm.lock` in the ledger's directory. It keeps that fd open for the life of the process, so the kernel releases the lock only when the process exits, crashes included.
   - A process that does not hold the lock refuses every arm with `SINGLE_PROCESS_LOCK_NOT_HELD`. The refusal happens before verification, so the token is not burned. The process also emits `L5_BTC5M_RUNTIME_ARM_LOCK_REFUSED`.
3. **Tests**: added to `tests/test_l5_btc5m_dynsize_asym.py` and `tests/test_l5_btc5m_runtime_arm.py`. One existing asym test was adjusted to name its market, because reversals are tracked per market.

Both flags remain default OFF. Neither fix is reachable with the flags unset: the asym code runs only when `asym_ctx` is passed, and the lock is taken only when a Broker is built, which needs `L5_BTC5M_RUNTIME_ARM=ON`. No limit was changed.

## Verification matrix

| # | Item | Evidence | Verdict |
|---|------|----------|---------|
| 1 | Baseline parity with both flags unset | **Diff 2e76f9333..8ee7023d9 in `src/`.** <br>`l5_btc5m_execution.py`: `asym_ctx` is added only under `if _AA.mode() != "OFF"`. The cost with the flag off is one env read. <br>`l5_btc5m_winwin_seed.cheap_ladder`: without `asym_ctx` it returns exactly `_cheap_ladder_base(...)`. <br>`l5_btc5m_runner.py`: `_rt` is None unless `RTARM.enabled()`. `serve_fills(ex, port)` is unchanged, so there is no POST handler. `runtime_arm_tick` and `runtime_arm_service` sit behind `_rt is not None`, and `time.sleep(15.0)` is kept. The STEP field `asym_accum_step_fields` returns `{}` without the trace, and the standby block needs `_rt`. <br>`Dockerfile` only adds two COPY lines. <br>**Tests**: `test_off_is_byte_identical_to_the_base_ladder`, `test_flags_off_never_touch_the_budget_ledger` (new: extend/charge are never reached and no file is created), `test_off_and_on_runner_step_field`, `test_flag_off_no_broker_and_env_untouched`, `test_main_wiring_is_flag_gated`, `test_registry_without_broker_has_no_post`. <br>The full regression's failure set is identical to the base. | PASS. The parity proof is at the wrapper and executor gate plus the full suite. There is no end-to-end executor A/B harness against the 2e76f9333 binary. |
| 2 | Runtime arm cannot bypass watchdog authority | `src/l5_watchdog.py`, `src/l5_btc5m_hard_expiry.py` and `src/l5_persistent_mode.py` are **unchanged** against 2e76f9333. Emergency cancel and order-age cancel run in the separate watchdog service. <br>The ceremony re-reads the shared halt before the overlay and again at commit (`halted=`), with the broker lock held. `runtime_arm_tick` reverts the overlay whenever the stored state is not ARMED. <br>**Tests**: `test_watchdog_unhealthy_refuses_before_anything`, `test_watchdog_halt_asserted_refuses`, `test_s5_halt_between_gates_and_overlay`, `test_s5_halt_mid_ceremony_rolls_back`, `test_s5_halt_check_error_refuses`, `test_s5_halt_right_after_arm_tick_reverts`, `test_s5_service_wires_halt_recheck`, `test_tick_never_downgrades_latch`, `test_l5_live_halt_never_touched`. <br>**New**: `test_overlay_never_touches_hard_expiry_or_watchdog_settings` (hard expiry still binds while armed), `test_runtime_arm_module_has_no_authority_over_watchdog_or_cancels`, `test_any_latched_state_reverts_a_live_runtime_arm[HALTED/STOPPED/MONITOR]`, `test_unreadable_state_reverts_a_live_runtime_arm`. | PASS |
| 3 | Single-process ownership | **Fix 2.** <br>**New**: `test_two_real_processes_only_one_owns_the_volume` (subprocesses; the lock is released when the owner is killed and a restart takes it again), `test_second_process_refuses_to_runtime_arm` (a child process holds the lock; this process refuses a valid token and does not burn it), `test_no_ledger_path_means_no_ownership_and_refusal`. The existing `test_s2_concurrent_*` tests cover concurrency within one process. | PASS (fixed) |
| 4 | The $0.05 cumulative floor budget survives restart, reversals, pending orders and cancel uncertainty | **Fix 1.** <br>**New**: `test_budget_charged_durably_on_admission`, `test_budget_survives_process_restart_in_memory_reset_and_module_reload`, `test_budget_survives_a_real_second_process`, `test_unreadable_or_corrupt_budget_fails_closed` (6 cases), `test_unwritable_budget_fails_closed_no_growth`, `test_missing_market_slug_fails_closed`, `test_pending_then_cancelled_order_stays_charged` (covers an uncertain cancel that is still pending and a confirmed cancel that is gone). <br>Reversals: case 2 of `test_circumvention_paths_cannot_reset_the_budget`. <br>Existing: `test_window_floor_budget_is_cumulative_and_refuses_once_spent`, `test_window_floor_budget_corrupt_state_fails_closed`. | PASS (fixed) |
| 5 | Asym cannot reset or circumvent its budget | **New** `test_circumvention_paths_cannot_reset_the_budget` tries each path: going flat; heavy-side flips, flat, then forcing `reversals=0`; a params reload (explicit defaults, a different param, unset); a new `STATE` object; zeroing `floor_spent` in memory; `reset()`; visiting another market and returning. None of them refills the budget. Only a genuinely new slug (`m3`) starts at 0. Module reload and a second process are covered in item 4. | PASS (fixed) |
| 6 | Reporting uses actual execution prices and fees | Lane code: `X.FILL_PX_VENUE` rows book `filled_cost` from the venue avgPx. `runner._executed_price` publishes `filled_cost/filled_qty` only for venue-priced rows and None otherwise. `venue_fees_usd` / `fees_in_cost` are used in the settled reconciliation (`_flat_at_venue_not_a_loss`). <br>**Tests**: `test_l5_btc5m_fill_price_accounting.py::test_price_improved_taker_fill_books_the_venue_price` (a price-improved taker fill: DOWN executed at 0.03 against a 0.05 limit books the venue price and survives a restart), `::test_no_venue_average_falls_back_to_the_limit_and_says_so`, `::test_a_fill_without_a_venue_price_is_never_published_as_confirmed`, `test_l5_btc5m_taker_fee_booking.py::test_the_fill_is_booked_at_the_venue_price_not_the_limit` (0.39 rather than 0.41), `::test_settled_net_counts_each_fee_once`. Neither feature touches this code. | PASS (already true; no change) |

### Regression on 8ee7023d9

Command:

```
python -m pytest -q -n 4 tests -p no:cacheprovider -rfE --timeout=300 -o tmp_path_retention_policy=none --basetemp=/home/user/l5_durable/tmp_rev
```

- Result: 30280 passed, 31 failed, 14 errors, 47 skipped, 2 xfailed, in 806 s.
- The 45 FAILED/ERROR names, with their prefixes stripped, are **identical** to `base_names.txt` (45). There are **0 new** failures and 0 that disappeared.
- Every one of them is a known baseline failure outside these features, such as `test_pmus_status_live_handoff` and `test_l5_chain_validation`.
- `tmp_rev` was deleted afterwards.

## STAGED VALIDATION SEQUENCE

Every stage keeps the current limits **unchanged**: 0.5 clip, 6 windows per campaign, unmatched 0.80, window loss 0.80, side 1.20, and every existing campaign and account cap.

Each live step needs:
- separate owner approval for this exact SHA;
- a deployment approval;
- watchdog `c1b19c2`'s account service left unchanged.

There is no automatic repeat. A failed or completed stage never relaunches by itself.

### Stage 1: runtime arming only (asymmetric accumulation OFF)

**Env flags**, in addition to the exact Campaign B configuration:

| Variable | Value |
|---|---|
| `L5_BTC5M_RUNTIME_ARM` | `ON` |
| `L5_BTC5M_RUNTIME_ARM_KEY` | an owner-provisioned secret of at least 32 bytes. It is never committed and never read by agents. |
| `L5_BTC5M_ASYM_ACCUM` | **unset** |
| `L5_BTC5M_ASYM_ACCUM_PARAMS` | unset |
| `L5_BTC5M_LIVE` | empty, which means staged env-disarmed |
| `L5_SHADOW_ONLY` | `1` |
| `L5_SUBMIT_PAUSE` | set |
| `PMUS_Q1_SESSION_ID` | set |

**1a. Shadow / disarmed** (no money):
1. Boot and confirm `L5_BTC5M_RUNTIME_ARM_STANDBY`. Confirm that no `L5_BTC5M_RUNTIME_ARM_LOCK_REFUSED` was emitted, so this process owns the volume.
2. Exercise the refusals: a replayed token, an expired token, a wrong `settings_digest`, a concurrent arm, and an arm while the watchdog halt is asserted. Each must refuse.
3. Do one disarm-during-arm.
4. Restart and confirm the lane comes back in standby with any ARMED reset to MONITOR.
5. Confirm the readiness gate passes before the window opens. This is the open risk in DESIGN.md.

**Success criteria for 1a**:
- every refusal is logged with the right stage;
- the state file never shows ARMED without `L5_BTC5M_RUNTIME_ARMED`;
- the watchdog halt is honoured within one loop iteration;
- 0 orders submitted.

**1b. Bounded live campaign**: one six-window campaign at 0.5 x 6. It is armed by one owner-minted token with a TTL of 5 minutes or less.

**Success criteria for 1b**:
- the arm completes every gate (`L5_BTC5M_RUNTIME_ARMED`);
- execution is behaviourally identical to Campaign B: same order types, maker/taker mix and limits;
- durable reconciliation is clean;
- settled P&L is reported from the venue avgPx and fees;
- the overlay reverts at the end of the campaign, at hard expiry, or on disarm;
- the lock is held by exactly one process.

**Abort criteria for 1a and 1b**, any one of which means disarm and stop:
- any arm that bypasses a gate;
- ARMED surviving a restart;
- a second process owning the lock;
- any watchdog halt, emergency cancel or order-age cancel failing to act;
- a reconciliation mismatch;
- any limit breach or account-loss ceiling hit;
- an unexplained refusal of a valid token. In this case stop and investigate; do not retry with the same token.

### Stage 2: controlled asymmetric accumulation ON (default params)

Run Stage 2 only after Stage 1b has settled and reconciled cleanly. It needs separate approval.

**Env flags**: Stage 1, plus:

| Variable | Value |
|---|---|
| `L5_BTC5M_ASYM_ACCUM` | `ON` |
| `L5_BTC5M_ASYM_ACCUM_PARAMS` | **unset**. Defaults: max_mult 2, max_ratio 3, floor_budget_usd 0.05, max_reversals 3, window_floor_budget_usd 0.05. |
| `L5_BTC5M_ASYM_ACCUM_BUDGET_PATH` | unset. The default is the state volume, next to the auth ledger. |

The cheap ladder must already be ON, as in the Campaign B config. Asym only grows a cheap-ladder rung.

**2a. Shadow**: one disarmed campaign.
- Inspect the STEP `asym_accum` traces.
- `btc5m_asym_floor_spent.json` must be created on the volume and must be ≤ 0.05 per market.
- Restart in the middle of a window and confirm `window_floor_spent` carries over.

**2b. Bounded live**: one six-window campaign at 0.5 x 6.

**Success criteria for Stage 2**:
- in every market, the durable `floor_spent` is ≤ 0.05;
- every GROW is within `fits`, so no limit is breached;
- settled per-window worst-case floor ≥ −min(window_loss, unmatched);
- settled net is reported split into opening acquisitions and subsequent accumulation, from venue prices and fees;
- `ERROR_NO_GROWTH` is 0, unless it is explained by a deliberate fault.

**Abort criteria for Stage 2**, any one of which means disarm and stop:
- any market's `floor_spent` > 0.05;
- the ledger is missing or unreadable while the flag is ON (growth stops by itself, but the campaign still stops);
- a grown order is placed outside its limits;
- the asymmetry ratio goes above 3;
- more than 3 reversals are acted on;
- any of the Stage 1 abort criteria.

## Open risks

- **Parity proof scope.** Parity rests on the code gates, the wrapper equality tests and an identical full-suite failure set. No end-to-end executor A/B was replayed against a 2e76f9333 build.
- **The asym budget is charged at admission by the ladder, not at venue acceptance.** A grown set that the executor later refuses, or that is never submitted, still consumes budget. This is conservative: it can under-use the budget but never over-spend it.
- **The asym budget file is not covered by the runtime-arm process lock**, because asym can run without runtime arm. Cross-process safety relies on the flock around each read-modify-write. Two writers would still never lower a value, but two lane processes on one volume remain unsupported.
- **The process lock is advisory and local to the volume.** It does not guard against two replicas on different volumes. Keep the deployment at 1 replica.
- **The runtime-arm key lives in the lane's environment**, and the disarm endpoint is unauthenticated (an internal-network denial-of-service risk). Both are noted in DESIGN.md.
- **The readiness gate before the window opens has not yet been exercised in a disarmed staging run** (Stage 1a step 5).
- **No accumulation rule is proven.** Stage 2 is a measurement, not a promotion. Report opening economics and accumulation economics separately.
- **There are 45 pre-existing baseline test failures** outside these features. They are unchanged and are not fixed here.
