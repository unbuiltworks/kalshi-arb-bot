# BTC5m release 8f2cbe6f6: disarmed deployment authorization (5 Dec 2026)

**Status: PREPARED, NOT EXECUTED.** Nothing has been pushed to the release branch. Nothing has been deployed. No variable has been changed.

This document asks for two separate approvals:
- **Approval A**: a disarmed code deployment. It moves no money.
- **Approval B**: the first guard A/B campaign. It is money-moving. It is specified in §4 but is not requested until Approval A has been executed and verified.

## 1. Confirmations (checked 21:04Z)

| # | Item | Result | Evidence |
|---|---|---|---|
| 1 | Full SHA and release branch | `8f2cbe6f6cdef6fc638e4ee043033ca6aa872499` → `release/l5-btc5m-recovery-rc5`. The remote branch tip is `3e261e46e2806c2b688f108a8feff71d7b2f524e` (the deployed SHA, checked with `git ls-remote`). 8f2cbe6f6 is a strict fast-forward of it, adding 9 commits (listed below). | `release_3e261e46e_to_8f2cbe6f6.bundle` (verified; exact SHAs) and `.patch` |
| 2 | Clean regression | **2,641 passed, 0 failed** (`pytest tests/ -q -k "btc5m or action_value"`, 155.6 s). Run on a fresh clean checkout of 8f2cbe6f6 with no local edits. | `regression_fresh_checkout_8f2cbe6f6.txt` |
| 3 | Default-off parity | Tested on 12,000 random controller states. Every `decide()` output is **byte-identical** across these cases: deployed 3e261e46e R2 vs 8f2cbe6f6 R2 with the new variables unset; 8f2cbe6f6 unset vs new options explicitly OFF; and 084fbd031 vs 8f2cbe6f6, with the guard both off and on. | `parity_12000_states.txt`, `scripts/l5_btc5m_eval/release/` |
| 4 | Evaluator neutrality and cost | With `L5_BTC5M_ACTION_EVAL=SHADOW`, orders match the same config without the evaluator in **all 12,000 states**, both guard-on and guard-off. The only difference is the added `action_eval` report key. The evaluator produced output in 12,000 of 12,000 states, with 0 errors. `decide()` p99 rises from 0.37 to 6.84 ms (guard on) and from 0.25 to 9.51 ms (guard off), max 18.6 ms. Steps are about 5–7 s apart, so this is about 0.3% of a step. | `decide_timing.txt` |
| 5 | Safety limits and authorization gates unchanged | The executor diff contains only: four environment readers (the guard tolerance, the A/B arm, the cutoff, the depth cap) plus the evaluator switch; a read-only `last_fill_px()` helper; one ledger field (`leg["last_px"]`), written only when the guard tolerance is set; Params plumbing; and report keys. Unchanged: `_place`, authorization, envelope, campaign approval, caps, loss halts, ceiling allowance, reconciliation, settlement recovery and watchdog registry. The executor still contains no `_late` substring. A set-but-invalid value of any new option reads as its *strictest* setting, never as off. | `executor_diff_3e261e46e_to_8f2cbe6f6.diff` |
| 6 | Rollback target | Railway deployment `3dee78d2-5aea-4200-8c60-5b6d80e4b200` (SHA 3e261e46e, SUCCESS, `canRollback` true). Alternative: redeploy the branch at 3e261e46e. Only code changes, and the new variables are unset, so rolling back leaves no variable cleanup. | `list-deployments` |
| 7 | Current account risk room | Account heartbeat at 20:59:42Z: <br>• Equity-baseline room **$0.4571** (max drawdown $0.60, drawdown $0.1429). <br>• Portfolio drawdown room $6.12. <br>• Daily realized halt room $49.84 of $50. <br>• Exposure $0 of $3.00. <br>• `submission_gate.operator_halt` false; latch CLEAR. <br>• Lifetime basis reconciled and complete. <br>**The equity-baseline room ($0.457) is below the $0.60 campaign halt, so it binds first** (§4.3). | `account_heartbeat_2059z.json` |
| 8 | Watchdog health | `l5-halt-watchdog` (deployment c3720459) sweeps at 21:03:31, 21:03:51 and 21:04:12Z: <br>• `cancel_enabled` true; <br>• `open_orders` 0, `still_open` [], `overdue` []; <br>• all 3 registries OK, including `l5-btc5m-live:8090`; <br>• heartbeat `halt` false. | logs |
| 9 | Outstanding orders and settlements | `live_orders` 0. Unresolved accounting 0. Unresolved cost basis 0. The last `L5_BTC5M_SETTLEMENT_RECOVERY` (17:11:25Z) shows `left []` and `exposure_after_usd 0`. The lane at 21:04:10Z reports `RESIDENT_DISARMED`, `can_submit` false, ENVELOPE_EXPIRED, not latched, `stored_state` MONITOR. | logs |

