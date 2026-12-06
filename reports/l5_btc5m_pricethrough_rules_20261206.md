# BTC5m price-through avoidance rules: pre-registered test on new PMData windows (6 Dec 2026)

**Scope.** Research and simulation only, under the owner instruction "Continue BTC5m development using PMData and
the improved queue simulator. No BTC5m live trading is authorized."
- Nothing was deployed, armed or ordered. No Railway change, no release branch, no PR.
- **Every P&L figure below is SIMULATED** (replay on PMData books that contain none of our orders). None of it is
  shadow, live, filled, settled or realized P&L.

**L5 fidelity.** This is a Phase-2 adaptation probe on the deployed controller (8f2cbe6f6). The rules only gate
the OPEN/EXTEND maker step on a book observable. COMPLETE legs and the completion taker are never touched, so the
L5 sequence OPEN → EXTEND → COMPLETE is unchanged. This is not generic arbitrage.

## 1. Verdict: negative. No rule passes and nothing is implemented.

- **Rules tested.** Three "deep-queue skip" rules (R1/R2/R3: skip a new OPEN/EXTEND buy when the own-touch size is
  ≥ 1000/500/300 contracts) were pre-registered before any test result. All three **fail every pre-registered
  P&L criterion** on 60 out-of-time windows (Nov 13–14) under the primary simulator.
- **Point estimates.** On hbt RiskAverse/OBS, every rule is slightly **negative** against the unchanged
  controller, and indistinguishable from removing the same share of placements at random.
- **Why it fails (post-hoc, §5).** Skipping the order does not change the fill mechanism. The controller
  re-places at the next STEP, and the price-through share of maker fills stays at about 0.6 (C 0.598, R1 0.592).
  The skip delays the extension. It does not select queue fills.
- **What follows from the pre-registration.** Step 4 (a default-off implementation off 8f2cbe6f6 and a disarmed
  package) is **not executed**. There is no re-tuning on the test set and no further downloads for this hypothesis.

## 2. Primary simulator and calibration (task item 1)

**Primary simulator.** hftbacktest 2.4.4 with RiskAverseQueueModel and observed latency (OBS: 0.174 s entry,
which is our median cancel→ack, and 0.05 s response), via `hbt_benchmark.run_hbt` unchanged.
- **Secondary:** CLS CAL and CLS HAZARD.
- **Robustness:** RA/FAST, RA/SLOW and POW3/OBS.
- **Calibration target:** our 155 live windows (lifelines attempt table). The PMData windows are not our windows,
  so the comparison is distributional. Evidence: `calib_{train,test}_out.txt`.

| | live (155 w) | hbt RA/OBS train (30 w) | hbt RA/OBS test (60 w) | RA/FAST test | RA/SLOW test |
|---|---|---|---|---|---|
| maker fills / window | 7.73 | 8.20 | 7.67 | 8.65 | 8.10 |
| resting attempts / window | 11.5 | 10.0 | 9.4 | 10.2 | 10.1 |
| fill fraction per resting attempt | 0.674 | 0.794 | 0.786 | 0.819 | 0.761 |
| post-only reject share | 0.321 | 0.093 | 0.099 | 0.035 | 0.139 |
| F(11 s) | KM 0.707 | 0.691 | 0.698 | 0.741 | 0.673 |

**Reading the calibration.**
- Fills per window match within ±0.5, and F(11 s) matches.
- hbt **under-predicts post-only rejects** (10% vs 32%) and over-predicts fill per resting order. Live rejects
  come from staler books and a longer place path than the cancel→ack latency. Treat hbt fill odds per order as
  optimistic. Fill volume per window is fine.

## 3. Pre-registration (task item 2)

**Freeze.** File `reports/evidence/btc5m_pricethrough_20261206/PREREG_pricethrough_v1.md`.
- Its sha256 manifest `PREREG_pricethrough_v1.sha256` covers the pre-registration, `rules.py`, `pt_core.py`,
  `pt_sim.py`, `pt_manifest.py`, `pt_live_check.py`, `pt_calib.py` and the test manifest.
- The freeze is commit **b9d1dc697**, pushed before any download or test computation. `sha256sum -c` passed at
  test time.

**Arms.**
- **C:** the controller unchanged.
- **R1/R2/R3:** C plus `DEEP_QUEUE_SKIP(Q)` with Q = 1000/500/300.
  - It drops a new post-only OPEN/EXTEND buy when the STEP book's own-touch size is ≥ Q.
  - Its inputs are the STEP book, inventory and t only.
