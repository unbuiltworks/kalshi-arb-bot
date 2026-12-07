# L5 integration matrix, merge sequence and BTC5m hybrid economics verdict

Date 2026-12-07. Offline only: no deploy, no Railway variable change, no order.
Branch `dev/l5-btc5m-hybrid-econ` = `release/l5-btc5m-commodity-rc` 09db3e8f4
+ merge `dev/l5-fill-markout-calibration` 08688e1bf (contains hybrid shadow bb7f6726b)
+ merge `dev/l5-btc5m-lifecycle-forfeit-fix` 2ba39fc56 (merge commit 69db2d352)
+ the offline economics engine (d718083f1). **No `src/` change on top of the merges.**

`dev/l5-btc5m-hybrid-act` was **not** created: the economics below do not justify an
act path (deliverable 3 is conditional on deliverable 2).

## 1. Capability matrix

Legend: Impl = code exists; Wired = it can change a real venue order in `Btc5mExecutor`;
Tested = unit/E2E tests exist; Deployed = in the live release 09db3e8f4.

| capability | Impl | Wired into real order path | Tested | Deployed | where (branch SHA, file:line) |
|---|---|---|---|---|---|
| shared payoff engine (outcomes / lock price / buy plan) | yes | yes (straddle + completion use it) | yes | yes | release 09db3e8f4 `src/pmus_l5_payoff.py:94,131,156`; extended (best_bid, maker plans) on bb7f6726b `src/pmus_l5_payoff.py:309` |
| calibrated conditional acceptance / fill / joint | analysis lib only | **no** | yes (`tests/test_l5_calibration_lib.py`, `tests/test_l5_btc5m_hybrid_act_econ.py`) | no | 08688e1bf `analysis/l5/calibration/calib_lib.py:49-168`, `calibrate.py`; used by d718083f1 `analysis/l5/btc5m_hybrid_act/econ.py:56` (attempt-level, joint ratio, no independence default) |
| maker retention / replenishment + inventory skew | partial: replenish ledger and requote ticks exist; skew only in shadow engine + econ arm | replenish/requote yes; skew **no** | yes | replenish yes | release `src/l5_replenish.py:103`, `src/l5_btc5m_execution.py:1529` (`straddle_requote_ticks`); skew: bb7f6726b `src/l5_hybrid_shadow.py:194` (shadow), d718083f1 `econ.py:105` |
| queue / latency / partial-fill model | partial: queue-measurement experiment + deadline store; latency only bounded (STEP utc stamped after submit); partials UNSUPPORTED (0 partials in 1,087 accepted) | queue-measurement cancel cutoff yes; model no | yes | yes (experiment, off unless armed) | release `src/l5_queue_measurement.py:77,92,235`; findings 08688e1bf `CALIBRATION.md` s.1, s.6 |
| lag-aware fair value | analysis only (fair = mid + beta(p_up - mid), beta fit train-day = **0.043**) | no | yes (econ tests) | no | d718083f1 `econ.py:59-79`; lead/lag measured 08688e1bf `CALIBRATION.md` s.6 |
| selective offensive taker entry / growth | shadow (bb7f6726b) + HYPOTHETICAL econ arm | **no** | yes (shadow E2E) | shadow code shipped? no (not in 09db3e8f4) | bb7f6726b `src/l5_hybrid_shadow.py:194` (`evaluate`), `src/l5_btc5m_hybrid_shadow.py:221`, hook `src/l5_btc5m_execution.py:4302-4321` (env `L5_BTC5M_HYBRID_SHADOW`, report only) |
| taker completion | yes | yes | yes | yes | release `src/l5_taker_completion_policy.py`, `src/l5_defensive_completion.py` |
| hold / reduce / lock-grow | shadow classification only | no | yes | no | bb7f6726b `src/l5_btc5m_hybrid_shadow.py:98,147` (`_classify`, `classify`) |
| actual gross fees rounded to the cent | yes (`cents=True`); 4-dp mode still selectable and over-charges | yes in completion pricing | yes | yes | release `src/pmus_fees.py:221` (`_fee(..., cents=)`); fee theta reader bb7f6726b `src/l5_btc5m_hybrid_shadow.py:81`; audit 08688e1bf `CALIBRATION.md` s.5 |
| sports whole-plan reward ledger | yes | sports path only (diagnostic, no action mutation) | yes | no (sports RC lineage) | `dev/l5-sports-reward-accounting` **now ddf2a6b77** (moved from 704c3d684: +1 doc commit `docs/L5_HYBRID_INTEGRATION_ACCEPTANCE.md`); `src/pmus_rn1_adaptive_size.py:369`, `src/pmus_fill_ledger.py:100`, `src/kalshi_reward_economics_chain.py:353`; act scopes on `release/pmus-sports-hybrid-act-rc` 692a3f64a |
| unified risk budget | yes, `L5_RISK_BUDGET_MODE` off/shadow/enforce, default off | report-only hook in BTC5m step | yes (`tests/test_l5_risk_budget.py`) | no | 8f019fef6 `src/l5_risk_budget.py:37`, hook `src/l5_btc5m_execution.py:3748-3753` |
| lifecycle fixes (forfeit root cause, bounded 15 s first-window start, strict ledger persistence) | yes | yes | yes (~50 tests: `tests/test_l5_btc5m_lifecycle_e2e.py`, `..._first_window.py`, `..._ledger_persist.py`) | **no** (09db3e8f4 predates it) | 2ba39fc56 `src/l5_btc5m_lifecycle.py:465,545,563,617`, `src/l5_btc5m_runner.py`; b42a4b641 ledger persistence |
| gold / silver commodity reference | yes | yes (asset spec / registry) | yes | no | 329bc7631 `src/l5_commodity_reference.py`, `src/l5_series_registry.py` |

