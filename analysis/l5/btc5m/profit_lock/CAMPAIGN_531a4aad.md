# BTC5m profit A/B/C campaign on 531a4aad: authorisation package (NOT APPROVED, NOT APPLIED)


> **Successor release candidate (NOT APPROVED): `ed2dac9cb2089ea746dcf189cc67d3757936d2e0`.**
> 531a4aad plus a logging-only change: the STEP line carries `profit_trace` (arm, floor / high_water, gate
> verdict, veto reasons, proposed and placed C order; no ids; absent when flags unset; fail-safe with an error
> counter). No decision, order, cap or state change; lane image import closure unchanged; full suite failing ids
> identical to the 43-id baseline (REGRESSION_BASELINE_e8fe8226). If the owner approves it in their own words for
> that exact SHA, it supersedes 531a4aad for this campaign with every parameter below unchanged, and
> `campaign_report.py` reads the logged fields directly instead of inferring C activation and vetoes.
* **Release SHA:** `531a4aad71760cdc79c37955b411b7c2713612fb` (branch `dev/l5-btc5m-abc-ceiling-100`).
  It is `fcd52313` plus docs/tests plus one source line: `src/l5_venue_authoritative.py` `AUTHORIZED_CEILING_USD` 85 -> 100 (see §9).
  Later commits on the branch touch only `analysis/` and `tests/`. Deploy exactly this SHA.
* **Status:** prepared offline on 2026-12-12. Nothing was set, deployed or armed. Only the owner's own words, naming this SHA, T0, hard expiry and the limits below, authorise anything.
* Supersedes the SHA in `PACKAGE_FULL.md` / `PACKAGE_REDUCED.md` for this campaign. Their §3–§7 still apply, with the changes listed here.

## 1. Parameters fixed at approval time

| parameter | value |
|---|---|
| `T0` | the first 5-minute slot ≥ approval time + 30 min (UTC, `HH:MM` with `MM` divisible by 5) |
| hard expiry | `T0 + 120 min` (24 windows; the last window opens at `T0 + 115 min`) |
| campaign id | `btc5m-pabc24-<YYYYMMDD>-<HHMM>z` (reduced: `btc5m-pabc24r-…`) |
| deployment | the lane deployment's `L5_DEPLOYMENT_ID` |
| day realized | publisher `day_realized.utc_day_realized_usd` at generation time |

Example only: approval at 13:45Z gives T0 = 14:15Z and hard expiry 16:15Z. The generator refuses a T0 that has already started and a T0 beyond the approval document's maximum age.

## 2. Generator command (run on 531a4aad, at approval time)

```
python3 scripts/l5_btc5m_arming_package.py \
  --t0 <T0> --hard-expiry <T0 + 120 min> \
  --campaign-id btc5m-pabc24-<YYYYMMDD>-<HHMM>z \
  --deployment <L5_DEPLOYMENT_ID> \
  --windows 24 --live-max-windows 24 \
  --maker-only --accumulation-all --dynamic-accum --hybrid C \
  --adaptive-completion ON --ac-budget-usd 0.05 \
  --exposure-usd 2.00 --unmatched-usd 0.40 \
  --window-loss-usd 0.50 --daily-loss-usd 5.00 --campaign-loss-usd 2.00 \
  --stop-consecutive-losses 3 --stop-loss-per-window-usd 0.15 \
  --day-realized-usd <publisher day_realized now> \
  --profit-abc
```

Dry run at 531a4aad, 2026-12-12 13:39Z (T0 14:15Z, deployment `DRYRUN`, day realized 0): `"validation": {"ok": true, "failures": []}`. Each run makes fresh `env`/`appr`/`probe` nonces. Never reuse a document from an earlier campaign or from this dry run.

## 3. Full variable set (lane `l5-btc5m-live`; names and values, no secrets)

**A. Emitted by the generator (`variables`). Copy verbatim.**