- **RRk (same-volume random removal):** drops each eligible order with the per-window probability that equals
  Rk's own fire rate in that window. 20 seeds.
- **Equal-capital control:** a comparison of net per $ deployed.

**Statistics and pass rule.** Paired window-cluster bootstrap with 4,000 resamples and Bonferroni 98.33%
intervals. A rule passes only if all of these hold:
- Δnet/window vs C has a CI lower bound > 0;
- Δnet/window vs RR has a CI lower bound > 0;
- Δnet/$ vs C has a CI lower bound > 0;
- fills/window ≥ 0.5×C and matched contracts ≥ 0.5×C.

**Mechanism behind the rules (train tape).**
- With ≥ 1000 contracts ahead, consumed-first fills are 5%, so any fill is a price-through fill.
- Candidates dropped on train: thinning, thin-touch, own-heavy imbalance and price drift (14 candidates in
  `train_grid_out.txt`). They were null or negative.
- In-sample, the frozen rules did not pass either. R1 vs RR was +$0.0033/w [−0.0012, +0.0077] (disclosed in the
  pre-registration, §9).

## 4. Data and downloads (task item 3)

- **Train and tuning:** PMData Nov 8–12 only, 30 windows already on disk.
- **Test:** all Nov 13–14 windows, 60 in total.
  - 10 existing windows.
  - **50 new windows = 100 new downloads**, all status 200, chosen outcome-blind by `pt_manifest.py`: Nov 13–14
    catalog slugs not yet downloaded, ordered by descending sha256(slug), round-robin by date.
- **Ledger:** `reports/evidence/pmdata_20261206/download_ledger.jsonl` went from 80 to **180** status-200 rows.
  There were no 404/410 responses and no other non-200. The hard cap is respected.
  - 420 of the 600 free signup downloads remain, which covers the ≈300 reserved for overlays of our own windows.
- **Settlement:** INFERRED with `hbt_benchmark.infer_settlement`. All 60 test windows are unambiguous.

## 5. Results (test, 60 windows, SIMULATED)

The ± ranges below are 98.33% window-cluster CIs. Values are $ per window unless marked c/$.

**Arm totals, hbt RA/OBS:**

| arm | fire rate | net $ | matched-pair $ | residual $ | fees $ | matched ct | capital $ | net/$ | fills/w |
|---|---|---|---|---|---|---|---|---|---|
| C | | −0.145 | +0.095 | −0.230 | 0.011 | 10.45 | 10.60 | −1.37c | 7.67 |
| R1 (Q ≥ 1000) | 0.33 | −0.170 | +0.023 | −0.173 | 0.020 | 9.78 | 9.95 | −1.71c | 6.50 |
| R2 (Q ≥ 500) | 0.47 | −0.173 | −0.008 | −0.142 | 0.023 | 9.24 | 9.41 | −1.83c | 6.10 |
| R3 (Q ≥ 300) | 0.58 | −0.239 | +0.018 | −0.233 | 0.024 | 8.67 | 8.91 | −2.68c | 5.58 |
| RR1 / RR2 / RR3 | | −0.173 / −0.203 / −0.214 | | | | | | −1.73 / −2.12 / −2.27c | 6.74 / 6.23 / 6.08 |

**Differences against the controls, hbt RA/OBS:**

| rule | Δnet/w vs C | Δnet/w vs RR | Δnet/$ vs C | pass |
|---|---|---|---|---|
| R1 | −0.00042 [−0.00315, +0.00230] | +0.00005 [−0.00276, +0.00278] | −0.34c [−1.93, +1.30] | ✗ |
| R2 | −0.00046 [−0.00320, +0.00245] | +0.00051 [−0.00257, +0.00363] | −0.46c [−2.24, +1.35] | ✗ |
| R3 | −0.00156 [−0.00515, +0.00212] | −0.00042 [−0.00441, +0.00344] | −1.31c [−4.15, +1.11] | ✗ |

**What moves when a rule fires.**
- The guards pass for every rule.
- The rules move P&L from matched-pair to residual. R1 lowers matched-pair P&L by $0.0012/w and raises residual
  P&L by $0.0010/w.
- Fees roughly double, because more completion happens through the taker.