## 2. Conflicts (real trial merges, `git merge` / `git merge-tree`)

| merge onto 09db3e8f4 (+ previous rows) | result |
|---|---|
| `dev/l5-fill-markout-calibration` 08688e1bf (superset of bb7f6726b) | clean |
| `dev/l5-btc5m-lifecycle-forfeit-fix` 2ba39fc56 | clean (auto-merge `src/l5_btc5m_runner.py`) |
| `dev/l5-unified-risk-budget` 8f019fef6 (1 behind release) | clean |
| `dev/l5-commodity-trading-path-rc` 329bc7631 (after risk budget) | clean |
| `dev/l5-sports-reward-accounting` ddf2a6b77 / `release/pmus-sports-hybrid-act-rc` 692a3f64a | **41 conflicted paths**: separate lineage (~650 ahead / 2,511 behind the BTC5m release). Includes `src/l5_hybrid_shadow.py`, `src/l5_live_execution.py`, `src/l5_live_authorization.py`, `src/l5_faithful_translation.py`, `src/l5_decision_observability.py`, several Dockerfiles and probe scripts |

Smallest merge sequence for the BTC5m hybrid: **09db3e8f4 -> 08688e1bf -> 2ba39fc56** (done, conflict-free).
Regression parity on d718083f1 (full serial suite, 18 min): 62 failed + 26 errors, all in the base list (`base_suite.txt.ids`); 0 new, 3 base failures now pass. 24,785 passed.

Optional, also conflict-free: -> 8f019fef6 -> 329bc7631. Sports must **not** be merged into the BTC5m line;
the only shared file that matters is `src/l5_hybrid_shadow.py` (diverged in both lineages): reconcile it
inside sports RC4 (`dev/pmus-sports-hybrid-rc4`, other agent) by taking the BTC5m-side engine as the
base, not by merging lineages.

Image: every `src/` module copied by `deploy/l5_btc5m_live/Dockerfile` on the merged tree imports
`src.l5_btc5m_runner`, `src.l5_btc5m_hybrid_shadow`, `src.l5_btc5m_lifecycle` in an isolated copy
(checked); no COPY or pin change was needed because no new `src` module was added.

## 3. Economics (held-out, causal) - `analysis/l5/btc5m_hybrid_act/econ.py` -> `econ_result.json`

Fit on 2026-12-04 only: maker fill per **attempt** at the touch (rejection = no fill) UP 199/369,
DOWN 159/384 (Beta posterior); joint via measured ratio 1.125 [1.02, 1.23]; maker adverse 0.0233
[0.012, 0.036]/share charged once (fills drawn path-independently; terminal value from the real
path); taker fills executed CAUSALLY at the **next** step's ask only if <= the decision limit and
within touch size, gross fee rounded to the cent (theta 0.095), no extra drift (no double count);
lag-aware fair beta 0.043. No rewards. Per-side cap 6 clips. 40 parameter draws (20 on Nov-12),
window bootstrap. Every eligible window counts, HOLD/skip = 0.

Live clip q = 0.05 share (fees round to $0). USD per eligible window.

