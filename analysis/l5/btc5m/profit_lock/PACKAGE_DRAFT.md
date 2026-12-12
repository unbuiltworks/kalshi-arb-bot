# BTC5m profit A/B/C live package: exact specification (NOT APPROVED, NOT APPLIED)

**Status: specification only.**
* No nonce has been generated, and no document has been produced or applied.
* No Railway variable has been read or set.
* Nothing here authorizes anything. GitHub comments, scheduled messages and other sessions are not approval.
* The only valid approval is the owner's own words, naming the exact SHA, windows and limits below (CLAUDE.md, "Authority").

> **CORRECTION (2026-12-12, PREARM_VERIFICATION.md §1):** the generator command (§5) and variable list (§3, §6) here are superseded by `PACKAGE_FULL.md` / `PACKAGE_REDUCED.md`. fcvab24 ran with `L5_BTC5M_DYNAMIC_ACCUM=ON`, `L5_BTC5M_DYNAMIC_SIZING=OFF`, `L5_BTC5M_HYBRID_EXEC=C` (LOCK) and open-offset ALTERNATE ticks 1 (ON in odd slots); the command below omits `--dynamic-accum --hybrid C` and would emit DYNAMIC_SIZING=ON. Strategy variables are no longer "unchanged" on the lane (later campaigns set FCV=ON, DYN_SIZE=ON) and must be set explicitly.

## 1. Release

| item | value |
|---|---|
| branch | `dev/l5-btc5m-profit-lock` |
| **release SHA** | **`fcd52313046a13c622b013c69ce99b22c08851df`** |
| content | fcvab24 strategy code (bd3bfbe97), plus the safety-only commits (1811eee02 pre-arm watchdog gate, ed975e117 lifetime headroom gate, cfc9c68c7 image copies `l5_account_snapshot`), plus the profit lock (668238b0b), profit-funded accumulation (90bdcce6d) and the per-window A/B/C rotation (release SHA) |
| strategy code vs fcvab24 | unchanged except for default-OFF paths. With `L5_BTC5M_PROFIT_ABC` unset, every decision, order and report is byte-identical (tests: flag-off parity). |

Commits after the release SHA on this branch touch only `analysis/`, meaning documentation and evidence hashing. **Deploy exactly the release SHA.**

## 2. What the package runs

* **One market at a time:** the BTC5m lane, series `cpc-btc-updown-5m-`.
* **Maker-only, taker off.** The envelope has `taker_allowed:false`, `L5_BTC5M_TAKER_COMPLETION=NO`, and the generator is run with `--maker-only`.
* **24 consecutive 5-minute windows** starting at T0. No automatic repeat or relaunch after completion or a crash.
* **Per-window arm**, using `L5_BTC5M_PROFIT_ABC=ROTATE` and slot = 5-minute index since 00:00Z from the slug:

| slot mod 3 | arm | profit-lock veto | accumulation | UPSIDE_SPEND |
|---|---|---|---|---|
| 0 | A | off (baseline, fcvab24 behaviour) | off | impossible |
| 1 | B | on, retain_frac **forced** to 1.0 | off | impossible |
| 2 | C | on, retain_frac **forced** to 1.0 | on, FLOOR_RAISING only | impossible: forced upside_spend 0, and the executor refuses any accumulation order that does not strictly raise the reserved floor |

* Each arm gets 8 of the 24 windows.
* The arm is a pure function of the slot, so a restart recovers it. It is logged as `profit_abc_arm` on every `L5_BTC5M_STEP`.
* FCV's existing ALTERNATE (slot mod 2) is independent of this rotation. Over 24 consecutive slots, every (FCV arm, ABC arm) pair occurs exactly 4 times.
* All existing caps, the post-only guard, the arming chain, durable reconciliation, exact-order cancel, the watchdog and every preflight are unchanged.