| variable | value |
|---|---|
| `L5_PERSISTENT_ENVELOPE` | JSON: approved, PERSISTENT, strategies STRADDLE+ACCUMULATE, series `cpc-btc-updown-5m-`, `taker_allowed` false, aggregate 2.00, per market 2.00, daily loss 5.00, expires = hard expiry, fresh nonce |
| `L5_CAMPAIGN_APPROVAL_BTC5M` | JSON: 24 `window_starts` T0 … T0+115, `max_windows` 24, total exposure 2.00, daily loss 5.00, hard expiry, fresh nonce |
| `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN` | JSON: class `BEHAVIOUR_PROBE_CAMPAIGN_EV_UNPROVEN`, the 24 slugs, window loss 0.50, campaign loss 2.00, `PAYOFF_AWARE_BOUNDED`, `ALL_WINDOWS`, fresh nonce |
| `L5_BTC5M_ACCUMULATION_DOC_SHA256` | sha256 of the probe document (generated) |
| `L5_BTC5M_CAMPAIGN_LOSS_HALT` | JSON: campaign id, max loss 2.00, stop after 3 consecutive losses ≤ −0.15 |
| `L5_BTC5M_NOT_AFTER`, `L5_LIVE_AUTH_NOT_AFTER`, `L5_BTC5M_HARD_EXPIRY_UTC` | hard expiry |
| `L5_LIVE_AUTH_MAX_WINDOWS` | `24` |
| `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` | `0.50` |
| `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` | `0.40` |
| `L5_WINDOW_BUDGET_EXACT` | `ON` |
| `L5_BTC5M_DYNAMIC_SIZING` | `OFF` |
| `L5_BTC5M_DYNAMIC_ACCUM` | `ON` |
| `L5_BTC5M_HYBRID_EXEC` | `C` |
| `L5_BTC5M_HYBRID_TAKER_POLICY` | `LOCK` |
| `L5_BTC5M_TAKER_COMPLETION` | `NO` |
| `L5_BTC5M_ADAPTIVE_COMPLETION` | `ON` |
| `L5_BTC5M_AC_LOSS_BUDGET_USD` | `0.05` |

**B. Emitted by the generator (`also`).**

| variable | value |
|---|---|
| `L5_BTC5M_CAMPAIGN` | `ON` |
| `L5_BTC5M_ACCUMULATION` | `ALL` |
| `L5_BTC5M_PROFIT_ABC` | `ROTATE` |
| `L5_BTC5M_PROFIT_LOCK` | `ON` |
| `L5_BTC5M_PROFIT_LOCK_PARAMS` | `{"retain_frac": 1.0}` |
| `L5_BTC5M_PROFIT_ACCUM` | `ON` |
| `L5_BTC5M_PROFIT_ACCUM_PARAMS` | `{"upside_spend": 0}` |
| `PMUS_Q1_ARM` | the owner sets it equal to `PMUS_Q1_SESSION_ID` (never printed) |

**C. Set explicitly (fcvab24 values proven by its STEP lines; later campaigns changed them).**

| variable | value |
|---|---|
| `L5_BTC5M_WINWIN_FCV` | `ALTERNATE` |
| `L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS` | `1` |
| `L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM` | `ALTERNATE` |
| `L5_BTC5M_DACC_MARKET_DOMINANCE` | `ON` |

**D. Ceiling (new for this SHA).** `L5_MAX_CUMULATIVE_LOSS_USD` = `100` on the lane, and the same on the publisher (`analysis/recon/CEILING_100.md`). A lane at 100 against a publisher at 85 fails closed (`CEILING_DISAGREES_WITH_ACCOUNT_RISK`).

**E. Everything else** that feeds `L5_BTC5M_EFFECTIVE_CONFIG` or a STEP key equals the variable set of fcvab24 deployment `e98e399a` (names and values compared by the owner in the dashboard; Claude never reads values). Names added after 2026-12-11 05:27Z stay **unset**: `L5_BTC5M_DYN_SIZE*`, `L5_BTC5M_SIZING_MODEL`, ACCUM_CTRL / SEG / OPP / MAKER_EXEC / FALLING_SELECT, successor/chain names.

