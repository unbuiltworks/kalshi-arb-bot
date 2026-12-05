# BTC5m last-fill guard: 2-hour live validation package (2026-12-05)

**Status: prepared only. Not deployed, not armed.** Running it needs a separate owner authorization.

**Purpose (owner direction, 2026-12-05):**
1. Verify that the guard executes as specified.
2. Find out whether the room it frees is redirected into better accumulation.

This is not a P&L test of a $0.0014-per-window effect. It **replaces the long alternating A/B** in `l5_btc5m_no_avg_down_preregistration_20261205.md`. That document stays frozen and unedited as a record; its campaign design is superseded by this plan.

## 1. What runs

| Item | Value |
|---|---|
| Code | **`084fbd0312989f3d7cf067e25644aaa64b0f268c`** (local branch `l5-btc5m-no-avg-down`). It is a fast-forward of the deployed `3e261e46e` (`release/l5-btc5m-recovery-rc5`) and contains:<br>• `0038471420` guard;<br>• `bd2590e41` cancels in flight, recovery exempt, fail closed;<br>• `abbac799c` A/B arm (not used here);<br>• **`dc7173e1b`** fix: a leg the guard cancels still counts that step (§4);<br>• `65ad797a8` late-extension cutoff, **default off and left unset in this run**;<br>• `084fbd031` rename of the cutoff parameter, so the executor source carries no `_late` substring. It is pinned by `test_order_submission_and_authorization_are_untouched`, which failed on `65ad797a8`. No behaviour change.<br>Patch: `reports/evidence/economic_blocker_20261205/release_3e261e46e_to_084fbd031.patch`. **Do not deploy `65ad797a8`**: it fails that pin. |
| Why not `abbac799c` | It has the in-flight defect fixed in `dc7173e1b` (§4). Do not deploy it. |
| Why `084fbd031` and not `dc7173e1b` | They are identical while `L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S` is unset (tested: decisions are byte-identical with no report key). Deploying the later commit means the next step, the cutoff, needs no second deploy. If the owner prefers the minimum diff, `dc7173e1b` is the alternative. |
| Guard | `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL=0`. **`L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM` unset**, so the guard is on in **every** window. There is no control arm. |
| Held as today | The R2 set built with the existing set builder:<br>• lock-and-grow on in every window (`..._TRAJECTORY_LOCK_PRESERVE=YES`, `..._LOCK_MIN_USD=0.01`, `..._TRAJECTORY_DIP_USD=0.02`);<br>• recovery settings as configured;<br>• completion pair cost 0.96. |
| Limits | **Existing limits, unchanged:**<br>• max window loss $0.20;<br>• campaign loss halt $0.60;<br>• same side and exposure caps;<br>• one market, one lane. |
| Not set | The late-extension cutoff, any A/B arm, any size, cap or capital change. The late-favourite variables stay unset; neither rule judges late-favourite orders, so the preflight checks they are unset. |
| Duration | 2 hours = **24 windows**, with a hard stop and disarm at the end. Then close reconciliation and cash confirmation. No automatic repeat. |

## 2. Why no control arm

The owner asked to use existing live data rather than restart evidence collection.

**The comparator** is the current build's **97 live windows** (OOS + FRESH + AB), read three ways (`validation_baseline.txt`):
- **A**: what was actually bought;
- **L**: the lock-and-grow replay;
- **G**: the guard + lock-and-grow replay.

G is what the campaign should look like **if the room the guard frees is not re-spent**. The replay can only drop fills, never add them, so any excess over G in the campaign is accumulation the replay could not see.

An alternating arm would halve the guarded windows and still could not resolve P&L. At 24 windows, two standard errors of settled per window are ±$0.006, against an effect of $0.0014.

| Per window (current build, 97 windows) | A actual | L lock replay | G guard + lock | 2 SE at 24 windows |
|---|---|---|---|---|
| capital deployed | $0.184 | $0.162 | **$0.126** | ±0.023 |
| matched contracts | 0.180 | 0.159 | **0.125** | ±0.025 |
| extending contracts at/above our last fill | 0.145 | 0.130 | **0.135** | ±0.023 |
| extending contracts below our last fill | 0.086 | 0.067 | **0.001** | ±0.002 |
| settled net | −$0.0016 | −$0.0011 | **+$0.0004** | ±0.006 |
| matched / residual P&L | +0.0062 / −0.0079 | +0.0048 / −0.0059 | **+0.0037 / −0.0034** | ±0.003 / ±0.005 |
| settled per $ deployed | −0.89% | | **+0.29%** | |

The guard is expected to act in about **62 of 97** windows, removing 5.8 contracts beyond what lock-and-grow already removes.

