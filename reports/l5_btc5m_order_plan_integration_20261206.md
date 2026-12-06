# BTC5m whole-order-plan evaluator: integration, parity, causal execution model and held-out test (6 Dec 2026)

**Status.** Research only.
- No Railway access, order, deploy, arming, capital change, PR or release-branch push.
- The integration branch `l5-order-plan-integration` (worktree `/home/user/wt-oplan2`) is **not pushed**. It ships as
  a bundle and a patch.
- **Every P&L below is SIMULATED** (hftbacktest/CLS replay on PMData books that hold none of our orders), unless it is
  marked SETTLED (our venue-confirmed live fills, priced at the settled outcome). Nothing is realized.

**Verdict.**
- The ChatGPT evaluator commits are integrated and reviewed; 2 defects were fixed. Parity holds.
- The plan selector built on them **FAILS** the pre-registered held-out test. It is worse than the current controller
  and worse than a same-volume random control.
- Nothing is implemented in the controller. **No live authorization package is prepared.**

## 1. Integration and review

**Branch.** `l5-order-plan-integration` starts from **8f2cbe6f6**, the deployed BTC5m SHA.
- It holds `ee62b4f79 35e652c45 b02d96f0c 493cd711b 6764355f7 f1e3f1ec4 24725179f a46ed072f`, cherry-picked in
  order with no conflicts; the tree equals `a46ed072f`. On top sits review fix **512dba11f**.

**Overlap with our fixes.** `ee62b4f79` and `35e652c45` are content-identical to our split-inventory fix
`6c7157c0c` and `be0bab36b` (`l5-btc5m-next` → `opening-plan` / `completion-gate`).
- The rest merges onto `be0bab36b` conflict-free with merge-base `fa045a309`.
- After that merge, 65 tests pass: action value, order plan and STEP_LOG_EVAL.

**Confirmed correct in review:**
- The candidate fee is included in the stressed price and in the side cap.
- Average-cost unmatched, C·max(0, Q−O)/Q, is monotone. Its stress case is "all own buys fill, no opposite buy
  fills". Tests brute-force partial fills on 100 random states.
- The partial-fill floor equals the per-order adverse endpoint; a brute-force test confirms it.
- Decimal inputs go through `D(str(x))`, and non-finite values are rejected.
- Maker lock growth is now possible: worst-if-filled is compared with the unconditional floor.
- An IOC miss is now in the floor.