**F. Leave unset:** `L5_BTC5M_PREARM_HEADROOM_GATE` (unset = ON), `L5_BTC5M_PREARM_WATCHDOG_WAIT_S` (unset = 120 s).

**Watchdog service:** `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` = hard expiry.

### Parity with fcvab24 (e98e399a, bd3bfbe97)

Reconstructed from e98e399a's logs (read-only): `L5_BTC5M_PLAN` 05:28:04Z (24 slugs 0550z–0745z, source OWNER_APPROVAL_WINDOW_STARTS, 2 orders/window) and `L5_BTC5M_EFFECTIVE_CONFIG`: account_cap 2.00, max_exposure 2.00, clip 0.05, STRADDLE, book_relative true, max_resting 4, live_order_bound 2, repeat true, requote 2, join 0, leg_max_age 240, no_new_entry_after 270, pair_ceiling 0.99, max_completed 0.96, completion 0.90, max_side 1.20, max_unmatched 0.40, max_window_loss 0.50, fill model measured, taker_completion false, campaign_loss_halt SET, all `p_*_set` false, one_sided false, pace false, entry_bid_band 0:0, reprice 0, inventory_ranking false. STEP (0555z, idx 71): `winwin_fcv_arm` ALTERNATE/B on, `open_offset_arm` ALTERNATE ticks 1 T on, `accumulation_arm` ALL/24, `accumulation_eval.dynamic` true, valuation MARKET_DOMINANCE, gross_ceiling 10, `hybrid_exec` C/LOCK/granted false, `adaptive_completion_arm` ON/B/0.05/0.002/20, `winwin_trace.band` 0.02, `dynamic_sizing` null, no `dyn_size_arm`.

Every value in §3A/§3C reproduces those. Differences against fcvab24, all intended:

| difference | class |
|---|---|
| `L5_BTC5M_PROFIT_ABC=ROTATE`, `PROFIT_LOCK=ON` + params, `PROFIT_ACCUM=ON` + params | A/B/C rotation (arm A = no veto, no accumulation step) |
| `L5_MAX_CUMULATIVE_LOSS_USD=100`, code ceiling 100 | owner-approved ceiling change |
| pre-arm watchdog gate, pre-arm headroom gate, Dockerfile snapshot-module copy | safety-only commits (fcd52313) |
| `profit_abc_arm` STEP key | logging |
| nonces, dates, slugs, document hashes | per-campaign |

Confirmed: DYNAMIC_SIZING OFF, DYNAMIC_ACCUM ON, HYBRID C with TAKER_COMPLETION=NO (policy LOCK), FCV ALTERNATE, open offset ALTERNATE ticks 1, MARKET_DOMINANCE ON; limits clip 0.05, exposure 2.00, side 1.20, unmatched 0.40, window 0.50, campaign 2.00, daily 5.00, stop after 3 consecutive losses ≤ −0.15. Clip and side come from §3E (env unchanged from e98e399a), not from the generator, so the boot check (§7) is what proves them.

## 4. The 24 windows, arms and hard expiry

Arms are a pure function of the slug's slot `s = (HH*60+MM)/5`: ABC = `"ABC"[s % 3]`; FCV B and open-offset T iff `s` is odd. Each of the 6 (FCV, ABC) cells gets exactly 4 windows for any T0.