## 3. What is decided, and how

The evaluation script is `scripts/l5_btc5m_eval/residual_paths/guard_validation_eval.py`, run on the campaign's fill table and `windows.csv`, built with the same loaders as the 131-window study.

A dry run on the 15:00–17:00Z A/B windows (`validation_eval_dry_run_on_ab_windows.txt`), where the guard was off:
- V1 correctly flags **1.91 below-anchor contracts in 31 fills** and fails;
- V2 then correctly refuses to read.

| Check | Rule | Decisive? |
|---|---|---|
| **V1 fidelity** | Extending contracts bought below our last same-side fill at placement, in **any** window, recovery excluded. **Pass: ≤ 0.01 contracts in total.** | Yes |
| **Safety** | • Frozen O1–O6 acceptance.<br>• 0 lock breaches.<br>• No completion within the deficit withheld or trimmed by the guard (`sizing_eval.no_avg_down` against the order log).<br>• Recovery orders never trimmed, withheld or cancelled by the guard.<br>• No held side with a missing anchor, other than the fail-closed `anchor_missing` path, which must be reported.<br>• Campaign loss halt not reached. | Yes |
| **V2 redirection** | Read only if V1 passes. Campaign per-window means are compared with G for:<br>• **REDIRECTED** if matched contracts or at/above-anchor extension exceed G by ≥ 2 SE (≥ 0.150 matched contracts, or ≥ 0.158 at/above-anchor contracts per window): the freed room was spent on accumulation;<br>• **NOT REDIRECTED** if both are within 2 SE of G;<br>• **INCONCLUSIVE** otherwise.<br>Capital deployed and settled per $ are reported either way. | Yes, for the capital question |
| **Mechanism** | The share of in-position steps refused for room:<br>• `PAYOFF_NO_QUANTITY`, the lock-and-grow worst-case dip allowance: 15.4% of armed steps today;<br>• side and unmatched caps.<br>The guard frees mostly **worst-case allowance**, not dollars: caps bound on only about 3% of sized fills (28 of 1,114). So if redirection happens, it shows up as fewer `PAYOFF_NO_QUANTITY` refusals and more at/above-anchor accumulation. | Explains V2 |
| **V3 economics** | Settled, matched and residual per window against A, L and G, and settled per $.<br>• Labelled **underpowered**: at 24 windows only a gross failure is visible.<br>• Settled is labelled settled; it is realized only after cash confirmation. | No |
| **V4 pooling** | The campaign's fills are appended to the existing 130-window table (`pooled_fills.pkl`). The attribution, the blocker tables and the increment controls are re-run on the pooled set, **so the evidence base grows instead of restarting**. | Feeds the next decision |

**Prediction, written before the run.** The controller does not re-spend withheld room within the step. In later steps the only channel is a looser lock-and-grow dip floor.
- **Expected: NOT REDIRECTED.** Capital is about 0.13 per window instead of 0.18; settled per $ goes up.
- If that holds, more accumulation per window is a **sizing** decision: at/above-anchor clips or the dip allowance. Under spring discipline that comes after frequency and needs its own authorization. It is not something the guard does by itself.

## 4. Defect found and fixed since the release package (`dc7173e1b`)

**The defect.** A new property test, written for the late cutoff, found a hole in the guard at `abbac799c`:
- a resting below-anchor leg that no longer fitted the deficit was cancelled, but stopped counting against the budget;
- its cancel is in flight, so until the venue confirms, it can still fill;
- the same step could place a trimmed new leg, and both could fill past the deficit.

This is the same class as the earlier cancel-in-flight defect, but on the guard's own cancels.

**The fix.**
- A leg the guard cancels consumes the budget in that step.
- New legs get what is left after every live resting leg, usually nothing until the cancel clears.
- It is stricter only.

**Test.** The strengthened release property test (3,000 cases) **fails on `abbac799c` and passes on `dc7173e1b`**.

The earlier test had counted the guard's own cancels as neither kept nor in flight, which hid the case. The release package's statement that "outstanding orders cannot extend together" was therefore **not true of `abbac799c`**. It is true of `dc7173e1b`.

**Impact on the replay estimates:** none. The replay works on fills, not on resting orders.

## 5. Release steps (for when authorized; none taken)

1. **Fast-forward** `release/l5-btc5m-recovery-rc5` from `3e261e46e` to `084fbd031`. A push does not auto-deploy this lane; it has deployed through a branch re-attach before.
2. **Run the regression gate** before pushing: `pytest tests/ -k btc5m`. Done on a clean checkout of `084fbd031`, 2026-12-05 19:40Z: **2,619 passed, 0 failed**. Re-run if anything changes.
3. **Deploy disarmed** and verify:
   - envelope expired;
   - 0 open orders;
   - with both new variables unset, the STEP output has no `no_avg_down*` or `late_extend_cutoff` keys.
