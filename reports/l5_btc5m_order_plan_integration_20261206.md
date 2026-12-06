# BTC5m whole-order-plan evaluator: integration, parity, causal execution model and held-out test (6 Dec 2026)

**Status.** Research only: no Railway access, order, deploy, arming, capital change, PR or release-branch push. The
integration branch `l5-order-plan-integration` (worktree `/home/user/wt-oplan2`) is **not pushed**; it ships as a
bundle + patch. **Every P&L is SIMULATED** (hftbacktest/CLS replay on PMData books holding none of our orders) unless
marked SETTLED (our venue-confirmed live fills at the settled outcome). Nothing is realized.

**Verdict.** The ChatGPT evaluator commits are integrated and reviewed (2 defects fixed); parity holds. The plan
selector built on them **FAILS** the pre-registered held-out test: worse than the current controller and than a
same-volume random control. Nothing is implemented in the controller; **no live authorization package is prepared.**

## 1. Integration and review

- **Branch** from **8f2cbe6f6** (deployed BTC5m SHA): `ee62b4f79 35e652c45 b02d96f0c 493cd711b 6764355f7 f1e3f1ec4
  24725179f a46ed072f` cherry-picked in order, no conflicts (tree = `a46ed072f`), plus review fix **512dba11f**.
- **Overlap.** `ee62b4f79`/`35e652c45` are content-identical to our split-inventory fix `6c7157c0c`/`be0bab36b`
  (`l5-btc5m-next` → opening-plan / completion-gate). The rest merges onto `be0bab36b` conflict-free with merge-base
  `fa045a309`; 65 tests pass there (action value, order plan, STEP_LOG_EVAL).
- **Confirmed correct:** candidate fee in the stressed price and side cap; average-cost unmatched C·max(0,Q−O)/Q is
  monotone, so "all own buys fill, no opposite" is its stress case (brute-forced, 100 random states); partial-fill
  floor = per-order adverse endpoint (brute-forced); Decimal via `D(str(x))`, non-finite rejected; maker lock growth
  now possible (worst-if-filled vs unconditional floor); IOC miss now in the floor.

