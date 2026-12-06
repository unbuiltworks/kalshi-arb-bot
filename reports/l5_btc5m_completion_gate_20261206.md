# BTC5m completion gate v1 → v2 (decision-time value): default-off build, frozen, no live case (6 Dec 2026)

**L5 fidelity:** Phase-2 adaptation measured against the deployed controller; replication unchanged.
**Execution:** nothing deployed, armed, ordered, or pushed to a release branch; **NOT AUTHORIZED**.
**Accounting:** every figure here is SIMULATED, MODELED, or DESCRIPTIVE as labelled; nothing is realized.

## 1. Verdict

* **The v1 signal was partly leakage.** v1 used fill-time features (gap / imbalance / time at the fill, n_grow up
  to the fill, a hazard from the fill). Rebuilt from decision-time fields only, AUC falls from .87 to **train
  .78, out of time .71**.
* **Valued without directional skill, a maker extension is almost never negative.** At or below the own bid,
  π_complete ≥ own ask − x > 0 and π_residual = mid − x − AS > 0 (AS = −0.30c), so V < 0 needs an order above the
  own mid inside a spread of ≥ 3 ticks (test over 20k random states; minimum V at/below the bid +0.26c). 0% of
  train/test EXTEND placements and 0 of 3,075 executor-parity candidates have V < 0: **arm B is a structural
  no-op** (byte-identical to OFF in the executor).
* **Value-tiered sizing (S) does not pass on the first genuinely new data** (PMData BTC5m tape, 40 windows,
  SIMULATED, §3b): S − C +0.17c/$ [−0.81, +1.08], S − RS +0.53c/$ [−0.72, +1.89]; 40 < the 200-window minimum.
  In-sample it is no better than random reallocation either (§3a). **No live A/B package is drafted** (§5).

## 2. Freezes and builds

| item | id |
|---|---|
| v1 pre-registration (P-only rule; kept unedited) | `005c87e401360a1610c2017522255bc8138de680f26cef7ed883d35cf429b79a`, commit `a5dce2921` |
| **v2 pre-registration** (supersedes v1; written before any v2 arm result) | **`1b93b39fff37a7dec48e92a253243cf3e78728d9e1bd0f54ecbbafd5a7835af1`**, commit `decca1b98` |
| v2 model `completion_value_v2.json` (train windows only) | `c452c0b2c294ec64066e669af10f23f8b4fc69a75f442847590f3f19e41c8a05` |
| `v2_fit.py` / `v2_sim.py` (frozen with the v2 pre-registration) | `f0ac6882…a67fecfe5` / `723fffde…1ee785e3` |
| v1 gate build (superseded, must not be armed) | `7d89cffd4ab6458f5fcdcd3f87dd3dca1c8eadae` |
| **v2 gate build** (branch `l5-btc5m-completion-gate`, on `dd840d06c`) | **`a2e13f742236947fff360d3c9ea052567ff278e1`** |

**v2 option** (`src/l5_btc5m_completion_gate.py`; stdlib only, lazy import, exact model bytes, sha256-checked):