**Secondary simulators and robustness (reported only, not deciding).**
- **CLS CAL:** Δnet/w vs C is +0.0011 for R1, +0.0011 for R2 and +0.0007 for R3. Every CI includes 0.
- **CLS HAZARD:** +0.0015 for R1, +0.0008 for R2 and +0.0004 for R3. Every CI includes 0.
- **hbt RA/FAST, RA/SLOW and POW3/OBS:** every CI includes 0, and the signs are mixed. R1 under RA/SLOW is
  +0.0014 [−0.0012, +0.0040].
- **Reading.** The optimistic CLS models lean positive and the queue-aware primary simulator does not. That
  pattern matches the earlier finding that CLS CAL overstates maker edge.

**Supplementary check S1 (pre-registered and descriptive; our real settled fills, 155 windows; `s1_live_check_out.txt`).**
- Our actual OPEN/EXTEND maker fills placed when the own touch was ≥ 1000 marked out −2.28c/contract. Fills placed
  below 1000 marked out −0.14c/contract.
  - Difference: −2.14c, 95% CI [−9.6, +5.2].
- At ≥ 500 the difference is −4.19c [−11.3, +2.6]. At ≥ 300 it is −3.26c [−10.3, +3.5].
- The direction matches the mechanism, but the effect is not significant. It is also not a P&L of the rule: a
  skipped order is re-placed later (see the post-hoc diagnostic below).

**Post-hoc diagnostic (after the test; `posthoc_mechanism_out.txt`).** A maker fill is labelled "through" if the
own bid is below the fill price 0.5 s after the fill.

| arm | through share of maker fills | settlement markout, all maker fills | OPEN-fill markout |
|---|---|---|---|
| C | 0.598 | −1.05c/ct | −5.8c |
| R1 | 0.592 | +0.20c/ct | −7.8c |
| R2 | 0.596 | | |
| R3 | 0.556 | | |

- Maker per-contract markout improves under R1.
- But matched-pair P&L and taker fees move against it, so net does not improve. The book-level through share
  (about 0.6 by this definition) is lower than the 82% figure from virtual orders, which used a different
  definition.

## 6. Interpretation for the L5 program (evidence, not authorization)

- **A STEP-cadence book gate cannot avoid price-through fills.**
  - At our size the touch is effectively always "deep", and fills come about 1.1 s after placement (median).
  - The 5.5 s STEP snapshot carries no usable short-horizon direction. Microprice and OFI failed before, and
    thinning and drift failed here on train.
  - Delaying an EXTEND only moves it to a later through fill, and costs completion quality.
- **What remains plausible is untested here:**
  - a sub-second executor-side cancel on own-level depletion. It needs a book-event hook the runner does not have,
    and pulls changed nothing at STEP cadence on train.
  - pricing the adverse selection into the size of the EXTEND, not its timing.
- **Fill-model guidance stands.** Use hbt RA/OBS as the primary band. CLS CAL/HAZARD lean optimistic on maker edge.
  hbt under-predicts post-only rejects, so do not use it for per-order fill odds.
- **The direct overlay of our own orders is still the decisive next measurement:** Nov 21 becomes free around
  Dec 13, and Dec 3–5 around Dec 25–27.

## 7. Files and commits

- **Code** (`scripts/l5_btc5m_eval/pricethrough/`):
  - `pt_core.py`: the gate, features, metrics and bootstrap.
  - `rules.py`: the frozen rules plus the train candidates.
  - `pt_sim.py`: the arm runner.
  - `pt_calib.py`, `pt_manifest.py`, `pt_live_check.py`, `pt_explore.py` (train-only) and `pt_posthoc.py`.
  - `test_pt_core.py`: 8 tests pass. They cover off = identity, COMPLETE and taker legs never touched, skip-only,
    the RR rate, and the frozen thresholds.
- **Evidence** (`reports/evidence/btc5m_pricethrough_20261206/`):
  - the pre-registration and its sha256 manifest;
  - `manifest_test_20261113_14.json`;
  - `explore_train_virtual*`, `train_grid*`, `train_frozen*`, `calib_*`, `test_result{.json,_out.txt}`,
    `s1_live_check*` and `posthoc_mechanism*`.
- **Commits:**
  - b9d1dc697: pre-registration freeze;
  - the ledger commit: 100 downloads;
  - the results and report commit.
- **Reproduce** (from `scripts/l5_btc5m_eval/pricethrough`, with `R` = a checkout of 8f2cbe6f6):
  - `python3 -I pt_sim.py --set test --controller-root $R --json …/test_result.json`
  - `python3 -I pt_live_check.py`
  - `python3 -I pt_posthoc.py --controller-root $R`