Commits added on the release branch (3e261e46e..8f2cbe6f6), oldest first:
```
003847142 BTC5m: default-off no-averaging-down guard on extending buys
bd2590e41 BTC5m no-avg-down: count cancels in flight, exempt recovery, fail closed
abbac799c BTC5m no-avg-down: pre-registered per-window A/B arm (ALTERNATE)
dc7173e1b BTC5m no-avg-down: a leg the guard cancels still counts this step
65ad797a8 BTC5m: default-off late-extension cutoff (completion-only after C s)
084fbd031 BTC5m extend cutoff: rename to keep the executor free of "_late"
c1ec6a58c BTC5m: dynamic action evaluation (evaluation only, default off)
2fa9af488 Action evaluation: report value by source and risk separately; best guarantee
8f2cbe6f6 BTC5m: completion depth cap (default off)
```
Files: the Dockerfile (+1 line, COPY `src/l5_action_value.py`), `src/l5_action_value.py` (new, evaluation only), the controller, the executor, and 5 test files.

New options. All are **unset** in production. Unset means byte-identical behaviour.

| Variable | Unset | Set |
|---|---|---|
| `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL` | guard off | tolerance in [0, 0.10]; invalid reads as 0 (strictest) |
| `L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM` | guard on in every window, if the tolerance is set | exactly `ALTERNATE`: odd 5-minute windows are G (guard), even are C; an unparseable slug is C |
| `L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S` | off | seconds in [0, 300]; invalid reads as 0 (completion-only for the whole window) |
| `L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS` | off | integer in [0, 99]; invalid reads as 0 |
| `L5_BTC5M_ACTION_EVAL` | off | exactly `SHADOW`: report only, never changes an order |

Why this release instead of 084fbd031: it is the same code plus the evaluator and the depth cap, both default-off and parity-verified. Dynamic execution work can then go to a live A/B by changing variables only, without another redeploy.

## 2. Approval A: exact disarmed deployment steps

1. **Push** (needs approval): `git push origin 8f2cbe6f6cdef6fc638e4ee043033ca6aa872499:refs/heads/release/l5-btc5m-recovery-rc5`. This is a fast-forward. Never force-push. If the remote tip is no longer 3e261e46e, stop.
2. **Deploy** `l5-btc5m-live` (09271601…) from that branch. If Railway does not start a deployment for 8f2cbe6f6 on its own within 2 minutes, trigger one by re-attaching the same branch to the service, as for 3dee78d2.
3. **Variables:** change none. In particular, leave the five variables in §1 unset, keep `L5_BTC5M_LIVE` unset and keep `L5_SHADOW_ONLY=1`, `L5_SUBMIT_PAUSE=1`. Touch no other service.
4. **Verify within 10 minutes of the deployment reaching SUCCESS.** If any check fails, roll back.
   - The deployment is SUCCESS and its `commitHash` is 8f2cbe6f6cdef6fc638e4ee043033ca6aa872499.
   - There are no `ImportError` or `ModuleNotFoundError` lines (`l5_action_value`) and no tracebacks in the deploy logs.
   - `L5_BTC5M_RESIDENT_DISARMED` shows `can_submit` false, `latched` false and a reason that is a disarm reason.
   - The watchdog sweep lists `l5-btc5m-live.railway.internal:8090:OK`, with `open_orders` 0 and `still_open` [].
   - The account heartbeat shows `live_orders` 0, exposure $0, and unresolved accounting and cost basis both 0.
5. **Rollback:** use Railway rollback to `3dee78d2-5aea-4200-8c60-5b6d80e4b200`. No variable cleanup is needed.

Not part of Approval A: arming, any variable change, capital, taker permissions, or any other service.

## 3. What Approval A does not change