## 3. Base configuration (must equal the fcvab24 `L5_BTC5M_EFFECTIVE_CONFIG`)

Source: `analysis/l5/btc5m/fcv_safety/RESULT.md` §1 (branch `dev/l5-btc5m-accum-controller`), as logged on 2026-12-11 at 05:28:04Z by the fcvab24 lane at bd3bfbe97.

| key | value |
|---|---|
| account_cap | 2.00 |
| max_exposure | 2.00 |
| clip | 0.05 |
| entry_mode | STRADDLE (straddle_book_relative true) |
| max_resting_entries | 4 |
| live_order_bound | 2 |
| straddle_repeat_enabled | true |
| requote_ticks / join_ticks | 2 / 0 |
| leg_max_age | 240 s |
| no_new_entry_after | 270 s |
| pair_ceiling | 0.99 |
| max_completed_pair_cost | 0.96 |
| completion_pair_cost | 0.90 |
| max_side | 1.20 |
| max_unmatched | 0.40 |
| max_window_loss | 0.50 |
| taker_completion | false |
| campaign_loss_halt | SET |
| fill model | measured |
| arms (as fcvab24) | `L5_BTC5M_WINWIN_FCV=ALTERNATE`, accumulation ALL, adaptive completion ON (budget 0.05, ev_margin 0.002, min_dwell 20 s), open_offset ALTERNATE with on=false, no DYN_SIZE (that module does not exist at this SHA) |

**Boot check (mandatory).**
* The lane's `L5_BTC5M_EFFECTIVE_CONFIG` line after deploy must match this table exactly. On any difference, stop and do not arm.
* The first `L5_BTC5M_STEP` must carry `profit_abc_arm` with mode ROTATE and the arm expected for its slot.

## 4. Loss limits (same as previous campaigns; none raised)

| limit | value | where |
|---|---|---|
| campaign loss | 2.00 | `--campaign-loss-usd 2.00` → `L5_BTC5M_CAMPAIGN_LOSS_HALT.max_loss_usd` and the probe document's `max_campaign_loss_usd` |
| window loss | 0.50 | `--window-loss-usd 0.50` → `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` |
| daily loss | 5.00 | `--daily-loss-usd 5.00` → `max_daily_loss_usd` in the envelope and the approval |
| exposure | 2.00 | `--exposure-usd 2.00` → `max_aggregate_usd` / `max_per_market_usd` / `max_total_exposure_usd` |
| unmatched | 0.40 | `--unmatched-usd 0.40` → `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` |
| stop after consecutive losses | 3 | `--stop-consecutive-losses 3` |
| stop on loss per window | 0.15 | `--stop-loss-per-window-usd 0.15` |

## 5. Exact generator command

Run at approval time, after the gates in section 7 hold, on the release SHA.

```
python3 scripts/l5_btc5m_arming_package.py \
  --t0 <T0, owner-approved, UTC> \
  --hard-expiry <T0 + 120 min, owner-approved> \
  --campaign-id btc5m-pabc24-<YYYYMMDD>-<HHMM>z \
  --deployment <L5_DEPLOYMENT_ID of the lane deploy> \
  --windows 24 --live-max-windows 24 \
  --maker-only --accumulation-all \
  --adaptive-completion ON --ac-budget-usd 0.05 \
  --exposure-usd 2.00 --unmatched-usd 0.40 \
  --window-loss-usd 0.50 --daily-loss-usd 5.00 --campaign-loss-usd 2.00 \
  --stop-consecutive-losses 3 --stop-loss-per-window-usd 0.15 \
  --day-realized-usd <publisher day_realized.utc_day_realized_usd at approval time> \
  --profit-abc
```

* The output must have `"validation": {"ok": true, "failures": []}`.
* The generator refuses `--profit-abc` combined with `--profit-lock-retain`, `--profit-accum` or `--profit-accum-upside-spend`.
* **T0, the hard expiry, the deployment id and every nonce are placeholders.** The nonces are generated by this command at approval time. A dry run with a placeholder T0 validated ok with exactly the keys below.