| # | Defect | Resolution (512dba11f; 4 regression tests that fail before the fix and pass after) |
|---|---|---|
| D1 | `evaluate_plan` blocked **every** addition once a measure was already over its cap. Example: a DOWN completion was blocked by an existing UP unmatched exposure that it does not change. The loss cap and lock floor behaved the same way. | A cap now blocks only additions that worsen that measure and leave it over the cap (action_value's convention). It also reports `worst_unmatched_before`. |
| D2 | REDUCE worst / lock_growing ignored working buys, which could overstate the floor. | REDUCE now uses `worst_over_fills` with `min(…, w0)` and reports `worst_if_filled`. |
| D3 (flag) | The STEP_LOG_EVAL compact schema (`l5-btc5m-next` runner) logs `worst_after` but not `worst_if_filled`. | Reporting gap. Add the field before reading lock growth from logs. |
| D4 (note) | Scenario weights must sum to exactly 1 in Decimal. TAKER EV still assumes P(fill) = 1. | The adapter builds exact weights. Documented. |

**Downstream use of lock_growing.** No consumer treats lock_growing as realized or guaranteed profit.
- The executor copies it into the STEP report; the runner compacts it.
- `action_eval_replay.py` uses it only as a step count.
- `campaign_monitor` compares only best and best_guarantee.
- Base 8f2cbe6f6 could flag only TAKERs as lock-growing, with the IOC no-fill branch omitted: 50 of 1,264 tape steps.
  Maker lock growth never appeared: 0 of 8,250 executor steps.

## 2. Parity and regression

Evidence: `exec_parity_out.txt`, `parity_decide_out.txt`, `full_suites.txt`.

| Check | Result |
|---|---|
| Executor, evaluator off: base vs base re-run, vs tip, vs tip with `shadow` (wrong case) | 8,250 steps, **0 differing**. Covers submissions, cancels and the full report. |
| Executor with `L5_BTC5M_ACTION_EVAL=SHADOW`, base vs tip | Orders, cancels and the report minus action_eval: **0 differing**. `best` is identical on all 8,250 steps. lock_growing is non-null on 0 base steps and 1,198 tip steps. |
| decide() on 30 PMData windows (hbt RA/OBS, 1,264 calls), action_eval off and on | Orders and evaluation (minus action_eval) differ on 0 calls. Per-window SIMULATED net is identical. Tip off vs on differs on 0 calls. |
| Tests | Targeted: 38 pass at the tip (15 at base). Full suite (`-n 2`): base 26 failed / 24,623 passed / 14 errors; tip 27 / 24,645 / 14. |

- The one tip-only failure is `wallet_ingestion_durability::…space_is_adequate`. It depends on free disk space
  (2.0 GB at the time) and **also fails on base in isolation**.
- All other failing and erroring IDs are identical. 23 new tests pass.

## 3. Causal execution model EXM1

Files: `exm1_fit_out.txt`, `exm1_model.json`.

**Model.**
- P1 = P(fill before the next STEP, 5.5 s). Rejects and cancels count as no fill.
- a = E[own mid 60 s after the fill (settlement value if the fill is after 290 s) − decision mid | fill].
- Cells: NEW/AGED × OPEN/EXTEND/COMPLETE × depth × time left × own price, shrunk toward parent cells.
- **Joint fills are conditionally independent given the settlement outcome**, with prior = mid. So a UP fill and a
  DOWN fill are negatively dependent, and each fill moves P(UP) by Bayes.
- Only pre-placement features are used.

**Fit.**
- Data: the 90 PMData windows (Nov 8–14) already used in earlier studies.
- Policy: the release controller, plus variants re-pricing 1–3 ticks deeper.
- Conservative execution: hbt RA/SLOW plus extra post-only rejects at p = 0.202, which raises hbt's 14.9% to live
  32.1%.
- Size: 8,064 snapshots, 1,665 fills.
- κ(role) comes from 74 live train windows; it does not change any decision.

**Held-out live calibration** (48 current-build windows not used in the fit; 95% window-clustered CIs):

| Role | n | First-STEP fill, obs / pred | Brier (base) | Fills | SETTLED won − mid given fill | Predicted a | obs − pred |
|---|---|---|---|---|---|---|---|
| OPEN | 144 | .396 / .429 | .239 (.239) | 60 | +.007 [−.087, +.097] | −.018 | +.025 [−.070, +.115] |
| EXTEND | 303 | .429 / .468 | .249 (.245) | 136 | +.053 [−.009, +.105] | −.018 | **+.071 [+.008, +.123]** |
| COMPLETE | 179 | .318 / .375 | .192 (.217) | 97 | **−.184 [−.270, −.095]** | −.053 | **−.131 [−.218, −.044]** |
| All | 626 | .390 / .432 (ECE .049) | .230 (.238) | 293 | −.035 [−.056, −.016] | −.030 | −.005 [−.026, +.014] |

- **Fill rate is over-predicted by about 4 pp.**
- **Adverse selection is right in aggregate but wrong by role.** Live COMPLETE fills are far more adverse than the
  tape implies, and EXTEND fills are less adverse.

**Joint OPEN pairs** (test, 64 pairs), observed vs predicted:

| Outcome | Observed (lifetime) | EXM1 joint (first STEP) |
|---|---|---|
| Both legs | .17 | .18 |
| UP only | .27 | .24 |
| DOWN only | .19 | .25 |
| Neither | .38 | .33 |

**Price-through vs surviving-level fills** (NEW fills, train tape):
- Edge on price-through fills is negative, e.g. EXTEND at the touch −4.4c vs +4.2c for fills where the level held.
- Price-through is 59% of NEW fills (818 of 1,375).

## 4. Plan selector in the replay loop: pre-registered held-out test

**Freeze.**
- `PREREG_order_plan_v1.md` and its sha256 file are in commit **3c3798a67**, pushed before any held-out download.
- Amendment A1, commit **b09462225**, changes the held-out SET only. It was pushed before any held-out simulation.
  - All 30 Nov 7 l2 files returned HTTP 410 (not charged).
  - They were replaced outcome-blind with 15 more Nov 15 windows and 15 never-used Nov 14 windows.
- `sha256sum -c` passes for both.

**Menu PS1.** It sits on top of the controller's output. Each STEP:
- Every controller post-only buy is set to KEEP, DEEPER_1/2/3 or DROP. This covers every role: open one or both
  sides, extend, complete, replenish, recovery.
- Resting buys with negative EV are cancelled.
- The choice maximizes expected net settled P&L. The plan is scored by `evaluate_plan` under the caps (side .30,
  total .40, unmatched .10, loss .20, lock floor). It always stays inside the controller's risk envelope.

**Arms.**
- **C**: the controller.
- **RAND**: PS1's per-window drop, shift and cancel rates applied at random, 10 seeds.
- Equal capital is compared as Δnet per $.

**Held-out data.**
- 60 never-used windows: 45 from Nov 15 (after every window used before) and 15 from Nov 14.
- All 60 have unambiguous INFERRED settlement.
- Downloads: 120. The ledger stands at 300 of 600; 300 stay reserved.
- Execution: hbt RA/SLOW with rejects raised to 32.1%.

| Arm | Net $/window | Matched $ | Residual $ | Fees $ | Capital $ | Net/$ | Fills/window | Lock floor reached / kept |
|---|---|---|---|---|---|---|---|---|
| C | −0.00057 | +0.248 | −0.259 | 0.024 | 10.99 | −0.31c | 7.63 | 16 / 16 |
| **PS1** | **−0.00386** | +0.466 | −0.639 | 0.058 | 5.20 | **−4.45c** | 3.32 | 19 / 19 |
| RAND | −0.00040 | +0.381 | −0.360 | 0.046 | 5.95 | −0.40c | 3.67 | 21 / 20.8 |

| Pass criterion | Result | Met |
|---|---|---|
| PS1 − C, net per window | −0.00329 [−0.00822, +0.00134] | ✗ |
| PS1 − RAND, net per window | −0.00346 [−0.00782, +0.00072] | ✗ |
| PS1 − C, net per $ (equal capital) | −4.14c [−10.5, +1.1] | ✗ |
| Guards: fills 3.32 vs 0.5 × 7.63; matched contracts 4.94 vs 0.5 × 10.91 | Both below | ✗ |

**Pass: NO.**

**Mechanism.**
- PS1 dropped 47% of the controller's buys and moved 37% three ticks deeper.
- Model EV was +$0.22 vs −$0.68 for the controller's orders. That is model value, not P&L.
- The deeper re-pricing raised matched P&L by +0.0036/window [+0.0006, +0.0065]. Residual lost more: −0.0063 [−0.0113,
  −0.0016]. The deep fills are mostly price-through, and the dropped completions left inventory unpaired.
- PS1 chose worse than random. On Nov 15 alone (descriptive), PS1 − RAND = −0.0054 [−0.0108, −0.0006].
- This is the §3 COMPLETE miscalibration acting out of sample.

**Secondary results (not deciding):**
- hbt RA/OBS without extra rejects: −0.0007 [−0.0058, +0.0043].
- CLS CAL: +0.0027 [−0.0005, +0.0056]. CLS is optimistic again.
- In-sample on the training windows (disclosed in the pre-registration): +0.0045 [−0.0002, +0.0102]. It failed there
  too.

**Window-level parity, C on tape vs live:**
- Capital: $0.183/window vs $0.174 live.
- Fills: 7.63/window vs 7.73 live.
- Net/$: −0.31c on tape vs −1.07c live SETTLED. The tape is optimistic.

## 5. Consequences and next actions

**Per the pre-registration:**
- Nothing is put behind a flag, and there is no live package.
- There is no re-tuning on these 60 windows and no further downloads for this hypothesis.

**Delivered.** The integrated, parity-verified evaluator: `l5-order-plan-integration.bundle` and `.patch`
(8f2cbe6f6..512dba11f).
- It is reporting-only; with `L5_BTC5M_ACTION_EVAL` unset it is byte-identical.
- To merge it onto `l5-btc5m-next`, use merge-base `fa045a309`. Fix D3 first.

**Actionable.**
- Adverse selection fitted on the tape does not transfer to our COMPLETE fills. The −13c gap is the largest measured
  error in the decision inputs.
- The next input should be per-role adverse selection measured on **our own** fills: overlay our orders on PMData (Nov
  21 data is free around Dec 13), or use the approved recorder capture.
- Freeze that input before using it. Do not reuse book-state edge cells.

**Untouched.** The deeper-opening calibration package (`l5_btc5m_opening_plan_live_package_20261206.md`,
`l5_btc5m_open_offset_measurement_probe_20261206.md`). Its review stays queued until sports settlement and a fresh risk
read.

## 6. Files

**Code** in `scripts/l5_btc5m_eval/order_plan2/`:
- `op_core.py`: EXM1, the Selector, the Rand control, the conservative-execution layer and the metrics.
- `exm.py`.
- `op_sim.py` (frozen) and `op_sim_run.py`. `op_sim_run.py` follows the same code path but tolerates a missing
  `reset()` in the secondary CLS branch. That is where run 1 crashed, after the primary result had printed. The
  re-run reproduces the primary result exactly.
- `op_manifest.py`, `op_manifest_a1.py`, `heldout_subsets.py`.
- `parity_decide.py`, `exec_parity_*`.
- `test_order_plan2.py`: 6 tests pass. They cover exact Bayes weights, EV additivity vs `evaluate_plan`, never adding
  risk, common random numbers, and the lock floor.

**Evidence** in `reports/evidence/btc5m_order_plan_20261206/`: the pre-registration, A1 and sha256 files, manifests,
`exm1_*`, `design_train*`, `heldout_result*`, subsets, parity output, full-suite results, the bundle and the patch.

**Ledger:** `pmdata_20261206/download_ledger.jsonl`, 300 rows with status 200.

**Reproduce** (R = an 8f2cbe6f6 checkout, T = `/home/user/wt-oplan2`):
- `exm.py --controller-root R`
- `op_sim_run.py --set heldout --manifest …/manifest_heldout_a1_all.json --controller-root R --oplan-root T --model …/exm1_model.json`