| tape | arm | net/window [95% CI] | 1-sided LB | paired vs straddle | p5 / worst window | max DD (mean) | fills/win (taker) | traded | end unmatched | peak capital |
|---|---|---|---|---|---|---|---|---|---|---|
| A Dec-05 held-out, 55 w, MTM proxy | HOLD | 0 | 0 | +0.0092 | 0 / 0 | 0 | 0 | 0% | 0 | 0 |
| | straddle | **-0.0092** [-0.0115, -0.0068] | -0.0112 | - | -0.042 / -0.107 | -0.56 | 11.6 (0) | 99% | 0.001 | 0.28 |
| | maker hybrid | -0.0004 [-0.0010, +0.0002] | -0.0009 | +0.0088 [+0.0064, +0.0112] | -0.008 / -0.043 | -0.045 | 0.44 (0) | 17% | 0.002 | 0.008 |
| | taker hybrid (HYPOTHETICAL) | -0.0004 [-0.0012, +0.0003] | -0.0010 | +0.0088 | -0.007 / -0.058 | -0.043 | 0.47 (0.05) | 17% | 0.002 | 0.009 |
| A decisive only, 8 w | straddle | -0.0106 [-0.017, -0.003] | | - | | | | | | |
| | maker hybrid | -0.0029 [-0.006, -0.0006] | | +0.008 [-0.001, +0.016] | | | | | | |
| | taker hybrid | -0.0031 [-0.008, -0.0004] | | +0.008 | | | | | | |
| B Nov-12, 187 w, **true outcomes**, no depth | straddle | **-0.0103** [-0.0111, -0.0094] | -0.0110 | - | -0.030 / -0.089 | -1.93 | 12.0 (0) | 100% | 0 | 0.30 |
| | maker hybrid | +0.0005 [-0.0009, +0.0019] | -0.0006 | +0.0107 [+0.0092, +0.0124] | -0.020 / -0.074 | -0.16 | 1.98 (0) | 52% | 0.005 | 0.039 |
| | taker hybrid (HYPOTHETICAL) | +0.0001 [-0.0012, +0.0016] | -0.0009 | +0.0104 | -0.021 / -0.081 | -0.19 | 2.02 (0.31) | 52% | 0.005 | 0.041 |

Sensitivity q = 1 share (fees bite, $0.02 at p=0.5): straddle -0.18 / -0.21 per window; maker hybrid
-0.007 [-0.019, +0.004] (A), +0.009 [-0.017, +0.038] (B); taker hybrid -0.009 (A), -0.002 (B).
Adding selective taker entry/completion **lowers** net vs maker-only on every tape and size.

Unsupported (reported, not zeroed): taker-entry adverse selection beyond the real path and
path-conditional maker fill (no BTC trades tape); depth beyond the touch (Dec) / any depth
(Nov-12); Dec settlement (MTM proxy; 8 decisive windows); BTC rewards; taker theta 0.095 vs 0.11.

### Verdict

**No variant is economically justified.** Against the predeclared criteria in
`analysis/l5/btc5m_hybrid/COMPARISON_AND_LIVE_TEST.md` (arm mean > 0 with one-sided 95% LB > 0, and
arm - control > 0 with LB > 0) every hybrid arm fails (a) on every tape; it passes (b) only because the
current straddle is reliably negative (-0.9 to -1.0 c/window at live clip, LB < 0 on both tapes,
including true outcomes). The best evidence-supported action is therefore **stop the straddle (HOLD)**;
the maker-only hybrid is indistinguishable from HOLD, the selective-taker hybrid is no better and
rests on the unsupported taker adverse-selection input. The lag-aware fair adds almost nothing
(beta 0.043: the reference lags the book). No act path, no live campaign proposal (deliverable 5
not drafted).

### Smallest blocker and what was done offline

Blocker: **a BTC5m trade tape (prints with aggressor side) aligned with the authenticated depth
book and true settlement for the same windows.** Without it, path-conditional maker fills and
taker-entry adverse selection - the two inputs that decide the sign - stay UNSUPPORTED. Recording it
is a change to an existing recorder, not done here (no new services, no deploy).
Done offline now: the merged consolidation base (conflict-free), the reusable held-out causal
economics engine with tests (`tests/test_l5_btc5m_hybrid_act_econ.py`), this matrix. Reproduce:
`python analysis/l5/btc5m_hybrid_act/econ.py` (~25 s).
