# R2: lock-preserve, verification and authorization package (2026-12-05)

**Status:** prepared and verified. Not deployed and not armed. Every live step in the authorization request needs your explicit yes.

**Candidate:** `de35c980902ceab1804f52becaab9e1170db0eb8`, three commits on the deployed `7468d1866`:
1. `6743a6acf`: opt-in lock-preserving trajectory floor. Default OFF. 13 tests.
2. `600c21d76`: the lock-protection result goes into the step report (observability only), plus 7 R2 invariant tests.
3. `de35c9809`: the cancel race is named in the STEP log (observability only), plus 1 test.

Durable copies (the worktree is ephemeral):
- `reports/evidence/r2_20261205/r2_candidate_de35c9809.bundle`. A git bundle with the exact SHA; `git fetch <bundle> local/l5-btc5m-r2-lock-preserve`.
- `r2_candidate_7468d1866..de35c9809.patch`.

**One strategy change:** `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES`. Everything else is R1. The lock-and-grow A/B candidate (`3e261e46e`) and profit-funded accumulation are **not** in R2.

## 1. Regression and baseline parity

| Check | Result |
|---|---|
| `pytest tests/ -k "btc5m or preflight or watchdog"`, deployed 7468d1866 | **3213 passed, 0 failed** |
| Same selection, candidate de35c9809 (run alone) | **3234 passed, 0 failed**: 3213 + 13 + 7 + 1 new |
| Golden OFF parity: real executor, production straddle, 12 seeds × {no dip, $0.02 dip}, random full and partial fills, switch unset | **1392/1392 step reports identical** apart from the added `sizing_eval.unified_lock` field. **526/526 orders sent identical.** |
| Switch ON with no dip | Inert (test): every decision identical to OFF. |

Note: one earlier run of both suites in parallel showed 8 timing failures in `test_l5_btc5m_runner_scenarios.py`. That file passes 80/80 on its own, with and without the change, and the solo full run is clean.

## 2. The lock-preserve switch, reviewed

`trajectory_floor` (controller) is the only decision change:

```python
if (w >= 0 and params.straddle_trajectory_lock_preserve is True
        and (inv[UP][0] > 0 or inv[DOWN][0] > 0)):
    return w                      # was: w - dip
```

- **Env:** on only for the exact spelling `YES`; anything else is off. It is read once, into `Params`.
- **Where the floor binds:**
  - `trajectory_quantity` sizes every `TRAJECTORY_ADD` leg so that the worst outcome at every fill state of resting + new orders stays ≥ floor.
  - `_lock_protect` holds every resting order, new place and pending cancel to the same floor at every fill state. It cancels or withholds anything that could breach.
- **Unchanged paths:**
  - `WIN_WIN` sizing: already never lowers the worst case.
  - The first dip from flat: there is no inventory, so the live rule applies.
  - Recovery: it can only trigger at mark ≤ −$0.01, which a locked position (both outcomes > 0) never reaches. The trigger is a fixed parameter, not an env.
- **One path is outside the protection:** the late-favourite strategy appends its orders after `_lock_protect`. It is off unless `L5_LATE_FAVORITE` is exactly `YES`.
  - It never acted in R1: 0 of 1206 STEP decisions, and none in any recorded live window.
  - The lane defines the variable, but its value is redacted to this session. **R2 pre-arm check:** `L5_LATE_FAVORITE` must not be `YES`. If it is, O6 would catch any breach it caused.

## 3. Protection across outstanding orders, partial fills, cancel races and restart

| Case | How it is protected | Evidence |
|---|---|---|
| **Outstanding orders on both sides** | Every resting order, new place and pending cancel is checked jointly at all 2^n fill states. Above 8 orders the check fails closed: nothing is sized and everything is cancelled. | Existing vertex tests, and the R2 executor property test |
| **Partial fills** | Outcomes are linear in each order's filled fraction, so the worst partial fill is a vertex. A partially filled order keeps its remaining quantity in the set. | 40-seed property test with 25/50/75% partials |
| **Cancel race** | A cancel in flight stays in the vertex set. If it alone could breach the lock, `pending_risk` is set and every other order is cancelled or withheld. A fill found by a cancel's re-read makes the executor refuse that step's places (`DECISION_STALE_FILL_DURING_CANCEL`). | Controller tests (pending_risk stops everything; held to the current lock, not lock − dip), and venue `fill_on_cancel` races in the property test |
| **Restart, ledger kept** | The ledger is on the `/state` volume. An order whose submit outcome is unknown at restart becomes UNCERTAIN and is counted as resting, which is conservative. | Property test restarts the executor mid-window (p = 0.05 per step) |
| **Restart, ledger lost** | Venue orders the lane does not own are unmanaged. The independent `l5-halt-watchdog` latches `UNMANAGED_RESTING_ORDER`, cancels them and holds the halt. | Existing watchdog suite (part of the 3234) |