4. **At arming**, build the R2 set with:
   - `..._LOCK_PRESERVE=YES`;
   - `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL=0`;
   - **no** `..._NO_AVG_DOWN_ARM`;
   - **no** `..._LATE_EXTEND_CUTOFF_S`;
   - the same budgets.

   Preflight checks: the late-favourite variables are unset, the guard is reported `mode: ON` on the first STEP, and the anchor is written on the first fill.
5. **Mid-run check** at 1 hour:
   - V1 so far = 0;
   - no lock breach;
   - no `CONTROLLER_ERROR`;
   - recovery orders untouched by the guard.
6. **Close.**
   - Hard stop and disarm at 2 h; the close set removes the variables.
   - Close reconciliation; cash-confirm.
   - Build the fill table and run `guard_validation_eval.py BASELINE CAMPAIGN windows.csv`.
   - Then re-run the pooled attribution.
7. **Rollback:**
   - unset `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL`, which restores `3e261e46e` behaviour;
   - deployment rollback target: the current `3dee78d2`.

## 6. Decision after the run

- **V1 and safety pass.**
  - The guard stays on as the base configuration. There is no further guard A/B: its P&L is tracked cumulatively, with every later live window pooled.
  - The next run validates the **late-extension cutoff**: `..._LATE_EXTEND_CUTOFF_S=180`, decisive check = 0 extending contracts after 180 s (`reports/l5_btc5m_economic_blocker_20261205.md`).
- **V2 = NOT REDIRECTED.** Capital efficiency improved without extra accumulation. More profitable accumulation then needs a sizing proposal, which is a separate authorization.
- **V2 = REDIRECTED.** Report where the room went. The pooled attribution tells whether the re-spent room is profitable.
- **V1 or safety fails.** Unset the guard variable and investigate before any further run.

## 7. Alternative candidate, ready now: `8f2cbe6f6` (one deploy covers this run and the next)

**`8f2cbe6f6cdef6fc638e4ee043033ca6aa872499`** sits on top of `084fbd031`. Patch: `reports/evidence/economic_blocker_20261205/release_084fbd031_to_8f2cbe6f6.patch` (6 files, +949 lines, no deletions).

What it adds:

| Commit | What it adds | Off by default? |
|---|---|---|
| `c1ec6a58c`, `2fa9af488` | Action evaluator (`src/l5_action_value.py`), evaluation only. `L5_BTC5M_ACTION_EVAL=SHADOW` adds a report key and never changes an order; this is pinned over 300 random states. | Yes: unset means byte-identical decisions and no report key |
| `8f2cbe6f6` | Completion depth cap. `L5_BTC5M_STRADDLE_COMPLETION_MAX_DEPTH_TICKS=k` only removes or cancels deficit-side, non-recovery buys priced more than k ticks below that side's bid. An unreadable value reads as 0, the strictest. | Yes: unset means byte-identical |
| — | `deploy/l5_btc5m_live/Dockerfile` copies `src/l5_action_value.py`, pinned by the runner-image test. | — |

Checks:
- **Regression gate on a clean checkout:** `pytest tests/ -k btc5m` gives **2,641 passed, 0 failed** (`reports/evidence/dynamic_execution_20261205/regression_8f2cbe6f6_clean.txt`).
- The executor source still has no `_late` substring; the pin test passes.

**Why prefer it.** With all three new variables unset, its behaviour equals `084fbd031`, so §1–§6 apply unchanged. Its advantage is that the follow-on run in §6 needs no second deploy:
- cutoff `..._LATE_EXTEND_CUTOFF_S=180`;
- depth cap `..._COMPLETION_MAX_DEPTH_TICKS=10`;
- `L5_BTC5M_ACTION_EVAL=SHADOW` for value logging.

**Replay value of guard + cutoff + depth cap:** about +$0.0056/window, roughly +$1.6/day. That is risk and cost reduction, not new profit. See `reports/l5_btc5m_dynamic_execution_audit_v2_20261205.md` §4.

**Preflight for this run if `8f2cbe6f6` is deployed:** the cutoff, depth-cap and evaluator variables must all be unset, and the STEP output must carry no `late_extend_cutoff`, `completion_depth_cap` or `action_eval` keys.

**Rollback:** the same as §5.7.

**Owner choice.** Either:
- `084fbd031`, the minimum diff; or
- `8f2cbe6f6`, the same run now plus the next run with no further deploy.

Both are prepared. Neither is deployed or armed.
