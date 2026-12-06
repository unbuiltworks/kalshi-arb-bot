# PRE-REGISTRATION v1 — BTC5m price-through avoidance rules (FROZEN)

Frozen 2026-12-06 ~03:55Z, before any test-set result was computed and before any new PMData file was downloaded.
Integrity: `PREREG_pricethrough_v1.sha256` (this file + every frozen script + the test manifest). Do not edit;
amendments go in a new file. Research/simulation only: no deployment, no orders, nothing armed. Every P&L figure
is SIMULATED (replay on PMData books that contain none of our orders), never realized.

## 1. Hypothesis (materially new; not a rerun of the 122 old windows)

PMData showed ~82% of first fills on a resting touch bid come from the price trading THROUGH our level, and those
fills mark out about −1.5c/contract at settlement, while queue-consumption fills mark out about +1.5c. At our size
(0.07 contracts vs a median 653-contract touch) queue consumption can only fill us when little is displayed ahead.
**H1:** skipping a new maker OPEN/EXTEND buy when the displayed size at the own touch is large (where any fill would
be a price-through fill) raises simulated settled net P&L relative to (a) the unchanged controller and (b) removing
the same share of OPEN/EXTEND placements at random. COMPLETE legs and the completion taker are never touched, so
pair completion (L5's COMPLETE step) is unaffected by construction; EXTEND stays first-class (only gated by a book
observable, never forbidden).

## 2. Arms (all on release controller `decide()` at 8f2cbe6f6, live config + completion-only taker, ctl.py)

| arm | definition |
|---|---|
| C | controller unchanged (gate present, never fires) |
| R1 | DEEP_QUEUE_SKIP(1000): drop a NEW post-only OPEN/EXTEND buy if own-touch displayed size >= 1000 contracts |
| R2 | DEEP_QUEUE_SKIP(500) |
| R3 | DEEP_QUEUE_SKIP(300) |
| RRk | same-volume random-removal control for Rk: each eligible event (new post-only OPEN/EXTEND buy) is dropped with probability p_w = fires(Rk,w)/eligible(Rk,w) measured in Rk's own run on window w; 20 seeds averaged |
| equal-capital control | C rescaled to Rk's deployed capital, i.e. the comparison of net per $ deployed (Δ net/$) |

Role at the decision: OPEN if both sides flat; COMPLETE if the side's qty < other side's qty; else EXTEND.
Own-touch size = `bid_shares` (UP) / `ask_shares` (DOWN) of the STEP book. Resting orders are never cancelled by
the rule (skip-only; on train, pulling changed no outcome). Inputs: the STEP book, inventory, t — nothing after
the decision, no trades, no fills, no settlement. Code: `scripts/l5_btc5m_eval/pricethrough/{rules,pt_core,pt_sim}.py`.

## 3. Data split and downloads

* **Train/tune (used):** PMData Nov 8–12, 30 windows (already downloaded). All exploration, the 14 candidate rules
  and the thresholds came from these only (`explore_train_virtual_out.txt`, `train_grid_out.txt`,
  `train_frozen_out.txt`).
* **Test:** every BTC5m window dated 2026-11-13 or 2026-11-14 in `data/pmdata` with l2 + trades in the ledger: the
  10 existing ones plus the new downloads below. Settlement INFERRED by `hbt_benchmark.infer_settlement`
  (unchanged); AMBIGUOUS windows are excluded from P&L and listed.
* **New downloads:** `manifest_test_20261113_14.json` (60 candidates, built by `pt_manifest.py` from the public
  catalog: Nov 13–14 BTC5m slugs not yet in the ledger, sha256(slug)-descending per date, round-robin by date;
  outcome-blind). Fetched in order with `pmdata_fetch.py --cap 180` (ledger now 80 → at most **100 new
  downloads**). 404/410 are free and skipped; any other non-200 stops the run. Every request is in
  `reports/evidence/pmdata_20261206/download_ledger.jsonl`.

## 4. Simulators

* **Primary (decides):** hftbacktest 2.4.4, RiskAverseQueueModel, OBS latency (0.174 s entry = our median
  cancel→ack, 0.05 s response), partial fills, GTX post-only, maker fee 0, taker 0.11·p(1−p)·q, STEP clock 3.5 +
  5.5k s, all cancelled at 280 s (`hbt_benchmark.run_hbt`, unchanged). Calibration vs our 155 live windows:
  `calib_train_out.txt`.
* **Secondary (reported, not deciding):** CLS CAL and CLS HAZARD (5 paired seeds); robustness hbt RA/FAST,
  RA/SLOW, POW3/OBS (arm vs C).

## 5. Metrics (per window, SIMULATED)

Total net settled P&L; matched-pair P&L = min(qU,qD)·(1 − avgU − avgD); residual P&L = net − matched + fees; fees;
inventory growth = matched contracts and total contracts; capital deployed; profit per $ deployed (Σnet/Σcapital);
fills/window; rule fire rate.

## 6. Statistics and pass criteria

Paired window-cluster bootstrap (4,000 resamples, seed 7) of the per-window mean difference; **98.33% two-sided
intervals (Bonferroni over 3 rules)**. A rule PASSES only if ALL hold on the test set, primary simulator:
1. Δ net/window vs C: CI lower bound > 0;
2. Δ net/window vs RRk: CI lower bound > 0;
3. Δ net/$ vs C (equal-capital): CI lower bound > 0;
4. guard: fills/window >= 0.5 × C; 5. guard: matched contracts >= 0.5 × C.
If several pass, the one with the largest lower bound in (2) is implemented. No pass → negative result reported; no
re-tuning on test; no further downloads for this hypothesis.

## 7. Supplementary descriptive check S1 (not deciding)

`pt_live_check.py` on our own settled fills (lifelines attempt table): settlement markout of real OPEN/EXTEND
maker fills placed with own-touch size >= Q vs < Q (Q = 1000/500/300), window-cluster 95% CI. Not run before this
freeze.

## 8. If a rule passes (step 4 of the task)

Default-off flag in a local worktree off 8f2cbe6f6 (`L5_BTC5M_STRADDLE_DEEP_QUEUE_SKIP=<Q>`; unset = off =
byte-identical decisions), tests, and a disarmed package marked NOT AUTHORIZED. No deployment.

## 9. Train-set disclosure (in-sample, NOT evidence)

hbt RA/OBS, 30 train windows, 95%-level runs in `train_grid_out.txt`, frozen-rule run (98.33%) in
`train_frozen_out.txt`: C net −$0.0027/w (−1.45c/$). R1 Δnet/w vs C +0.0013 [−0.0042, +0.0070], vs RR +0.0033
[−0.0012, +0.0077]; R2 +0.0019 / +0.0027; R3 +0.0007 / +0.0010 — none passes in-sample; RA/SLOW and CLS CAL show
no gain. Thinning, thin-touch, own-heavy imbalance and drift candidates were null or negative on train and dropped.

Dependencies (sha256): hbt_benchmark.py 1b909ecb…476cc28, hbt_adapter.py 400cced6…48a8995, ctl.py bc0866c9…43ead2b,
cls.py 32fc952d…c4dd3d; controller 8f2cbe6f6cdef6fc638e4ee043033ca6aa872499.