**R2 executor property test** (`tests/test_l5_btc5m_r2_lock_preserve_invariants.py`). It drives the production straddle with the $0.02 dip through the real executor, with full and partial fills, cancel races and restarts:

| 40 synthetic windows each | Preserve | Preserve + maker recovery | Live rule (control) |
|---|---|---|---|
| Windows that locked | 40 | 38 | 40 |
| …still locked at the end | **40** | **38** | 33 |
| Locked steps | 2136 | 2027 | 1437 |
| Certified fills that lowered a lock (O6) | **0** | **0** | 346 |
| Any fill that lowered a lock (incl. races) | 0 | 0 | 426 |

These windows are synthetic, a mechanism test only. They say nothing about P&L.

## 4. O6: cannot miss a real breach, cannot blame a pre-lock order

**Definition** (`scripts/l5_btc5m_eval/o6_check.py`, from the STEP log alone):
- Take a locked step k: guarantee f_k > 0, certified floor tf_k = f_k under preserve.
- Let W_k be the orders the step left working: resting and not cancel-sent, its own places included.
- **O6 VIOLATION** = min outcome of (inventory at k + fills of W_k before step k+1) < tf_k. That is a controller bug: **disarm**.

What is *not* O6. Each is reported as leakage with its cause, and none can stand in for a real breach:
- **CANCEL_RACE:** a fill found by a cancel's re-read, now logged as `cancel_fills`. It happened after the step decided.
- **PENDING_CANCEL:** a fill of an order whose cancel was sent earlier.
- **Fills before the first locked step:** nothing was certified yet.
- **UNMANAGED:** an order this lane never placed. This is the watchdog's stop.

A **pre-lock order** is checked only if a locked step chose to leave it working; that is the controller vouching for it. If it filled before that step, or after the step cancelled it, it is never O6.

**Why the check is exact:**
- With the R2 log, the floors are the controller's own logged values, fees included.
- The UP − DOWN difference is fee-free, so both outcomes are recovered exactly.
- Excluding uncertified fills can never create a trigger, because any subset of certified fills is itself a vertex.
- It can never hide one, because the certified subset alone must hold.

**Validation:**

| Test | Result |
|---|---|
| Unit tests on synthetic sequences (`scripts/l5_btc5m_eval/test_o6_check.py`): certified breach, pre-lock fill before lock, pre-lock order left working, pre-lock order cancelled at lock, cancel race (new field and stale-decision fallback), unmanaged fill, partial fills interval by interval, live vs preserve floor, logged floors | **10/10** |
| R1 logs, floor = the live rule actually running (lock − $0.02) | **0 violations in 302 locked intervals**: no false trigger |
| R1 logs, floor = what preserve would certify (lock) | **79 intervals in 22 windows**: exactly the lock-spending fills R2 removes, so the check detects them |

## 5. Protections preserved

`scripts/l5_btc5m_eval/ab_campaign_set.py <start>Z out.json --r2` builds the set from R1's applied set and prints its own check:
- `added keys: ['L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE']`
- `values changed beyond time/id/arm markers: []`
- `self_closing: SELF_CLOSING`

The example is `reports/evidence/r2_20261205/r2_set_example_20261205-1600z.json`.

| Limit | R1 | R2 |
|---|---|---|
| Side / unmatched / window loss | $0.30 / $0.10 / $0.20 | same |
| Aggregate and per-market exposure (envelope, approval) | $0.55 | same |
| Daily loss (envelope, approval) | $0.60 | same |
| Campaign loss halt / probe campaign loss / ceiling allowance | $0.60 | same |
| Windows | 24 | 24 |
| Completion and trajectory pair cost / dip | 0.96 / $0.02 | same |
| Taker completion | ≤ $0.10, margin 0.01, slippage 1 tick | same |
| Recovery | MAKER, pair-cap exemption for recovery only | same |

