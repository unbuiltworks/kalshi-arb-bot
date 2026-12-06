# PRE-REGISTRATION (FROZEN): BTC5m acquisition, replenishment and event-driven cancellation under the improved latency profile — v1, 2026-12-06

Frozen before any held-out window is simulated under this protocol. `PREREG_latency_v1.sha256` covers this file and
every file it names; it is committed and pushed on `claude/l5-dynamic-inventory-payoff-bh8snk` before the test run.
Research only: no order, deployment, arming, Railway change or PR; **zero PMData downloads** (local windows only).
Every P&L is SIMULATED (replay on PMData books that contain none of our orders); none is shadow, live, filled,
settled or realized.

## 1. Question

With the default-off latency flags of branch `l5-btc5m-latency` (account-state reuse within a step + concurrent
independent legs; WS fill wake for H2), does the BTC5m lane improve net settled P&L by (H1) acquiring the same
schedule faster, (H2) reassessing at once after a fill (replenishment), or (H3) cancelling on queue depletion — once
the faster sending that converts protective post-only rejects into adversely-selected fills is charged?

## 2. Measured / simulated inputs

* Live (latency_audit.json, 162 windows): decision → venue 1st order p50 0.476 / p90 1.574 s, 2nd+ 2.010 / 4.308 s;
  post-only reject share 32.1% (by decision→venue bucket: <0.5 s 24.32%, 0.5–1 27.04%, 1–1.5 36.59%, 1.5–2 43.66%,
  2–3 39.64%, ≥3 36.27%; 1st-in-step 27.11%, 2nd+ 41.07% ⇒ live mix 64.3% / 35.7%).
* Simulated harness (`lat_harness.py`, real runner Session + executor on a sim clock, mock venue replaying the 89
  cadence-TRAIN windows, real 1.5 rps / burst 4 limiter; PAIR workload): REUSE_CONC vs BEFORE ratios p50 1st 0.9838,
  2nd+ 0.4397; p90 1st 0.9915, 2nd+ 0.5195 (`latency_sim_pair_summary.json`).
* Accepted-instead-of-rejected post-only orders: −3.5 c/contract settled (l5_btc5m_postonly_rejections_20261205.md).

## 3. Frozen simulator and parameters

* `scripts/l5_btc5m_eval/exec_cadence/ec_sim.py` and `ec_run.py` — the cadence study's frozen simulator, UNCHANGED,
  imported; `scripts/l5_btc5m_eval/latency/lat_sim.py` (wrapper) and `lat_run.py` (arms, bootstrap, verdict).
* Controller: `decide()` of **dd840d06c** (the probe build the latency branch is based on; controller byte-identical
  on the branch tip), live configuration + completion-only taker via `hbt_benchmark.load_policy`.
* Profiles (`profiles.json`): CUR = ec_sim OBS / SLOW. **FAST** = OBS with place0 0.468, place1 0.884;
  **FAST_SLOW** = SLOW with place0 1.561, place1 2.238 (live × harness ratio of §2); cancel, cancel_pre, ev
  unchanged. Under FAST / FAST_SLOW the 2nd+ placement of a decision pays 1 limiter token instead of 3 (reuse).
* Post-only top-up: **p_top_cur = 0.1244** (train: C/OBS reject share 32.9%, live 32.1%), **p_top_fast = 0.1106**
  (train: C/FAST reject share 28.1%, target 27.25% = 32.1% × the live bucket-rate ratio of FAST vs OBS latencies,
  live 1st/2nd+ mix). Same uniform draw per (window, t, side, price) as ec_sim. FAST_SLOW uses p_top_fast, SLOW uses
  p_top_cur. `train_calib.json` / `train_calib_out.txt`.
* **Converted reject (deciding)**: a JOIN order with p_top_fast ≤ u < p_top_cur (rejected under the current profile,
  accepted under the faster one) has each filled contract's simulated settlement P&L replaced by −0.035 $/contract:
  **net_adj**. CUR arms: net_adj = net.
* theta = 0.10 (E1, frozen in the cadence study). Random controls: 10 seeds, averaged per window. Bootstrap: paired
  window-cluster, 4,000 resamples, seed 7, **98.33% CIs** (Bonferroni over H1–H3).

## 4. Windows

* **Held-out (90):** `exec_cadence/manifest_test.json` (30) ∪ `order_plan/manifest_heldout_a1_all.json` (60) —
  disjoint from the 89 cadence-TRAIN windows used by the harness and the calibration. **Disclosed:** all 90 were
  already used as test sets by the cadence (E1–E3) and order-plan studies; none is new, none was used here for any
  calibration or choice. No unused downloaded window exists (180 local = 89 train + these 90 + 1 excluded,
  2026-11-08-1800z). Zero new downloads.
* Exclusions: AMBIGUOUS inferred settlement; a window where any arm of a comparison hits an hftbacktest error code
  is dropped from that comparison for every arm (paired) and listed.

## 5. Hypotheses and arms

| | arm | comparator(s) |
|---|---|---|
| **H1 acquisition** | C under FAST (same STEP schedule, faster sends, reuse tokens) | C under CUR (equal capital: Δnet/$ also required) |
| **H2 replenishment** | F under FAST: a fill seen on the order stream triggers an immediate decision (ec_sim kind F) | C under FAST; RS: same-volume random event steps (F's per-window event-step count, uniform random times) |
| **H3 event cancel** | E1 under FAST (depletion cancel θ 0.10) | C under FAST; RC1: same-volume random cancel |

## 6. Metrics and pass rule

Reported per arm and profile pair (FAST vs OBS, FAST_SLOW vs SLOW): net, net_adj, matched/residual P&L, fees,
capital, net/$, fills/window, converted fills, reject share, requests/window, event steps/cancels.

**PASS** (decided under the **slow pair**: FAST_SLOW arms vs SLOW / FAST_SLOW comparators):
* H1: 98.33% CI lower bound of Δnet_adj/window > 0 **and** of Δnet_adj/$ > 0, C_FAST vs C_CUR.
* H2, H3: 98.33% CI lower bound of Δnet_adj/window > 0 vs C_FAST **and** vs the random control.
The OBS pair is reported and must not contradict (criteria also true), but does not decide.

## 7. Consequences

* Owner instruction: **no promotion of PS1 / E1–E3 as-is**, whatever the result. A PASS only qualifies that
  hypothesis for a separate pre-registered realtime-shadow comparison; the latency flags stay default-off.
* A FAIL: nothing is implemented for that hypothesis; no re-tuning on these windows, no downloads for it.
* The latency flags' value is execution hygiene (fewer requests, faster fill detection); it is not justified by
  this retest, and a fail does not by itself argue for removing them.

## 8. Disclosed before freezing (train, in-sample)

Calibration only (`train_calib_out.txt`, 89 train windows, SIMULATED $): C/OBS top-up net −0.441, capital 12.99,
fills 5.88/w, reject 32.9%, requests 64.6/w; C/FAST top-up net −0.398, capital 13.55, fills 5.89/w, reject 28.1%,
requests 50.3/w (no conversion charge computed in calibration). No H1–H3 comparison was run on any window before
freezing.