| arm | what it does (code) |
|---|---|
| A | baseline: `_profit_lock_on` and `_profit_accum_on` return False under ROTATE, so no veto and no accumulation step whatever the PROFIT_* flags say. Equal to the bd3bfbe9 controller given the same env (`test_arm_a_is_baseline_even_with_lock_and_accum_flags_on`, `test_arm_a_equals_unset_except_the_arm_key`). |
| B | profit-lock veto at `retain_frac` forced to 1.0 (`abc_lock_cfg`): a PLACE that would lower the secured floor is refused `PROFIT_LOCK_*`; never accumulates (`test_arm_b_vetoes_at_retain_one_and_never_accumulates`). |
| C | the same veto, plus at most one resting `PROFIT_ACCUM` order per window, floor-raising only: under ROTATE `upside_spend` is forced to 0 and an `UPSIDE_SPEND` proposal is refused in code (`UPSIDE_SPEND_FORBIDDEN`). Sent through `_place` with every cap (`test_arm_c_places_a_floor_raising_complement`, `test_upside_spend_never_fires_in_any_arm`). |

Example table for T0 = 14:15Z (shift to the approved T0):

| # | slug | slot | FCV | offset | ABC |
|---|---|---|---|---|---|
| 1 | 1415z | 171 | B | T | A |
| 2 | 1420z | 172 | A | C | B |
| 3 | 1425z | 173 | B | T | C |
| 4 | 1430z | 174 | A | C | A |
| 5 | 1435z | 175 | B | T | B |
| 6 | 1440z | 176 | A | C | C |
| 7–12 | 1445z–1510z | 177–182 | repeat | | |
| 13–18 | 1515z–1540z | 183–188 | repeat | | |
| 19–24 | 1545z–1610z | 189–194 | repeat | | |

Hard expiry 16:15Z for this example: `L5_BTC5M_HARD_EXPIRY_UTC`, `NOT_AFTER`, `LIVE_AUTH_NOT_AFTER`, the envelope and the watchdog all carry it. Past it, the lane cancels by exact id and latches; the watchdog cancels anything submitted after it.

**Maker-only on every PLACE in every arm.** Every intent is built with `post_only: True` (`_place`); `_order_fault` refuses any non-post_only order with `TAKER_NEVER_SENT` unless a taker completion grant exists, and none can exist here (`TAKER_COMPLETION=NO`, envelope `taker_allowed` false, hybrid policy LOCK, granted false). The PROFIT_ACCUM op is built `post_only: True` and also goes through `_place`. Tests: `tests/test_l5_btc5m_execution.py` (`TAKER_NEVER_SENT` for `post_only` False/None), `tests/test_l5_btc5m_profit_abc.py::test_arm_c_places_a_floor_raising_complement` (`post_only is True`), `tests/test_l5_btc5m_dynamic_accum.py::test_taker_never`.

**Inventory limits (all arms):** exposure 2.00 per market and aggregate, max side 1.20, unmatched 0.40, max resting 4, live order bound 2, window loss 0.50; C's order is additionally capped by `_unmatched_cap()` and the halt room.

## 4a. What the campaign implements: profit-protected accumulation (checked in code and tests at 531a4aad)

**(a) Asymmetric opening, lot-cost complement. Implemented.**
* Openings come from the unchanged controller: STRADDLE, book-relative, requote 2, join 0, open offset ALTERNATE ticks 1. Prices follow the live book, so there is no fixed 50/50 and no fixed ladder. fcvab24 opened at, for example, DOWN 0.55 / UP 0.52, and later DOWN 0.36 and 0.12.
* `l5_btc5m_profit_lock.complement_target` computes the complement from the actual state:
  * the light side is the outcome with the lower reserved payoff;
  * gap = p_heavy − p_light, from lot costs including fees and the pending reservation;
  * px_max = (p_heavy − need)/gap − fee;
  * price = min(px_max, executable bid). It never crosses: "no midpoint, no 50c, no ladder".
* Tests:
  * `test_l5_btc5m_profit_lock.py::test_asymmetric_open_complement_target_from_actual_lot_cost` (parametrised over prices and sides);
  * `::test_monotonic_move_away_complement_price_follows_book_not_a_ladder`;
  * `::test_partial_fill_and_pending_shrink_the_complement`;
  * `test_l5_btc5m_profit_accum.py::test_asymmetric_start_complement_is_floor_raising_and_lot_derived`;
  * `::test_monotonic_move_complement_price_follows_executable_bid`.