The live A/B lock-and-grow experiment code (`lock_grow_arm`), R2 sizing, the trajectory dip, recovery, taker-completion limits (max $0.10, fee floor 0.11), the persistent envelope, campaign approval, the campaign loss halt, the ceiling allowance, the account equity-baseline and drawdown gates, and the shared watchdog are all byte-identical at their current settings.

## 4. Approval B (later): the first guard A/B campaign, guard-only

This follows the frozen pre-registration `reports/l5_btc5m_no_avg_down_preregistration_20261205.md`. That file is not edited.

### 4.1 Arming set

Build it with the same builder as `reports/evidence/lockgrow_20261205/ab_set_20261205-1500z.json`. Use the same budgets and taker limits. The window list, nonce, issued time and expiry are filled at arming. The differences from that template:

| Variable | Value | Note |
|---|---|---|
| `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE` | `YES` | lock-and-grow on in **both** arms (pre-registration §1), instead of ALTERNATE |
| `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL` | `0` | the guard |
| `L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM` | `ALTERNATE` | odd windows G, even windows C. **This is the only behavioural difference between the arms.** |
| `L5_BTC5M_ACTION_EVAL` | `SHADOW` (optional) | records decisions in both arms; does not change orders (§1 row 4) |
| `L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S` | **unset** | not active in this campaign |
| `L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS` | **unset** | not active in this campaign |

These settings are unchanged from the template:
- dip 0.02, lock min 0.01;
- completed pair cost 0.96, completion pair cost 0.96;
- side $0.30, unmatched $0.10, window loss $0.20;
- recovery MAKER;
- taker completion YES with max $0.10, fee floor 0.11, min margin 0.01, slippage 1 tick;
- `L5_LATE_FAVORITE=OFF`;
- 24 windows (two hours), campaign loss halt $0.60, ceiling allowance $0.60;
- envelope and approval max aggregate exposure $0.55, max daily loss $0.60.

Close with `ab_close_set.json`, which disarms and sets `L5_SHADOW_ONLY=1` and `L5_SUBMIT_PAUSE=1`. Add `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL`, `..._NO_AVG_DOWN_ARM` and `L5_BTC5M_ACTION_EVAL` as `""` to the close set.

### 4.2 Measurement and stops

Measurement uses the frozen `scripts/l5_btc5m_eval/residual_paths/navd_ab_eval.py`:
- **H3 fidelity:** at most 0.01 contracts of averaging-down in G windows.
- **Safety:** O1–O6 pass, 0 lock breaches, completions unaffected, halt not reached.
- **H1:** G − C on settlement. Two hours gives 12 windows per arm, far below the 48 per arm needed before any harm look or the 1,100 needed for the final look. **This campaign can verify fidelity and safety only. It cannot show profit.**

P&L labels run settled → realized only when cash is confirmed.

The campaign stops at a hard stop and disarms at the end of the 24th window, or earlier on any halt, safety failure or H3 failure. It does not relaunch automatically.

### 4.3 Declared deviations from the frozen pre-registration

1. **Code is 8f2cbe6f6, not abbac799c.** abbac799c has a known in-flight cancel bug, fixed in dc7173e1b, and must not be deployed. The guard's decisions in 8f2cbe6f6 are identical to 084fbd031 across all 12,000 states.
2. **The evaluator records in both arms**, if the optional variable is set. It does not change orders.
3. **The binding loss gate is the account equity-baseline room**, $0.457 at 20:59Z. That is stricter than the frozen $0.60 campaign halt. The account gate blocks new risk once its room is exhausted, so realised campaign loss is capped near $0.46, not $0.60. The frozen $0.60 halt is kept as written. Lowering it requires the owner's consent. Raising the account room is a capital decision outside this request.

## 5. Owner approval lines

> **Approval A.** I approve pushing `8f2cbe6f6cdef6fc638e4ee043033ca6aa872499` as a fast-forward to `release/l5-btc5m-recovery-rc5` and deploying it **disarmed** to `l5-btc5m-live`, with no variable changes, the §2 verification, and rollback to `3dee78d2-5aea-4200-8c60-5b6d80e4b200` on any failed check.

> **Approval B** (separate, after A is verified). I approve one 24-window guard-only A/B campaign per §4.1, from window `<start>z`, with the evaluator `<SHADOW | unset>`, cutoff and depth cap unset, hard stop and disarm at the end of the 24th window, and no automatic relaunch.
