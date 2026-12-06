# PRE-REGISTRATION (FROZEN): BTC5m event-driven execution vs the current STEP schedule — v1, 2026-12-06

Frozen before any held-out window is downloaded or simulated. `PREREG_exec_cadence_v1.sha256` covers this file and
every file it names; it is committed and pushed on `claude/l5-dynamic-inventory-payoff-bh8snk` before the first
held-out download. Research only: no order, deployment, arming, Railway change or PR. Every P&L is SIMULATED
(replay on PMData books that contain none of our orders); none is shadow, live, filled, settled or realized.

## 1. Question

Can the BTC5m lane improve **net settled P&L** by reacting to WebSocket book events between its ~5.5 s STEPs —
cancelling, re-pricing or reassessing at once — once realistic latency, cancel races, lost queue priority, post-only
rejects at the live rate, the process's request limiter and missed profitable fills are charged against it?
Faster is not assumed to be better: each variant must beat the current schedule AND a same-volume random control.

## 2. Measured inputs (latency_audit.py, 162 live windows, 2,682 orders; `latency_audit.json`)

| quantity (s) | p50 | p90 | used as |
|---|---|---|---|
| STEP cadence | 5.18 | 6.98 | sim keeps 3.5 + 5.5k (mean 5.58) |
| decision → order at venue, 1st order of a decision | 0.476 | 1.574 | `place0` OBS / SLOW |
| decision → order at venue, 2nd+ order | 2.010 | 4.308 | `place1` OBS / SLOW |
| step clock → cancel_sent_at | 0.085 | 0.137 | `cancel_pre` OBS / SLOW |
| cancel_sent_at → venue cancel | 0.165 | 0.237 | hbt entry latency OBS / SLOW |
| feed receive lag (PMData, in the tape) | 0.031 | p99 0.108 | in the tape; SLOW adds `ev` 0.080 |
| post-only reject share (live) | 32.1% | | calibrated top-up p_top |

## 3. Frozen simulator and parameters

* `scripts/l5_btc5m_eval/exec_cadence/ec_sim.py` (event-by-event hftbacktest 2.4.4, RiskAverse queue, partial
  fills; release controller `decide()` of 8f2cbe6f6 with live params + completion-only taker via
  `hbt_benchmark.load_policy`) and `ec_run.py` (arms, bootstrap, verdict). Mechanics common to every arm: §ec_sim
  docstring (submit latency by order position, cancel latency, limiter 1.5 req/s burst 4 with poll 1 / place 3 /
  cancel 2 tokens, cancel races, back-of-queue re-placement, settlement INFERRED).
* **p_top = 0.1244**: extra post-only rejection of JOIN orders, calibrated on train so the control's reject share
  is 32.9% (live 32.1%; without it 25.1%) — `train_calib_out.txt`. Common random numbers per (window, t, side, price).
* **theta = 0.10** (E1/E2 depletion threshold), chosen on train from {0.10, 0.25, 0.50} (`train_tune_out.txt`;
  every value null on train). **DEBOUNCE_S = 1.0** (E3), chosen on train over 2.5 (`train_explore_out.txt`).
* Random controls: **10 seeds**, averaged per window. Bootstrap: paired window-cluster, 4,000 resamples, seed 7.

## 4. Windows

* **Train / tune (used, disclosed):** the 89 windows of `train_windows.json` (all 180 earlier downloads, Nov 8–14,
  minus 2026-11-08-1800z). Nothing else was simulated.
* **Held-out test:** `manifest_test.json` — 30 NEW windows (15 × 2026-11-13, 15 × 2026-11-14), built by
  `ec_manifest.py`: catalog slugs with no status-200 ledger row at build time (so none used by the phase-1,
  price-through, completion-gate or order-plan studies; 0 overlap with `btc5m_order_plan_20261206/manifest_*`),
  salted sha256 order, round-robin. **60 downloads** (ledger 300 → 360). Outcome-blind.
* Exclusions (pre-registered): AMBIGUOUS inferred settlement; any window in which any arm of a comparison hits an
  hftbacktest error code (observed once on train: 14 = InvalidOrderStatus) is dropped from that comparison for
  every arm (paired) and listed.