Other protections, all unchanged:
- **Watchdog:** the deployment is unchanged.
- **Account risk service:** unchanged.
- **Self-disarm:** NOT_AFTER sends the lane to MONITOR.
- **Authorizing documents** all expire within 5 minutes of NOT_AFTER. The loss halt keeps its R1 +30 min, because it can only remove permission.

The close set is R1's plus clearing the new flag (`reports/evidence/r2_20261205/r2_close_set.json`). Safety does not depend on it: the lane self-closes.

## 6. Earliest feasible R2 campaign

After your authorization:
1. Push.
2. Railway build and deploy, disarmed (about 5 min).
3. Verify (about 10 min): config, `straddle_trajectory_lock_preserve` absent while unset, `can_submit:false`, `L5_LATE_FAVORITE` not `YES`.
4. Apply the set.
5. Arm at the next 5-minute boundary.

**Earliest start:** the first 5-minute boundary at least 30 minutes after authorization. Example: authorized by 15:30Z → start **16:00Z**, 24 windows to 17:55Z, NOT_AFTER 18:00Z. The builder takes any start.

**Pre-registered (frozen now; mechanical criteria decide, P&L sign does not, σ ≈ $0.10 over 24 windows):**

| | Criterion |
|---|---|
| O1–O5 | As R1: 0 violations |
| **O6 (hard stop)** | `o6_check.py` on the R2 STEP log reports any violation → disarm. Leakage is reported, not a stop. |
| Lock retention | Locked windows ending negative ≤ windows with CANCEL_RACE / PENDING_CANCEL / late-fill leakage. R1 had 13/22. |
| Capital | Filled notional per window well below R1's $0.198. Replay ≈ $0.08. |
| Report | Never-locked count and loss; lock-size distribution; residual and matched per window; realized cash-confirmed P&L vs R1 and vs replay (+$0.024 on R1's windows). |

What R2 cannot show:
- whether accumulation after a lock can be made profitable (§8);
- profitability itself. 24 windows is exploratory, and replay of R1 says +$0.024 ± ~$0.10.

## 7. Authorization request (each item separate)

1. **Push `de35c9809`** to the lane's deployed source branch `release/l5-btc5m-recovery-rc5`, a fast-forward from 7468d1866, or to a new branch you name. This session may push only to its own branch, so this needs your grant.
   - Correction: the lane deploys from `release/l5-btc5m-recovery-rc5`, as verified on Railway today. The earlier package named a different branch.
2. **Deploy disarmed** to `l5-btc5m-live` and verify as in §6. Rollback: redeploy `a74d9a66` (7468d1866).
3. **Arm the 24-window R2** at a start you choose, with the `--r2` set. The arm-time markers are filled at arming: nonce, lifetime anchor, issue time.
4. *(Optional)* Pin `pmus-ws-evidence-recorder` to BTC5m for the campaign window, then restore it.

## 8. Subsequent development (not in R2, nothing activated)

**Profit-funded accumulation:**
- **Rule studied:** P = max(M, w − s) instead of the fixed dip. Report: `reports/l5_btc5m_profit_funded_accumulation_20261205.md`.
- **Replay, 107 windows:** no surplus definition beats strict preserve in any split. The leg's own EV after the measured 30 s adverse-selection haircut is +0.15¢/contract, so s ≈ 0.
- **Locks are smaller than one leg:** first lock median $0.0028 vs a median $0.0171 per lock-lowering leg. Only 7/88 locked windows ever peak above M + one leg.
- **The lever is first-lock size, not spending the lock.**
- **Design kept for later:** default-off, per-order allowance e_o = (mid − price − fee − h)⁺. Its gate needs R2's lock-size data first.

**Sports:** whole-position floor protection and accumulation (phase 2) is running in parallel, and its results will be added to `reports/l5_sports_winwin_transfer_20261205.md`. Phase 1 found:
- the sports controller already has the payoff math;
- its `KEEP=0.5` admission is the same "spend half the lock" allowance R1 just disproved;
- `PMUS_L5_PAYOFF_KEEP=1` is the config-only lock-preserve equivalent.

## Reproduce

```
git fetch reports/evidence/r2_20261205/r2_candidate_de35c9809.bundle local/l5-btc5m-r2-lock-preserve
git worktree add /tmp/r2 FETCH_HEAD && cd /tmp/r2
python3 -m pytest -q tests/ -k "btc5m or preflight or watchdog"
python3 scripts/l5_btc5m_eval/o6_check.py <R2 log export> --floor logged   # from the research branch
```