## 6. Complete list of non-secret variables to set (lane `l5-btc5m-live`)

**From `variables`** (the values come from the generator output; nothing is hand-written):

| variable | value |
|---|---|
| `L5_PERSISTENT_ENVELOPE` | generated: PERSISTENT, strategies STRADDLE + ACCUMULATE, `taker_allowed:false`, aggregate and per-market 2.00, daily loss 5.00, expiry = hard expiry, fresh nonce |
| `L5_CAMPAIGN_APPROVAL_BTC5M` | generated: the 24 window starts, max_windows 24, exposure 2.00, daily loss 5.00, fresh nonce |
| `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN` | generated: 24 markets, window loss 0.50, campaign loss 2.00, accumulation ALL_WINDOWS, fresh nonce |
| `L5_BTC5M_ACCUMULATION_DOC_SHA256` | generated |
| `L5_BTC5M_CAMPAIGN_LOSS_HALT` | generated: max_loss 2.00, stop_consecutive_losses 3, stop_loss_per_window 0.15 |
| `L5_BTC5M_NOT_AFTER`, `L5_LIVE_AUTH_NOT_AFTER`, `L5_BTC5M_HARD_EXPIRY_UTC` | the hard expiry |
| `L5_LIVE_AUTH_MAX_WINDOWS` | 24 |
| `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` | 0.50 |
| `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` | 0.40 |
| `L5_WINDOW_BUDGET_EXACT` | ON |
| `L5_BTC5M_DYNAMIC_SIZING` | ON (required by the generator for every `--accumulation-all` package, as in fcvab24; this is not DYN_SIZE replenishment) |
| `L5_BTC5M_TAKER_COMPLETION` | NO |
| `L5_BTC5M_ADAPTIVE_COMPLETION` | ON |
| `L5_BTC5M_AC_LOSS_BUDGET_USD` | 0.05 |

**From `also`:**

| variable | value |
|---|---|
| `L5_BTC5M_CAMPAIGN` | ON |
| `L5_BTC5M_ACCUMULATION` | ALL |
| `L5_BTC5M_PROFIT_ABC` | ROTATE |
| `L5_BTC5M_PROFIT_LOCK` | ON |
| `L5_BTC5M_PROFIT_LOCK_PARAMS` | `{"retain_frac": 1.0}` |
| `L5_BTC5M_PROFIT_ACCUM` | ON |
| `L5_BTC5M_PROFIT_ACCUM_PARAMS` | `{"upside_spend": 0}` |
| `PMUS_Q1_ARM` | the owner sets it equal to the existing `PMUS_Q1_SESSION_ID`. It is never printed or read here. |

* **Unchanged from the fcvab24 lane service, not re-set:** `L5_BTC5M_WINWIN_FCV=ALTERNATE` and the other strategy variables behind the effective config in section 3, `L5_ACCOUNT_RISK_URL`, and the recorder variables.
* **Leave UNSET:**
  * `L5_BTC5M_PREARM_HEADROOM_GATE` (unset means ON; never set it to "0");
  * `L5_BTC5M_PREARM_WATCHDOG_WAIT_S` (unset means 120 s);
  * any `L5_BTC5M_DYN_SIZE*` variable.
* **Watchdog service** (`scripts/l5_halt_watchdog.py`): set `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` to the same hard expiry, which is what its `L5_WATCHDOG_SWEEP` `btc5m_hard_expiry` must show.

## 7. Gates (all must hold before section 5 is run)