## 5. Arms

| arm | rule |
|---|---|
| **C** | current schedule: decisions only at STEPs |
| **E1** depletion cancel | a resting maker OPEN/EXTEND buy (role re-checked at the event; COMPLETE, recovery, taker never touched) AT the own best bid is cancelled at once when the displayed size at its price falls to ≤ 0.10 × its size when it first rested there; nothing re-placed before the next STEP (the owner's sub-second-cancel hypothesis) |
| **E2** cancel + reprice | E1, then the controller re-decides at once when the cancel has landed (event step) |
| **E3** event reassess | any change of the best bid or best ask price triggers an immediate controller decision (cancel/reprice/re-bid/replenish/extend/complete via the controller's own rules), ≥ 1.0 s after the previous decision, paying the limiter |
| **RC1 / RC2** | same-volume random cancel: each eligible (order, feed event) check fires with E1's/E2's per-window fires/checks |
| **RS3** | same-volume random event steps: E3's per-window event-step count at uniform random times, no debounce |

Equal-capital comparison: Δ net per $ deployed (Σ net / Σ capital) vs C, reported for every variant.

## 6. Metrics and pass rule

Reported per arm and latency (OBS, SLOW): total net settled P&L, matched-pair and residual P&L, fees, capital, net
per $, fills/window (maker, taker), price-through vs queue share of maker fills (own bid below the fill price 0.5 s
later = through) with their +30 s and settlement markouts, cancels / event cancels / event steps / signed requests
per window, reject share, fills that landed after an event cancel (races).

**PASS for a variant** (decided under **SLOW**, the p90-latency execution): the 98.33% (Bonferroni over 3
variants) CI lower bound of Δ net/window is > 0 **vs C AND vs its random control**. OBS and Δnet/$ are reported
and must not contradict (point estimates ≥ 0), but do not decide.

## 7. Consequences

* **A variant passes** → (task 4) run it once more with the whole-order-plan evaluator doing the reassessment at
  its event steps (the order-plan study's frozen PS1 selector + EXM1 scenarios + `l5_order_plan_value.evaluate_plan`
  at 512dba11f, unchanged), same held-out windows and rule, reported as a secondary result; then implement the
  passing variant as a default-off runner/executor flag in `/home/user/wt-cadence` off 8f2cbe6f6 (off =
  byte-identical, parity + full suite vs base, bundle + patch, disarmed package marked NOT AUTHORIZED).
* **Nothing passes** → nothing is implemented; no re-tuning on the held-out set, no further downloads for this
  hypothesis; the instrumentation fields that would sharpen the next test are specified instead.

## 8. Disclosed before freezing (in-sample, train only)

See `train_tune_out.txt`, `train_explore_out.txt`, `train_design_out.txt` (the full protocol run on train, 3 seeds).
Full protocol on the 89 TRAIN windows (3 random seeds), 98.33% CIs, $/window:

| variant | SLOW Δnet vs C | SLOW Δnet vs random | OBS Δnet vs C | OBS Δnet vs random |
|---|---|---|---|---|
| E1 | −0.00027 [−0.00128, +0.00049] | +0.00010 [−0.00060, +0.00074] | −0.00012 [−0.00099, +0.00066] | +0.00052 [−0.00035, +0.00149] |
| E2 | −0.00033 [−0.00180, +0.00111] | +0.00066 [−0.00034, +0.00184] | +0.00022 [−0.00082, +0.00132] | +0.00000 [−0.00104, +0.00096] |
| E3 | +0.00148 [−0.00227, +0.00527] | +0.00018 [−0.00338, +0.00364] | +0.00328 [−0.00026, +0.00696] | +0.00251 [−0.00108, +0.00614] |

**No variant passes even in sample.** E1/E2 fire 0.5–1.2 times a window and 60–70% of event-cancelled orders still
fill (the sweep beats the cancel). E3's OBS gain (more fills, less residual) shrinks under SLOW to the level of
same-volume random extra decisions. Nothing was changed after this run.