* `L5_BTC5M_STRADDLE_COMPLETION_GATE=OFF|SHADOW|ON`, `..._ARM=ALTERNATE` (arm T iff (window index // 2) is odd;
  orthogonal to the no-avg-down and open-offset probes, 72 windows per cell per day).
* **SHADOW** logs, per maker OPEN/EXTEND candidate, on the STEP line: kind, V, P_fill, P_c, completion price,
  π_complete, π_residual, fill cell, decision features, S's would-be multiplier. No order changes.
* **ON** (arm T) WAITs an EXTEND with V < 0; never blocks an OPEN; never adds, resizes or reprices. Size changes
  stay simulator-only until S passes on new data.
* **Fail-closed = no change:** a missing module, sha mismatch, malformed model, unreadable book / time /
  inventory / grows, or any exception leaves the candidate UNAVAILABLE and the order goes out as baseline. An
  unreadable touch size counts as THIN, as in the research.

## 3a. In-sample description of the frozen v2 arms

SIMULATED: CLS plus the train-only fill model, with the real controller in the loop. 5 seeds, paired common
random numbers, window-bootstrap 95% CIs. **These are NOT evidence.** The test windows are out of time for the
fit but generated the hypothesis.

| set | arm | net $ | matched-pair $ | residual $ | matched ct | net/$ | Δnet/$ vs C [95% CI] | vs RS |
|---|---|---|---|---|---|---|---|---|
| train (74 w) | C | −0.051 | +0.407 | −0.457 | 11.15 | −0.45c | | |
| | B | identical to C (0 blocks) | | | | | 0 | |
| | S | −0.149 | +0.378 | −0.527 | 11.00 | −1.32c | −0.88c [−2.12, +0.24] | −0.30c [−1.60, +0.93] |
| | RS | −0.113 | +0.374 | −0.487 | 10.89 | −1.02c | −0.57c [−1.57, +0.40] | |
| test (48 w) | C | −0.086 | +0.248 | −0.334 | 7.79 | −1.09c | | |
| | B | identical to C | | | | | 0 | |
| | S | −0.069 | +0.217 | −0.286 | 7.83 | −0.87c | +0.22c [−0.58, +1.03] | −0.05c [−1.27, +1.19] |
| | RS | −0.066 | +0.253 | −0.318 | 7.99 | −0.82c | +0.27c [−1.00, +1.46] | |

What this shows:

* S changes the mix: less matched-pair profit and a smaller residual loss. It does not change net per $ beyond
  what random reallocation at the same volume does.
* The OPEN tiers are almost degenerate (v_lo 0.01838, v_hi 0.01860), so OPEN sizing is effectively ×0.5 or ×1.5.
  This is declared rather than re-tuned.
* Files: `v2_sim_insample_{train,test}{.json,_out.txt}`.

## 3b. Data set (b): PMData BTC5m 2026-11-08..14 tape — the pre-registered evaluation (SIMULATED)

* Order of events: v2 pre-registration pushed 02:50:56Z (`decca1b98`), before any PMData file existed here; the
  window loader `v2_pmdata_eval.py` (sha256 `80d9af7a…efe2a97`, `3b50dc597`) frozen before it was run. Its first
  run settled 0 of 40 windows: `hbt_benchmark.infer_settlement` needs a two-sided mid in the last 10 s and every
  book turns one-sided before the close (the PMData audit shows the same 40/40). **Amendment A1**
  (`v2_pmdata_settle.py`, sha256 `47b98659…412e029899`, `da1ef73fa`, committed before any arm P&L): the final
  applied book with either side (mid, else the lone touch; ≥ 0.85 Up, ≤ 0.15 Down), cross-checked against the
  last-30 s trade VWAP, disagreement = AMBIGUOUS. Result: 40/40 INFERRED_FINAL_BOOK_ONE_SIDED (18 Up, 22 Down),
  40/40 cross-checked, 0 conflicts. Settlement is INFERRED, not venue-confirmed. `v2_sim.py` ran unchanged.
* Fills: CLS + the train-only hazard fill model on tape STEP rows (lane clock 3.5 s + 5.5 s; touch sizes), the
  real controller in the loop, 5 seeds, paired, window-bootstrap 95% CIs (`v2_pmdata_b{.json,_out.txt,
  _windows.json}`).

| arm (40 w) | net $ | matched-pair $ | residual $ | matched ct (inventory growth) | capital $ | net/$ | Δnet/$ vs C | Δnet $ vs C |
|---|---|---|---|---|---|---|---|---|
| C | −0.056 | +0.161 | −0.217 | 6.708 | 6.764 | −0.83c | | |
| B | identical to C (0 of 1,107 EXTEND candidates V < 0) | | | | | | 0 | 0 |
| S | −0.045 | +0.192 | −0.237 | 6.738 | 6.785 | −0.66c | +0.17c [−0.81, +1.08] | +0.012 [−0.054, +0.071] |
| RS | −0.081 | +0.207 | −0.287 | 6.710 | 6.790 | −1.19c | −0.35c [−1.33, +0.52] | −0.024 [−0.088, +0.035] |

S − RS: net/$ +0.53c [−0.72, +1.89], net +0.036 [−0.050, +0.124], matched ct +0.03 [−0.37, +0.41].
**Pre-registered criteria:** S − C CI lower > 0 ✗; Δnet > 0 ✓ (point only); S − RS CI lower > 0 ✗; matched ≥
0.9 × C ✓ (1.004×); ≥ 200 windows ✗ (40). **Not passed; underpowered.** The download budget (≤ 200 files =
≤ 100 windows) cannot reach 200 windows on its own.

## 4. Tests and parity (v2 build)

* **`tests/test_l5_btc5m_completion_gate.py`: 81 passed** — env spelling and arms; model sha, tamper and 3
  malformed variants; **no leakage** (signature check + AST check that the input reader touches only {side, price,
  qty, op, intent, post_only, reason, bid, ask, bid_shares, ask_shares, cost} and that no fill-time, settlement,
  outcome or markout name exists in the module); **research parity on all 321 v2 fixture states** (1e-12 via
  `value()`, ≤ 5e-7 report rounding via the executor path); V-not-P ranking; V ≥ 0 at/below the bid; frozen S
  tiers; candidate kinds (OPEN never blocked); never adds/resizes/reorders over 3,000 random decisions; executor
  OFF / SHADOW == OFF / ON blocks only a V < 0 extension / ALTERNATE-C == OFF / bad model, import failure or
  internal error == OFF; the image ships the module; the STEP line is unchanged when OFF.
* **Related suites:** execution, runner, open-offset, image deps, no-avg-down, and step-log-eval, plus the gate:
  **467 passed**.
* **decide() byte parity:** R2, 24,000 states. The v2 tree output sha `5abf85f5…` is identical to base
  `dd840d06c`, and the controller diff is 0 lines (`decide_parity_v2_out.txt`).
* **Executor byte parity** (200 simulated windows, 11,000 steps): base rerun, unset, misspelled, SHADOW, ALT-C
  and **ON** are **all identical** to base; SHADOW valued 3,075 candidates (544 OPEN, 2,531 EXTEND), 0
  unavailable, 0 with V < 0; 0 invariant violations (`exec_parity_v2_out.txt`).
* **Full suite** (same container, sparse checkout, sequential): base `dd840d06c` 27 failed / 24,707 passed / 28
  skipped / 1 xfailed / 14 errors; **v2 `a2e13f742` 27 failed / 24,788 passed / 28 skipped / 1 xfailed / 14 errors;
  failing and erroring test IDs identical (41/41)**; +81 passed = the gate tests (`full_suite_v2_out.txt`).

## 5. What would decide it (pre-registered, v2 §4–5): new data only

1. **(b) PMData BTC5m tape:** 40 windows evaluated (§3b), not passed and below the 200-window minimum. More
   PMData windows (another ≥ 160, i.e. ≥ 320 more downloads, beyond the free budget) are the cheapest way to a
   decisive (b) run: rerun `v2_pmdata_settle.py` unchanged on the larger directory.
2. **(c) Forward recorder tape** once the BTC5m event-tape capture (default-off package `a816dd471`) is deployed.
   This is SIMULATED.
3. **(a) Live windows** only after S passes on (b) or (c).
   * Then: ON with ALTERNATE, inside the shared room R ≈ $0.389, sequential after the sports edge-taker.
   * S must first be built into the controller under a new freeze.
4. **The deeper re-quote (level choice) cannot be evaluated** until a bounded depth-fill measurement exists,
   because OPEN and EXTEND were only ever placed at the touch.

**Shadow mode (orders off).** `L5_SHADOW_ONLY` (default "1") + `GATE=SHADOW` already values every OPEN candidate
on the STEP line, but with orders off nothing fills, the window stays flat and **no EXTEND state ever arises**.
Valuing extensions in shadow needs a paper-inventory layer (fills simulated from the live book with the same CLS
fill model, a per-window paper ledger, paper inventory logged on the STEP line) — new, default-off, not built
here. No service was touched.

## 6. Post-only rejects (existing evidence; `postonly_requote_out.txt`)

Current build: 486 of 1,594 post-only orders rejected (30.5%; 84% book moved onto our price). After a reject the
own-price side mid at +30 s is **−2.1c [−3.3, −0.8]**; a re-quote one tick behind would have filled 77% at
**−7.2c/contract settled [−11.7, −2.5]** (EXTEND −6.6c, OPEN −6.8c, COMPLETE −11.1c); the controller already
re-prices a median 4 ticks lower. **Recommendation: no reject-aware re-quote** — the reject screens out adverse
selection.

## 7. Limits

n_grow orders fills by order creation time. The CLS under-places vs live (10.9–11.9 vs 15.8–18.4 orders/window),
so simulated totals are descriptive. PMData settlement is inferred (A1). The v1 block-rate description
(`historical_block_rate_out.txt`, 32.4% of EXTEND placements) used leaky v1 features and is superseded.