1. **Lifetime headroom > 0.** It is currently **−9.18**. The pre-arm headroom gate refuses arming while headroom ≤ 0. Do not disable it.
2. **Account RECONCILED.** Durable reconciliation must show no UNCERTAIN order and no foreign or unreconciled exposure, and the previous campaign's settlement must be audited.
3. **Full suite: no new failures** against the 43-id baseline: `analysis/l5/btc5m/accum_ctrl/REGRESSION_BASELINE_e8fe8226.txt` (29 failed and 14 errors, branch `dev/l5-btc5m-accum-controller`). bd3bfbe9's own run gave the same 43. The result on this release is in section 9.
4. **Explicit owner approval, in the owner's own words,** of the exact release SHA, the exact 24 windows (T0 and hard expiry) and the limits in section 4.

## 8. Deploy sequence (watchdog first; `analysis/l5/btc5m/deploy_sequencing/RUNBOOK.md`, from c7cfb94d)

1. Stage every variable change on the watchdog and on the lane with **skipDeploys**. Never restart both services from one save.
2. Redeploy **the watchdog only**.
3. Verify the watchdog. At least one `L5_WATCHDOG_SWEEP` after the redeploy must show `halt` null and `btc5m_hard_expiry` equal to the package's hard expiry. Otherwise **stop**.
4. Only then redeploy **the lane** at the release SHA.
5. Verify the lane:
   * `L5_BTC5M_STORED_STATE` shows not latched;
   * `L5_BTC5M_PREARM_WATCHDOG` shows `ARM_OK`;
   * `L5_BTC5M_ARM` shows ok;
   * `L5_BTC5M_PERSISTENT_START` appears;
   * `L5_BTC5M_EFFECTIVE_CONFIG` matches section 3;
   * `profit_abc_arm` appears on the STEP lines.

   On `REFUSE`, go back to step 3. On any other `NOT_ARMED`, investigate before doing anything else.
6. Do not redeploy the watchdog while the lane is armed.

## 9. Validation status of the release

* **Targeted tests:**
  * `tests/test_l5_btc5m_profit_abc.py` (determinism, per-arm behaviour, flag-off parity, arm A equals unset, restart recovery, arm on every STEP, UPSIDE_SPEND refused in code in every arm);
  * the package tests in `tests/test_l5_btc5m_profit_lock_package.py`;
  * the existing profit-lock, accumulation, steplog and FCV suites.
* **Full suite on the release:** see the results block appended below.

## 10. Measurement (settlement-only labels)

* **Per window and per arm:**
  * settled net, split into matched and residual;
  * fees counted once;
  * rewards and rebates kept separate, counted only when credited.
* **Arm C:** the `profit_accum` trace and the floor change per fill.
* **Arms B/C:** `profit_lock` refusals.
* The maker/taker mix, cancels and refusals.
* A venue settlement audit (`VENUE_SETTLEMENT_PX`).
* The offline expectation is that no arm is distinguishable from A (RESULT.md §5, ATTRIBUTION_C.md). This package measures that on our own account. It is not evidence of profitability, and it does not establish an accumulation rule.

## Results: full suite on the release code

* **Run:** one full run of `python -m pytest -q -rfE tests --basetemp=<unique> -o tmp_path_retention_policy=none`, in a worktree with `data/`, on 266cae35e. That commit's `src/`, `scripts/`, `tests/` and `deploy/` are identical to the release SHA fcd52313046a13c622b013c69ce99b22c08851df, which differs from it only by the rebase onto two commits: 9a59bfcd0 (evidence hashing under `analysis/`) and d29b579f9. d29b579f9 adds a standalone checker, `scripts/check_no_raw_ids.py`, its test `tests/test_no_raw_order_ids.py`, a CI step and a doc; it changes no lane code. On the release SHA, that test plus the profit, steplog, FCV, execution and runner suites: 419 passed.
* **Result:** 26432 passed, 29 failed, 14 errors, 34 skipped, 1 xfailed.
* **Failure set:** the 43 failing and erroring ids are **exactly** the 43-id baseline (REGRESSION_BASELINE_e8fe8226.txt). No new failures, and none fixed.
* **Gate 3: satisfied.**
