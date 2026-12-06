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
* **Value-tiered sizing (S) is not distinguishable from same-volume random reallocation in-sample** (§3). Under
  the owner's rule (new data only, freeze first) **no live A/B package is drafted**; §5 lists what would change it.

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

## 3. In-sample description of the frozen v2 arms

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
* **Full suite (same container and sparse checkout):** FULL_SUITE_RESULT

## 5. What would decide it (pre-registered, v2 §4–5): new data only

1. **(b) PMData BTC5m tape, 8–14 Nov,** once the free API key exists.
   * Convert it to STEP books, then run `v2_sim.py --windows new:<list>`. This is SIMULATED.
   * At about 2,000 windows it exceeds the 200-window minimum many times over.
   * **This is the cheapest decisive input. The owner action is the key.**
2. **(c) Forward recorder tape** once the BTC5m event-tape capture (default-off package `a816dd471`) is deployed.
   This is SIMULATED.
3. **(a) Live windows** only after S passes on (b) or (c).
   * Then: ON with ALTERNATE, inside the shared room R ≈ $0.389, sequential after the sports edge-taker.
   * S must first be built into the controller under a new freeze.
4. **The deeper re-quote (level choice) cannot be evaluated** until a bounded depth-fill measurement exists,
   because OPEN and EXTEND were only ever placed at the touch.

**Shadow mode (orders off).** `L5_SHADOW_ONLY` (default "1") plus `GATE=SHADOW` already logs V for each OPEN
candidate. With orders off nothing fills, so the window stays flat and **no EXTEND state ever arises**. Valuing
extensions in shadow needs paper inventory:

* simulated fills from the live book, using the same CLS fill model;
* a per-window paper ledger;
* the STEP line logging paper inventory next to the real one.

That is the recorder (c) path plus a paper-fill layer in the runner. It is a new, default-off change and is not
built here. No service was touched.

## 6. Post-only rejects (existing evidence; `postonly_requote_out.txt`)

* On the current build, 486 of 1,594 post-only orders were rejected (30.5%). 84% of those were cases where the
  book moved onto our price.
* After a reject, the own-price side mid at +30 s was **−2.1c [−3.3, −0.8]**.
* A re-quote one tick behind would have filled 77%, at **−7.2c/contract settled [−11.7, −2.5]**. By role:
  * EXTEND −6.6c;
  * OPEN −6.8c;
  * COMPLETE −11.1c (+30 s −10.5c).
* The controller already re-prices a median 4 ticks lower.

**Recommendation: no reject-aware re-quote.** The reject screens out adverse selection.

## 7. Limits

* n_grow orders fills by order creation time.
* The CLS under-places relative to live (10.9–11.9 vs 15.8–18.4 orders per window), so simulated totals are
  descriptive.
* The v1 historical block-rate description (`historical_block_rate_out.txt`: 32.4% of EXTEND placements) used the
  leaky v1 features and is superseded.
