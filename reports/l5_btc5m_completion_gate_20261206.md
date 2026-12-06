# BTC5m completion-probability gate for same-side EXTEND: default-off build (6 Dec 2026)

**L5 fidelity:** replication in validation (unchanged); a Phase-2 adaptation measured against the deployed
controller. **Execution:** nothing deployed, armed, ordered or pushed to a release branch; **NOT AUTHORIZED** for
deployment. **Accounting:** historical figures are descriptive or MODELED (labelled); nothing is realized.

## 1. What was built

* **Pre-registration first:** `reports/l5_btc5m_completion_gate_preregistration_20261206.md`, commit `a5dce2921`
  (2026-12-06T02:13:45Z = the freeze; only windows starting after it count), **sha256
  `005c87e401360a1610c2017522255bc8138de680f26cef7ed883d35cf429b79a`** (sidecar `.sha256`). Written before the
  option, the parity fixtures and the historical block-rate description.
* **Gate build `7d89cffd4ab6458f5fcdcd3f87dd3dca1c8eadae`**, local branch `l5-btc5m-completion-gate` on
  `dd840d06c` (l5-btc5m-opening-plan, a fast-forward of release `8f2cbe6f6` with the default-off open-offset
  probe). No conflicts. Bundle and patches in `reports/evidence/btc5m_completion_gate_20261206/`.
