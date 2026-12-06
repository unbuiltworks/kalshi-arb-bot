# BTC5m price-through avoidance rules: pre-registered test on new PMData windows (6 Dec 2026)

**Scope.** Research/simulation only ("No BTC5m live trading is authorized"): nothing deployed, armed or ordered;
no Railway change, release branch or PR. **Every P&L figure is SIMULATED** (replay on PMData books that contain
none of our orders); none of it is shadow, live, filled, settled or realized.

**L5 fidelity.** Phase-2 adaptation probe on the deployed controller (8f2cbe6f6): the rules only gate the
OPEN/EXTEND maker step on a book observable; COMPLETE legs and the completion taker are never touched.

## 1. Verdict: negative. No rule passes and nothing is implemented.

- **Rules tested.** Three "deep-queue skip" rules (R1/R2/R3: skip a new OPEN/EXTEND buy when the own-touch size is
  ≥ 1000/500/300 contracts) were pre-registered before any test result. All three **fail every pre-registered
  P&L criterion** on 60 out-of-time windows (Nov 13–14) under the primary simulator.
- On hbt RiskAverse/OBS every rule is slightly **negative** vs the unchanged controller and indistinguishable from
  removing the same share of placements at random.
- **Why (post-hoc, §5):** the controller re-places at the next STEP and the price-through share of maker fills
  stays ≈0.6 (C 0.598, R1 0.592). The skip delays the extension; it does not select queue fills.
- Per the pre-registration, step 4 (default-off build off 8f2cbe6f6, disarmed package) is **not executed**; no
  re-tuning on test, no further downloads for this hypothesis.

## 2. Primary simulator and calibration (task item 1)

**Primary:** hftbacktest 2.4.4, RiskAverseQueueModel, OBS latency (0.174 s entry = our median cancel→ack, 0.05 s
response), `hbt_benchmark.run_hbt` unchanged. **Secondary:** CLS CAL, CLS HAZARD. **Robustness:** RA/FAST, RA/SLOW,
POW3/OBS. Calibration target: our 155 live windows (lifelines attempts); distributional, since PMData windows are
not ours (`calib_{train,test}_out.txt`).

| | live (155 w) | hbt RA/OBS train (30 w) | hbt RA/OBS test (60 w) | RA/FAST test | RA/SLOW test |
|---|---|---|---|---|---|
| maker fills / window | 7.73 | 8.20 | 7.67 | 8.65 | 8.10 |
| resting attempts / window | 11.5 | 10.0 | 9.4 | 10.2 | 10.1 |
| fill fraction per resting attempt | 0.674 | 0.794 | 0.786 | 0.819 | 0.761 |
| post-only reject share | 0.321 | 0.093 | 0.099 | 0.035 | 0.139 |
| F(11 s) | KM 0.707 | 0.691 | 0.698 | 0.741 | 0.673 |

Fills/window and F(11 s) match (±0.5). hbt **under-predicts post-only rejects** (10% vs 32%; live books are
staler and the place path longer than cancel→ack), so its per-order fill odds are optimistic; volume is fine.

## 3. Pre-registration (task item 2)

**Freeze:** `reports/evidence/btc5m_pricethrough_20261206/PREREG_pricethrough_v1.md` + `.sha256` (covers it,
`rules.py`, `pt_core.py`, `pt_sim.py`, `pt_manifest.py`, `pt_live_check.py`, `pt_calib.py`, test manifest), commit
**b9d1dc697**, pushed before any download or test computation; `sha256sum -c` passed at test time.

**Arms.**
- **C:** controller unchanged. **R1/R2/R3:** C + `DEEP_QUEUE_SKIP(Q)`, Q = 1000/500/300: drop a new post-only
  OPEN/EXTEND buy when the STEP book's own-touch size ≥ Q (inputs: STEP book, inventory, t only).
- **RRk (same-volume random removal):** drop each eligible order with Rk's own per-window fire rate; 20 seeds.
  **Equal-capital control:** comparison of net per $ deployed.

**Pass rule** (paired window-cluster bootstrap, 4,000 resamples, Bonferroni 98.33%): CI lower bound > 0 for
Δnet/window vs C, Δnet/window vs RR and Δnet/$ vs C; guards fills/window and matched contracts ≥ 0.5×C.

**Mechanism (train tape):** with ≥ 1000 ahead, consumed-first fills are 5%, so any fill is price-through. Thinning,
thin-touch, own-heavy imbalance and drift candidates were null/negative on train (14 in `train_grid_out.txt`).
In-sample the frozen rules did not pass either (R1 vs RR +$0.0033/w [−0.0012, +0.0077]; disclosed, prereg §9).

## 4. Data and downloads (task item 3)