**(b) Repeated acquisitions within caps. Implemented.**
* Same-side EXTEND runs in **all three arms**. It is the dynamic accumulation (`DYNAMIC_ACCUM=ON`, `accumulation_eval` role EXTEND, `ACCUMULATE_EXTEND`) and is bounded by side 1.20, unmatched 0.40, exposure 2.00 and window loss 0.50. In fcvab24 it placed 84 orders.
* Tests:
  * `test_l5_btc5m_dynamic_accum.py::test_open_then_multiple_same_side_adds_and_replenishment`;
  * `test_l5_btc5m_accumulation.py::test_extend_is_a_maker_buy_on_the_held_side`;
  * `::test_repeat_same_side_fills_keep_extending`.
* Arm C also runs `_profit_accum_step` on every step. It keeps at most **one resting** PROFIT_ACCUM order. After that order fills or is cancelled, the next step proposes again (`PA.propose`), so acquisitions repeat until one of these stops them:
  * the floor gap closes;
  * `no_add_after_s`;
  * the unmatched cap (`_unmatched_cap`);
  * the halt room.
* Each proposal is FLOOR_RAISING only (COMPLEMENT, or a SWING that raises the floor). Under ROTATE, `upside_spend` is forced to 0.
* Tests:
  * `test_l5_btc5m_profit_abc.py::test_arm_c_places_a_floor_raising_complement`;
  * `test_l5_btc5m_profit_accum.py::test_places_one_upside_order_through_place_and_never_doubles`;
  * `::test_restart_keeps_state_and_does_not_double`.

**(c) Protection of established profit. Implemented for arms B and C.**
* **High-water floor:** `PL.high_water(fills)` is the maximum, never negative, of the filled floor over fill-ordered prefixes. `PL.gate` refuses any add whose filled-case floor falls below `retain_frac (1.0) × hw` (`PROFIT_LOCK_FLOOR`). An add that does not raise the floor must have positive edge at mid (`PROFIT_LOCK_NO_EDGE`).
* **Reservation:** `PL.floor(qty, cost, pending)` charges every outstanding order at its worst case. `_profit_lock_state` builds `pending` from EVERY outstanding order (resting, cancel in flight, UNCERTAIN) before each admission. Any UNCERTAIN row refuses adds (`ORDER_UNCERTAIN`, fail closed), while cancels of our own orders still run.
* **Restart reconstruction:** the state and the high-water mark are rebuilt from the durable ledger, not from memory.
* Tests:
  * `test_l5_btc5m_profit_lock.py::test_high_water_is_max_prefix_and_never_negative`;
  * `::test_partial_fill_reserves_only_the_remaining_quantity_and_never_double_spends`;
  * `::test_cancel_race_order_with_cancel_in_flight_stays_reserved_and_late_fill_rebuilds_hw`;
  * `::test_restart_rebuilds_the_same_verdict_from_the_durable_ledger`;
  * `::test_uncertain_or_mismatched_state_refuses_adds_but_cancels_still_run`;
  * `test_l5_btc5m_profit_accum.py::test_reservation_applied_on_every_admission_decision`;
  * `::test_fail_closed_uncertain_no_add_but_own_cancel_runs`;
  * `::test_high_water_after_restart_equals_before_even_below_current_floor`.

**Not implemented, or limited (stated plainly):**
* **Arm A has no profit protection.** It runs no veto and no profit accumulation: an add may lower an established floor, as in fcvab24.
* **Arm B protects but never accumulates profit-funded.** After the floor locks, B only vetoes floor-lowering adds. Its ordinary controller EXTEND/accumulation continues only if it passes the veto.
* **Arm C accumulates only after a lock** (hw > 0; otherwise `NO_LOCK`), and only floor-raising, with no upside spend. Before the first lock, C behaves like A.
* **Protection is per window.** There is no cross-window carry of profit and no portfolio floor across markets.
* **One market at a time, one resting PROFIT_ACCUM order at a time.**
* **No proven accumulation rule.** The ATTRIBUTION_C replay showed C raises the floor by trading away upside, at pair costs above 1. That swap is not evidence of profit.
* **Logging gap:** the runner's STEP line does not log the executor's `profit_accum` or `profit_lock` traces. C activation and the PROFIT_ACCUM order reason are therefore **inferred** in `campaign_report.py`. B/C vetoes are visible only as `PROFIT_LOCK_*` entries in `refused`. This is not a safety issue. A `src` fix would move the SHA and needs separate approval.