* **Rule (frozen):** for every EXTEND candidate (maker BUY on the side holding ≥ the other, in position, not the
  recovery's order), P = 1 − exp(−H0[⌊300 − t⌋]·exp(Σ coef·(x − centre))) with the train-fitted model
  `completion_model_train.json` (sha256 `aee52a38…6256335b`) on: completion distance (ticks the light side must
  rest below its own bid for pair cost ≤ 0.96, assuming this order fills at its limit), imbalance qty after the
  fill, minutes into the window, growing fills so far + 1, kind EXT. **Arm T: P < 0.8527956718798222 (train lower
  tercile) → the order is not sent this step (WAIT, not a ban).** It is re-evaluated every step; no other op is
  resized, repriced or added; completions, light-side legs, opening legs, takers, recovery and cancels are never
  touched; resting orders are never cancelled by the gate.
* **Flags** (`src/l5_btc5m_execution.py`): `L5_BTC5M_STRADDLE_COMPLETION_GATE` = `OFF` (default; unset or any
  other spelling) | `SHADOW` | `ON`; `L5_BTC5M_STRADDLE_COMPLETION_GATE_ARM=ALTERNATE` → T iff (window index // 2)
  is odd, else C (C logs like SHADOW; unparseable slug → C). The (i // 2) pairing is orthogonal to the odd/even
  arms of the no-avg-down and open-offset probes (72/72/72/72 over a day), so it can ride along without aliasing.
* **Model shipping:** new pure module `src/l5_btc5m_completion_gate.py` (stdlib: hashlib, json, math, typing)
  holds the research file's exact bytes and checks sha256 before every use. The executor imports it **lazily, only
  when SHADOW/ON** (OFF never loads it; the executor's pinned top-level imports are unchanged). The BTC5m
  Dockerfile gets one COPY line for it.
* **Fail-closed = no change.** Missing module, sha mismatch, malformed model, unreadable book/time/inventory, or
  any internal exception → candidate UNAVAILABLE, order sent as baseline, reason logged. Why not "block on error":
  the gate can only remove orders, so both choices are inside the baseline risk envelope; "no change" keeps the
  deployed, validated behaviour, and turns a fault into a bias toward the null instead of an untested extension
  ban that would contaminate arm T. The pre-registration makes a run INVALID if > 5% of T candidates are
  unavailable.
* **STEP line** (`src/l5_btc5m_runner.py`): `completion_gate` {mode, arm, block, window_index, cut, model_sha256,
  grows_before, candidates[side, price, qty, reason, p, would, blocked, x{features}], blocked, unavailable,
  places_baseline, places_sent, baseline_ops} — absent when OFF.

## 2. Tests, parity, full suite

* `tests/test_l5_btc5m_completion_gate.py`: **61 passed** — env spelling, arm assignment and orthogonality,
  embedded-model sha, tamper/malformed → unavailable, **feature parity with the research on all 379 EXT placement
  states** (`tests/fixtures_btc5m_completion_gate_research_states.json`, built by
  `scripts/l5_btc5m_eval/completion_gate/build_fixtures.py`, which refits the lifelines model and asserts it
  equals the frozen file and that the cut reproduces): gap/imbalance/time/growth **exact**; P max |Δ| 0.0131,
  mean 1.3e-4 (1-s baseline grid vs continuous step function), **0 decision flips** at the cut; candidate
  geometry; SHADOW leaves ops identical; ON removes only low-P extensions; never adds/resizes/reorders on 3,000
  random decisions; executor (real `Btc5mExecutor`, test venue): OFF no key, SHADOW sends == OFF, ON blocks only
  the extension, ALTERNATE control == OFF, bad model / import failure / internal error == OFF; completions and
  heavy-side takers never blocked; image ships the module; runner STEP line unchanged when OFF or misspelled and
  identical apart from the added key in SHADOW. Related suites (execution, open-offset, runner, image deps,
  no-avg-down, step-log-eval + gate): 432 passed.
* **decide() byte parity** (open-offset harness, R2, 12,000 replayed + 12,000 flattened states): base `dd840d06c`
  vs gate tree **identical** (24,000/24,000; controller diff 0 lines). `dd840d06c` ≡ `8f2cbe6f6` on the same
  states (open-offset evidence). `decide_parity_out.txt`.
* **Executor byte parity** (`exec_parity.sh`: 200 simulated windows, 11,000 steps through the real executor and
  controller, seeded fills; per step the sha256 of submissions + cancels + full report minus the gate key):
  base vs base rerun, gate tree unset, `on` (misspelled), SHADOW, ON+ALTERNATE in a C window: **all identical**.
  Arm T: 1,527 of 4,151 candidates blocked, **0 violations** (every submission is an unchanged op of that step's
  logged baseline decision; no completion/recovery/light-side block). `exec_parity_out.txt`.
* **Full suite** (same container, same sparse checkout, sequential): FULL_SUITE_RESULT

**Observed reallocation inside a step (by design, documented):** the blocked extension's executor headroom stays
with the decision's remaining ops. In the executor test, OFF sent the extension and refused the light-side leg
`MAX_LIVE_ORDERS`; arm T sent the light-side leg instead. Every sent order is still an unchanged baseline op and
every cap binds. Across a window paths differ, so totals can differ: in the (uncalibrated) simulated venue arm T
made 23.97 submissions/window vs 22.28 OFF (deferred extensions are re-proposed; freed slots carry other legs).

## 3. Expected behaviour change — descriptive only, NOT evidence (`historical_block_rate_out.txt`)

Frozen gate applied to every logged EXTEND placement (attempt table; placing STEP inventory/book/time):

| | EXTEND placements | would block | share of extension notional | filled ones blocked | windows with ≥ 1 block |
|---|---|---|---|---|---|
| current build (101 windows) | 963 | 312 (32.4%) | 27.5% | 132 of 452 (25.5% of filled $) | 82 |
| train half / test half | 661 / 302 | 34.8% / 27.2% | 30.4% / 21.5% | | 59 / 23 |

Roughly one extension placement in three would WAIT a step. Extension lots (with the completions they later
received) carried 3.25 of the 7.36 $ deployed in the test windows (44%). How much of the deferred notional is
re-placed later, at what P, and what that does to net per $ and volume is exactly what Stages A/B measure. These
windows produced the hypothesis and are not used to evaluate it.

## 4. How it would be validated (pre-registered; sequential after the sports edge-taker)

1. **Stage A, SHADOW (no order changes):** any future BTC5m window running this build with `GATE=SHADOW` (or the
   C arm of ALTERNATE) logs P and the would-be decision per candidate. Replicated iff LOW-minus-rest settled net
   per $ of extension lots has 95% window-cluster CI upper < 0 (≥ 40 LOW lots in ≥ 25 windows, ≥ 80 other lots).
2. **Stage B, ON+ALTERNATE** (only after Stage A and an owner approval): primary Δ = settled net per $ deployed
   T − C, per-window cluster bootstrap; look 1 at ≥ 150 windows/arm (99% CI), final at 400/arm (95% CI); volume
   guardrail capital/window T/C ≥ 0.80; safety audit from `baseline_ops`. Declared power: SE(Δ) ≈ 1.2c at 150/arm,
   ≈ 0.75c at 400/arm vs an expected +0.5 to +1.8c/$ — inconclusive is reported as inconclusive.
3. Replay cannot substitute: the CLS places 10.9–11.9 orders/window where live sent 15.8–18.4 (placement-parity
   gap, lifelines report §3), so a replayed T − C total is not trustworthy until that is fixed.

## 5. Secondary: post-only rejects (existing evidence only; `postonly_requote_out.txt`)

Current build, 1,594 post-only orders with venue states in 98 windows: **486 rejected (30.5%)** — 84% book moved
onto our price (seen), 11% unobserved move, 5% auth book behind public; none at/through at decision.
After a reject the book kept moving the same way: own-price side mid +30 s **−2.1c [−3.3, −0.8]**, and the
controller's next same-side placement is a median **4 ticks lower** (EXTEND 5, OPEN 3, COMPLETE 2.5).
A re-quote **one tick behind** (MODELED, no queue) would have filled 77% at **−7.2c/contract settled [−11.7, −2.5]**,
+30 s markout −6.4c [−7.8, −5.0], against −0.5c [−1.8, +0.8] for accepted orders that filled. By role:
EXTEND (36.8% rejected) −6.6c [−11.7, −1.7]; OPEN (35.6%) −6.8c [−16.4, +2.5]; COMPLETE (12.8%) −11.1c
[−28.9, +7.6], +30 s −10.5c [−15.8, −5.2] (a completion leg's settled value is its marginal pair value).
**Recommendation: no reject-aware re-quote option.** A post-only reject is a free adverse-selection filter; the
controller already re-prices lower from the new book, and the 12-05 study's hold-off pre-registration failed.
The 0.6 s latency is not worth buying down for these fills. Nothing implemented.

## 6. Limits

Decision-time state ≠ research placement state when another fill lands between placement and fill (declared in
the pre-registration). n_grow orders fills by order creation time (no per-fill timestamps in the ledger). The
cut and model come from 74 train windows; the effect estimate from 20–24 test windows per cell. Fees enter via the
executor's inventory cost (0 on every historical fill).