- **Train/tune:** PMData Nov 8–12 only (30 windows on disk). **Test:** all Nov 13–14 windows = 10 existing +
  **50 new windows = 100 new downloads** (all 200; outcome-blind via `pt_manifest.py`: not-yet-downloaded catalog
  slugs, sha256(slug) descending, round-robin by date).
- **Ledger** `reports/evidence/pmdata_20261206/download_ledger.jsonl`: 80 → **180** status-200 rows, no other
  status; 420 of 600 free downloads remain (≈300 reserved for overlays). Settlement INFERRED
  (`hbt_benchmark.infer_settlement`); all 60 test windows unambiguous.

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

Guards pass for every rule. The rules move P&L from matched-pair to residual (R1: matched −$0.0012/w, residual
+$0.0010/w) and roughly double fees (more taker completion).

**Secondary/robustness (not deciding):** CLS CAL Δnet/w vs C +0.0011/+0.0011/+0.0007, CLS HAZARD
+0.0015/+0.0008/+0.0004 (R1/R2/R3), every CI includes 0; hbt RA/FAST, RA/SLOW, POW3/OBS mixed signs, every CI
includes 0 (R1 RA/SLOW +0.0014 [−0.0012, +0.0040]). CLS leans positive where the queue-aware simulator does not,
matching the earlier finding that CLS overstates maker edge.

**S1 (pre-registered, descriptive; our real settled fills, 155 windows; `s1_live_check_out.txt`):** OPEN/EXTEND
fills placed with own touch ≥ 1000 marked out −2.28c/ct vs −0.14c below; diff −2.14c, 95% CI [−9.6, +5.2] (≥ 500:
−4.19c [−11.3, +2.6]; ≥ 300: −3.26c [−10.3, +3.5]). Direction matches the mechanism, not significant, and not a
P&L of the rule (a skipped order is re-placed later).

**Post-hoc diagnostic (after the test; `posthoc_mechanism_out.txt`).** A maker fill is labelled "through" if the
own bid is below the fill price 0.5 s after the fill.

| arm | through share of maker fills | settlement markout, all maker fills | OPEN-fill markout |
|---|---|---|---|
| C | 0.598 | −1.05c/ct | −5.8c |
| R1 | 0.592 | +0.20c/ct | −7.8c |
| R2 | 0.596 | | |
| R3 | 0.556 | | |

Maker markout per contract improves under R1, but matched-pair P&L and taker fees move against it, so net does
not. (≈0.6 by this book-based definition vs 82% for virtual orders under the trade-based one.)

## 6. Interpretation for the L5 program (evidence, not authorization)

- **A STEP-cadence book gate cannot avoid price-through fills.** At our size the touch is always "deep", fills
  come ≈1.1 s after placement, and the 5.5 s snapshot carries no usable short-horizon direction (microprice/OFI
  failed before; thinning/drift failed on train). Delaying an EXTEND moves it to a later through fill.
- **Untested here:** a sub-second executor-side cancel on own-level depletion (needs a book-event hook the runner
  lacks; STEP-cadence pulls changed nothing on train), or pricing adverse selection into EXTEND size, not timing.
- **Fill models:** hbt RA/OBS as the primary band; CLS CAL/HAZARD lean optimistic; hbt under-predicts rejects.
- **Next decisive measurement:** overlay our own orders (Nov 21 free ≈ Dec 13; Dec 3–5 ≈ Dec 25–27).

## 7. Files and commits

- **Code** `scripts/l5_btc5m_eval/pricethrough/`: `pt_core.py` (gate, features, metrics, bootstrap), `rules.py`
  (frozen rules + train candidates), `pt_sim.py` (arms), `pt_calib.py`, `pt_manifest.py`, `pt_live_check.py`,
  `pt_explore.py` (train-only), `pt_posthoc.py`; `test_pt_core.py` 8 passed (off = identity, COMPLETE/taker never
  touched, skip-only, RR rate, frozen thresholds).
- **Evidence** `reports/evidence/btc5m_pricethrough_20261206/`: prereg + sha256, `manifest_test_20261113_14.json`,
  `explore_train_virtual*`, `train_grid*`, `train_frozen*`, `calib_*`, `test_result*`, `s1_live_check*`,
  `posthoc_mechanism*`.
- **Commits:** b9d1dc697 (freeze), bda9ec5b9 (ledger, 100 downloads), c56ec3e34 (results + report).
- **Reproduce** (in `scripts/l5_btc5m_eval/pricethrough`, R = checkout of 8f2cbe6f6):
  `python3 -I pt_sim.py --set test --controller-root $R --json …/test_result.json`; `python3 -I pt_live_check.py`;
  `python3 -I pt_posthoc.py --controller-root $R`.