| # | Defect | Resolution (512dba11f; 4 regression tests fail before, pass after) |
|---|---|---|
| D1 | `evaluate_plan` blocked **every** addition once a measure was already over its cap (e.g. a DOWN completion blocked by existing UP unmatched exposure it does not change; same for loss cap and lock floor). | A cap blocks only additions that worsen that measure and leave it over the cap (action_value's convention); reports `worst_unmatched_before`. |
| D2 | REDUCE worst/lock_growing ignored working buys (could overstate the floor). | Uses `worst_over_fills`, `min(…, w0)`; reports `worst_if_filled`. |
| D3 (flag) | STEP_LOG_EVAL compact schema (`l5-btc5m-next` runner) logs `worst_after`, not `worst_if_filled`. | Reporting gap; add the field before reading lock growth from logs. |
| D4 (note) | Scenario weights must sum to exactly 1 in Decimal; TAKER EV still assumes P(fill)=1. | Adapter builds exact weights; documented. |

**Downstream use of lock_growing:** none treats it as realized or guaranteed profit. The executor copies it into the
STEP report, the runner compacts it, `action_eval_replay.py` counts steps, `campaign_monitor` compares only
best/best_guarantee. Base 8f2cbe6f6 could flag only TAKERs (no-fill branch omitted; 50/1,264 tape steps); maker lock
growth never appeared (0/8,250 executor steps).

## 2. Parity and regression (`exec_parity_out.txt`, `parity_decide_out.txt`, `full_suites.txt`)

| Check | Result |
|---|---|
| Executor, evaluator off: base vs base re-run / tip / tip with `shadow` (wrong case) | 8,250 steps, **0 differing** (submissions, cancels, full report) |
| Executor, `L5_BTC5M_ACTION_EVAL=SHADOW`, base vs tip | orders, cancels, report minus action_eval: **0 differing**; `best` identical on all 8,250 steps; lock_growing non-null on 0 base vs 1,198 tip steps |
| decide() on 30 PMData windows (hbt RA/OBS, 1,264 calls), action_eval off and on | orders and evaluation (minus action_eval) 0 differing; per-window SIMULATED net identical; tip off vs on 0 differing |
| Tests | targeted 38 pass at tip (15 at base). Full suite `-n 2`: base 26 failed / 24,623 passed / 14 errors; tip 27 / 24,645 / 14 |

The one tip-only failure, `wallet_ingestion_durability::…space_is_adequate`, depends on free disk (2.0 GB) and **also
fails on base in isolation**. All other failing/erroring IDs are identical; 23 new tests pass.

## 3. Causal execution model EXM1 (`exm1_fit_out.txt`, `exm1_model.json`)

- **Model.** P1 = P(fill before the next STEP, 5.5 s), rejects and cancels = no fill. a = E[own mid 60 s after fill
  (settlement if after 290 s) − decision mid | fill]. Cells NEW/AGED × OPEN/EXTEND/COMPLETE × depth × time left ×
  own price, shrunk to parents. **Joint fills: conditionally independent given the settlement outcome**, prior = mid
  (UP and DOWN fills negatively dependent; each fill moves P(UP) by Bayes). Pre-placement features only.
- **Fit.** The 90 used PMData windows (Nov 8–14), release controller ± 1–3-tick re-pricing, conservative execution
  (hbt RA/SLOW + extra post-only rejects p = 0.202: hbt 14.9% → live 32.1%); 8,064 snapshots, 1,665 fills. κ(role)
  from 74 live train windows (decision-invariant).

**Held-out live calibration** (48 current-build windows not in the fit; 95% window-clustered CIs):

| Role | n | First-STEP fill obs / pred | Brier (base) | Fills | SETTLED won − mid \| fill | Pred a | obs − pred |
|---|---|---|---|---|---|---|---|
| OPEN | 144 | .396 / .429 | .239 (.239) | 60 | +.007 [−.087, +.097] | −.018 | +.025 [−.070, +.115] |
| EXTEND | 303 | .429 / .468 | .249 (.245) | 136 | +.053 [−.009, +.105] | −.018 | **+.071 [+.008, +.123]** |
| COMPLETE | 179 | .318 / .375 | .192 (.217) | 97 | **−.184 [−.270, −.095]** | −.053 | **−.131 [−.218, −.044]** |
| All | 626 | .390 / .432 (ECE .049) | .230 (.238) | 293 | −.035 [−.056, −.016] | −.030 | −.005 [−.026, +.014] |

- Fill rate over-predicted by ~4 pp. **Adverse selection right in aggregate, wrong by role**: live COMPLETE fills are
  far more adverse than the tape implies, EXTEND fills less.
- **Joint OPEN pairs** (test, 64), observed lifetime vs EXM1 first-STEP: both .17/.18, UP only .27/.24, DOWN only
  .19/.25, neither .38/.33.
- **Price-through vs surviving-level** (NEW fills, train tape): price-through edge is negative (EXTEND at touch −4.4c vs
  +4.2c where the level held); price-through = 59% of NEW fills (818/1,375).

## 4. Plan selector in the replay loop: pre-registered held-out test

- **Freeze.** `PREREG_order_plan_v1.md` + sha256 in **3c3798a67**, pushed before any held-out download. Amendment A1
  (**b09462225**, held-out SET only, pushed before any held-out simulation): all 30 Nov 7 l2 files returned HTTP 410
  (not charged), replaced outcome-blind by 15 more Nov 15 + 15 never-used Nov 14 windows. `sha256sum -c` passes.
- **Menu PS1** (on top of the controller's output, each STEP): every controller post-only buy (open one/both sides,
  extend, complete, replenish, recovery) → KEEP / DEEPER_1/2/3 / DROP; resting buys with negative EV cancelled; max
  expected net settled P&L; plan scored by `evaluate_plan` under the caps (side .30, total .40, unmatched .10, loss
  .20, lock floor); always inside the controller's risk envelope.
- **Arms.** C = controller; RAND = PS1's per-window drop/shift/cancel rates at random (10 seeds); equal capital = Δnet/$.
- **Data.** 60 never-used windows (45 Nov 15, after every used window; 15 Nov 14), all unambiguous INFERRED
  settlement; 120 downloads (ledger 300/600; 300 reserved). Execution hbt RA/SLOW + rejects to 32.1%.

| Arm | Net $/w | Matched $ | Residual $ | Fees $ | Capital $ | Net/$ | Fills/w | Lock floor reached/kept |
|---|---|---|---|---|---|---|---|---|
| C | −0.00057 | +0.248 | −0.259 | 0.024 | 10.99 | −0.31c | 7.63 | 16 / 16 |
| **PS1** | **−0.00386** | +0.466 | −0.639 | 0.058 | 5.20 | **−4.45c** | 3.32 | 19 / 19 |
| RAND | −0.00040 | +0.381 | −0.360 | 0.046 | 5.95 | −0.40c | 3.67 | 21 / 20.8 |

| Pass criterion | Result | Met |
|---|---|---|
| PS1 − C, net/window | −0.00329 [−0.00822, +0.00134] | ✗ |
| PS1 − RAND, net/window | −0.00346 [−0.00782, +0.00072] | ✗ |
| PS1 − C, net/$ (equal capital) | −4.14c [−10.5, +1.1] | ✗ |
| Guards: fills 3.32 vs 0.5×7.63; matched contracts 4.94 vs 0.5×10.91 | both below | ✗ |

**Pass: NO.**

- **Mechanism.** PS1 dropped 47% of controller buys and moved 37% three ticks deeper (model EV +$0.22 vs −$0.68 for
  the controller's orders: model value, not P&L). Matched P&L rose +0.0036/w [+0.0006, +0.0065] but residual lost
  −0.0063 [−0.0113, −0.0016]: deep fills are mostly price-through, dropped completions left inventory unpaired. PS1
  chose worse than random (Nov 15 alone, descriptive: PS1 − RAND −0.0054 [−0.0108, −0.0006]) — the §3 COMPLETE
  miscalibration acting out of sample.
- **Secondary (not deciding):** hbt RA/OBS without extra rejects −0.0007 [−0.0058, +0.0043]; CLS CAL +0.0027
  [−0.0005, +0.0056] (CLS optimistic again); in-sample on training windows (disclosed in prereg) +0.0045 [−0.0002,
  +0.0102] — failed there too.
- **Window-level parity, C on tape vs live:** capital $0.183/w vs $0.174; fills 7.63/w vs 7.73; net/$ −0.31c vs
  −1.07c SETTLED (tape optimistic).

## 5. Consequences and next actions

- Per the pre-registration: nothing behind a flag, no live package, no re-tuning on these 60 windows, no further
  downloads for this hypothesis.
- **Delivered:** integrated, parity-verified evaluator `l5-order-plan-integration.bundle`/`.patch`
  (8f2cbe6f6..512dba11f). Reporting-only; `L5_BTC5M_ACTION_EVAL` unset = byte-identical. Merge onto `l5-btc5m-next`
  with merge-base `fa045a309`; fix D3 first.
- **Actionable:** tape-fitted adverse selection does not transfer to our COMPLETE fills (−13c gap, the largest
  measured decision-input error). Next input: per-role adverse selection measured on **our own** fills (overlay our
  orders on PMData, Nov 21 free ≈ Dec 13, or the approved recorder capture), frozen before use. Do not reuse
  book-state edge cells.
- **Untouched:** the deeper-opening calibration package (`l5_btc5m_opening_plan_live_package_20261206.md`,
  `l5_btc5m_open_offset_measurement_probe_20261206.md`); its review stays queued until sports settlement and a fresh
  risk read.

## 6. Files

- **Code** `scripts/l5_btc5m_eval/order_plan2/`: `op_core.py` (EXM1, Selector, Rand, conservative layer, metrics),
  `exm.py`, `op_sim.py` (frozen), `op_sim_run.py` (same code path; tolerates a missing `reset()` in the secondary CLS
  branch where run 1 crashed after printing the primary result; the re-run reproduces it exactly), `op_manifest.py`,
  `op_manifest_a1.py`, `heldout_subsets.py`, `parity_decide.py`, `exec_parity_*`, `test_order_plan2.py` (6 pass: exact
  Bayes weights, EV additivity vs `evaluate_plan`, never adds risk, common random numbers, lock floor).
- **Evidence** `reports/evidence/btc5m_order_plan_20261206/`: prereg + A1 + sha256, manifests, `exm1_*`,
  `design_train*`, `heldout_result*`, subsets, parity, full suites, bundle, patch. Ledger
  `pmdata_20261206/download_ledger.jsonl` (300 status-200 rows).
- **Reproduce** (R = 8f2cbe6f6 checkout, T = `/home/user/wt-oplan2`): `exm.py --controller-root R`;
  `op_sim_run.py --set heldout --manifest …/manifest_heldout_a1_all.json --controller-root R --oplan-root T --model
  …/exm1_model.json`.