## 5. Limits (none raised)

| limit | value |
|---|---|
| clip | 0.05 |
| exposure (market and aggregate) | 2.00 |
| max side | 1.20 |
| unmatched | 0.40 |
| window loss | 0.50 |
| campaign loss | 2.00 |
| daily loss | 5.00 |
| consecutive-loss stop | 3 windows each ≤ −0.15 |
| windows | 24 |
| lifetime ceiling | 100 (publisher and lane) |

## 6. Preconditions (all must hold; recorded in the arming request)

1. Publisher account snapshot fresh, hash-valid, status **RECONCILED** (quote `sequence` and `content_sha256`).
2. **Headroom:** `H = headroom.new_exposure_usd ≥ 2.50 + E + R` (E = open exposure outside this campaign, R = other lanes' reservations; both must be 0.00).
3. Durable reconciliation: no UNCERTAIN order, no foreign/unreconciled exposure, **0 open orders** on the account.
4. Watchdog: a sweep after its redeploy shows `halt` null, `open_orders` 0, all registries OK, `btc5m_hard_expiry.expiry_utc` = this hard expiry.
5. Ceiling 100 on both publisher (`L5_VENUE_AUTHORITATIVE.ceiling_usd` "100", no `CEILING_ABOVE_AUTHORIZED`) and lane env.
6. Previous campaign settlement audit complete (`CONTINUATION.md` §2).
7. Suite: no new failures against the 43-id e8fe8226 baseline (holds at 531a4aad; see the validation report).

**State read 2026-12-12 13:38–13:44Z (read-only):** publisher 16db56f9 (761f86d5) shows `ceiling_usd` "100", lifetime headroom **5.8179**, drawdown headroom 5.7004, but `reconciliation.status` **UNRECONCILED** (`EQUITY_TRANSFERS_NOT_ESTABLISHED`), `new_exposure_usd` null, and `L5_VENUE_AUTHORITATIVE` REFUSED `CASH_NOT_READ` on its first pass. **Preconditions 1 and 2 do not hold yet.** If H becomes positive but < 2.50, use §11.

## 7. Deploy sequence (each step only after owner approval of this SHA)

1. Stage all variables (§3) with skipDeploys. Do not touch the publisher beyond the ceiling deploy already approved.
2. **Watchdog first:** set `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC`, redeploy the watchdog alone, wait for a sweep meeting precondition 4.
3. **Lane alone,** deploy with `commitSha = 531a4aad71760cdc79c37955b411b7c2713612fb`, ≥ 5 min before T0 (the pre-arm watchdog gate waits up to 120 s).
4. Boot check before T0 (halt with `L5_LIVE_HALT` or the watchdog on any mismatch): `L5_BTC5M_STORED_STATE` not latched; `PREARM_WATCHDOG` ARM_OK; `PREARM_HEADROOM` ARM_OK; `L5_BTC5M_ARM` ok with the new nonce; `L5_BTC5M_PLAN` = the 24 approved slugs; `EFFECTIVE_CONFIG` equal to the fcvab24 line in §3.
5. First STEP of the first window: `profit_abc_arm` {ROTATE, arm = "ABC"[s%3]}, `winwin_fcv_arm` {ALTERNATE, B iff odd}, `open_offset_arm` {ALTERNATE, ticks 1, on iff odd}, `hybrid_exec` {C, LOCK, granted false}, `adaptive_completion_arm` {ON, B, 0.05, 0.002, 20}, `accumulation_arm` {ALL, 24}, `accumulation_eval.dynamic` true / MARKET_DOMINANCE / gross_ceiling 10, `dynamic_sizing` null, no `dyn_size_arm`. Any difference: halt at once.

## 8. Abort, rollback, no relaunch

* **Abort:** set `L5_LIVE_HALT` (or the watchdog halt). The lane stops submitting and cancels by exact id; the watchdog cancels anything still open. Confirm `open_orders` 0 in the next sweep.
* **Terminal events:** hard expiry, `CAMPAIGN_LOSS_EXHAUSTED`, consecutive-loss stop. Each ends the campaign.
* **Rollback:** after open orders are 0, remove the campaign documents (§3A/B) so the lane returns to RESIDENT_DISARMED; redeploy the previous lane image (e8fe8226) if wanted. Ceiling rollback per `CEILING_100.md` (env 85, lane first).
* **No automatic relaunch or repeat.** Money-moving sessions fail closed and do not restart themselves; the chained successor handover is not in this release and stays OFF. A next campaign is a new package under `CONTINUATION.md` with fresh approval.

## 9. Release validation summary (offline, 2026-12-12)

* `git diff fcd52313 531a4aad -- src`: one line, `AUTHORIZED_CEILING_USD = D("85")` -> `D("100")`. Other changes: analysis docs, `campaign_report.py`, `tools/attrib_c.py`, 3 test files.
* Lane image: all 69 modules copied by `deploy/l5_btc5m_live/Dockerfile` import cleanly in an image-only tree; `test_l5_btc5m_dockerfile_import_closure.py` and `test_l5_btc5m_image_deps.py` pass. Modules reachable only through guarded/lazy imports are not copied, as before.
* Profit A/B/C, profit_lock, profit_accum tests: pass (see the session report for the full-suite comparison).

## 10. Approval sentence (owner's own words; fill the brackets)

> I approve the BTC5m profit A/B/C campaign on commit 531a4aad71760cdc79c37955b411b7c2713612fb, campaign id btc5m-pabc24-[YYYYMMDD]-[HHMM]z, T0 [YYYY-MM-DDTHH:MMZ], hard expiry [T0 + 120 min], 24 windows, with the variable set in CAMPAIGN_531a4aad.md §3 and these limits unchanged: clip 0.05, exposure 2.00, side 1.20, unmatched 0.40, window loss 0.50, campaign loss 2.00, daily loss 5.00, stop after 3 consecutive losses of 0.15, lifetime ceiling 100. Maker-only, no taker, no automatic relaunch. Deploy the watchdog first, then the lane alone at this SHA.

## 11. Reduced-budget variant (parameterised by headroom)

Use when precondition 2 fails but `H − E − R − 0.50 ≥ 0.15`:

```
L  = floor_to_cent(H − E − R − 0.50),   0.15 ≤ L ≤ 2.00
w  = min(0.50, L)        unmatched = min(0.40, L)
```

| H (E = R = 0) | L | w | unmatched | executor config |
|---|---|---|---|---|
| ≥ 2.50 | 2.00 | 0.50 | 0.40 | full package |
| 1.00 – 2.49 | H − 0.50 | 0.50 | 0.40 | identical to full; only the halt binds sooner |
| 0.65 – 0.99 | H − 0.50 | L | min(0.40, L) | per-window caps tighter for all arms equally (recorded as a departure from fcvab24) |
| < 0.65 | — | — | — | do not run |

Generator: the §2 command with `--campaign-id btc5m-pabc24r-…`, `--campaign-loss-usd <L>`, `--window-loss-usd <w>`, `--unmatched-usd <unmatched>`; everything else unchanged (the generator refuses w > L). The approval sentence names L, w and unmatched instead of 2.00/0.50/0.40. Early-stop analysis follows `PACKAGE_REDUCED.md` §4.
