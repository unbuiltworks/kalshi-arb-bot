# BTC5m STEP-log evaluator logging (`L5_BTC5M_STEP_LOG_EVAL`), 2026-12-05

**Status:** code complete on local branch `l5-btc5m-next`, tip **`6cb21dc63`**, on top of release `8f2cbe6f6`:
- `68d9da418`: first version.
- `6cb21dc63`: review fixes and compact form.

The branch is not pushed. It is **not deployed**. Using it needs a separate release that the owner approves. No release has been prepared. The running campaign (`l5-btc5m-live`, release `8f2cbe6f6`) and its variables were not touched. No orders were placed.

**Purpose.** Live campaigns should record the evaluator's verdict and the A/B arm as they were at each step. Today they are reconstructed offline from the slug and the STEP state. Risk change: none. The switch is report-only.

## 1. What it logs

`L5_BTC5M_STEP_LOG_EVAL=YES` adds three keys to every `L5_BTC5M_STEP` line. The value must be exactly `YES`; surrounding whitespace is ignored. Unset, or any other value (`yes`, `1`, `ON`, `SHADOW`, ...), leaves the line byte-for-byte as it is on the release.

| Key | Content | Null when |
|---|---|---|
| `action_eval` | The evaluator's verdict for that step, in compact form (schema `"v": 1`). | The executor did not evaluate that step: `L5_BTC5M_ACTION_EVAL` is not `SHADOW`, or the step did not reach the straddle decision. |
| `no_avg_down_arm` | `{mode, arm G/C, on, tol, window_index}` | The guard is off. |
| `lock_grow` | `{mode, arm A/B, on, window_index, min_usd, dip_usd}` | Lock-and-grow is off. |

**Compact `action_eval` (v1).** This is what an offline analyst needs:
- `fair`, `worst_before`, `n_candidates`, `n_positive`, `blocked_positive`, `hard_blocked_guarantee`, and `why` / `error` when set.
- `best`: the evaluator's chosen action. It includes `chosen_for` when the risk tie-break chose it.
- `best_guarantee` and `lock_growing`.
- Each of those three candidates carries:
  - `kind`, `side`, `px`, `qty`, `pf` (fill probability), `ev`, `worst_after`;
  - `src`: value by source `{trade, reward, rebate, cont, naive}`;
  - `risk`: risk if filled `{d_guar, guar_after, exp_d_guar, d_es, d_var, capital, d_unm}`;
  - `hard` / `static`: the blocks that apply, and `cont` (the continuation cell) when credited.
- `top`: the three best feasible actions, with `kind`, `side`, `px`, `qty`, `ev`, `worst_after`, `d_guar` and their blocks.

Decimal strings are normalised: trailing zeros are dropped, with at most 8 decimal places. A test checks every risk and value-by-source figure against the evaluator's own output over 200 evaluations, to within 1e-8.

The controller's actual decision is already on the line (`action`, `why`, `placed`, `cancelled`), so evaluator-vs-controller can be compared step by step.

## 2. Review of `68d9da418` and what `6cb21dc63` changes

| Requirement | `68d9da418` | `6cb21dc63` |
|---|---|---|
| Never raises into trading | `step_log_eval_fields` could not raise. But it put the executor's dicts **by reference** into the STEP line, and `emit` (`json.dumps(sort_keys=True)`) and the `_log` call are not inside any try block. A block with mixed-type keys or a cycle would raise in the trade loop after the step's orders were placed. The exception would leave `trade()`, and `Session.run()` would then skip `close()`, the window's cancel-by-id. No current executor block has such keys; the defect was latent. | Each block is built inside its own `try`, and so is the whole helper. A block that fails is logged as `{"error": "<type>"}`. Blocks are copied to JSON-safe primitives (str keys; str/int/float/bool/None leaves). Tested with raising mappings, Decimal/NaN/Infinity, tuple keys, sets and objects. A compactor that raises on every step changes no other STEP field and no order (runner test). |
| Changes no decision or order | Correct: it only reads the step report after `ex.step()` has acted. | Unchanged. Nothing is mutated (tested). See §4 for parity. |
| Off when unset or invalid | Correct: exact `YES` only. | Unchanged (9 spellings tested). |
| `YES` with `L5_BTC5M_ACTION_EVAL` unset | The key was omitted, so a line could not show that the switch was on. | **Logs `null`; computes nothing.** The evaluator still runs only where it always has: inside `decide()`, only under `SHADOW`. Order flow is therefore identical with or without the switch. A test asserts `l5_action_value.evaluate` is never called and `action_eval` is null on every line. |
| Line size | Executor summary is about 3.1 KB per step. | Compact form is about 1.2 KB (§3). |

**Tests:**
- `tests/test_l5_btc5m_step_log_eval.py` has 27 tests (20 on `68d9da418`, now rewritten for the new behaviour).
- They include runner-level runs in the straddle path with the evaluator on. Every STEP line carries `v1`, and every other STEP field matches the same run with the switch off.

## 3. Cost and line size

### Per-step CPU cost

Measured on 12,000 recorded states (`decide_eval_cost.txt`) and 948 real STEP lines from 1500z–1655z (`step_line_size_and_cost.txt`).

| What | When in the step | Added ms p50 | p99 | max |
|---|---|---|---|---|
| `L5_BTC5M_ACTION_EVAL=SHADOW`: the evaluator inside `decide()` (release behaviour, not changed here) | **before** submission | 1.85 | 5.74 | 12.9 |
| `L5_BTC5M_STEP_LOG_EVAL=YES`: building the blocks plus the extra serialisation | **after** the step's orders were placed | **0.10** | **0.20** | 0.84 |

- The logging switch never delays a submission. It adds about 0.1 ms to the 5 s step.
- The evaluator's ~2–6 ms before submission is the cost of `SHADOW` already measured for `8f2cbe6f6`. It is small next to the 0.5–2 s sequential submission latency found in the post-only study.
- `decide()` alone: p50 0.16 ms, p99 0.32 ms.

### STEP line size

Real 1500z–1655z STEP lines, with the blocks built from each STEP's replayed state:

| Form | p50 | p99 | max | Per window (~55 STEPs) |
|---|---|---|---|---|
| Today (switch off) | 2,267 B | 2,875 B | 3,189 B | 88 KB |
| `68d9da418` (full executor summary) | 5,467 B | 6,563 B | 6,906 B | 209 KB |
| **`6cb21dc63` compact** | **3,453 B** | **4,187 B** | **4,536 B** | **135 KB** |

Railway already carries `SESSION_REPORT` lines of 14–34 KB (p50 14.3 KB, max 34.1 KB in the 1500z logs). The largest compact STEP line is about 13% of the largest line that already gets through. The monitor's pull A (limit 80 per window) grows from about 90 KB to about 135 KB.

## 4. Parity and regression

All runs are on `6cb21dc63`.

**`decide()` parity.** `scripts/l5_btc5m_eval/release/parity_driver.py` was run over the same 12,000 states in 5 configurations: R2, R2_NEWOFF, R2_GUARD, R2_GUARD_EVAL and R2_EVAL. Each configuration was run on release `8f2cbe6f6`, and on the tip with the switch unset and with `YES`. **All 15 comparisons are byte-identical, 12,000/12,000** (identical SHA-256 per configuration). With `YES`, removing the `action_eval` key leaves R2 vs R2_EVAL and R2_GUARD vs R2_GUARD_EVAL identical, so the evaluator changes no decision. `parity_compare.py` on a mapped directory gives the same result, and the guard A/B effect still differs by design. Files: `parity_12000_states.txt`, `parity_compare_mapped.txt`.

`decide()` cannot see the switch: it is read only in the runner. Runner-level neutrality is covered by the tests: the same scripted windows, switch off vs on, give the same orders and the same STEP fields apart from the three keys. This holds in the guard/lock-and-grow configuration and in the straddle path with the evaluator on.

**Tests:**
- `pytest tests/ -q -k "btc5m or action_value"`: **2,668 passed** (2,661 before, plus the new tests). File: `regression_btc5m_action_value.txt`.
- Full `pytest tests/ -q` (17 min): **24,649 passed, 27 failed, 14 errors**. All 41 failures and errors were already there. The same 17 test files on release `8f2cbe6f6` produce the identical failed/error set: gemini, chain, PMUS auth/lineage and late-favorite tests. None is a btc5m, action_value or runner test. File: `regression_full.txt`.

## 5. Monitor: LOGGED first, REPLAYED only as fallback

`scripts/l5_btc5m_eval/live/campaign_monitor.py` changes:

- **Evaluator verdict.** When a STEP carries a usable `action_eval`, the monitor uses it, labelled **LOGGED**. It reads both the compact v1 form and the full form from `68d9da418`.
- **Replay as a cross-check.** The monitor also replays the same step and prints `logged vs replayed evaluator (same STEP): agree n/N`, with the fields that differ. The comparison covers the best action, the best guarantee and the hard-blocked counts.
- **Fallback.** A null or `{"error"}` block falls back to **REPLAYED** and is counted. `--no-eval` now disables only the replay; LOGGED verdicts are still used.
- **Arm and modes.** The A/B arm, the lock-preserve floor and the guard anchors come from the logged blocks when present (arm source `LOGGED`). Otherwise they come from the slug and `--lock-grow` (`SLUG`). A logged arm that contradicts the slug is printed.

**Check.** `scripts/l5_btc5m_eval/live/test_campaign_monitor_logged_eval.py` builds two scripted windows. Their logged verdicts are computed from the true state the generator tracks, using the controller's own `trajectory_floor`. The script runs as `python3 -I ... --worktree PATH` or under pytest.

| # | Check | Result |
|---|---|---|
| 1 | Every logged step is used as LOGGED | ALL PASS (compact form on `wt-next`; full form on `wt-navd`) |
| 1 | Logged vs replayed agree | 19/19 |
| 2 | With the blocks stripped, the REPLAYED-only run gives the same agreement figures | ALL PASS |
| 3 | Null and error blocks fall back to REPLAYED | ALL PASS |
| 4 | A perturbed `best_guarantee.px` is reported | ALL PASS |
| 5 | The logged arm is used, and a contradicting arm is reported | ALL PASS |
| 6 | `--no-eval` still uses LOGGED | ALL PASS |

File: `monitor_logged_vs_replayed_fixture.txt`.

**1500z–1655z reproduction.** It is unchanged and byte-identical to the previous monitor: A −0.0421, B −0.0684, total −0.1105 REALIZED. File: `monitor_1500z_reproduction.txt`.

**Reading a live logged-vs-replayed rate.** On live data the evaluator sees the executor's own resting orders and ledger. The replay rebuilds them from the log: it omits same-step cancels, cancels still in flight, fees and the 8-order cut. A live agreement below 100% therefore measures how good the replay is, which is information the monitor could not get before.

## 6. Variables for a future campaign (on a release containing `6cb21dc63`)

| Variable | Value | Effect |
|---|---|---|
| `L5_BTC5M_STEP_LOG_EVAL` | `YES` | Logs the three blocks on every STEP. Without the next variable, `action_eval` is null and only the arms are logged. |
| `L5_BTC5M_ACTION_EVAL` | `SHADOW` | Runs the evaluator in `decide()`: 1.85 ms p50 / 5.7 ms p99 before submission; never changes an order. Needed for non-null `action_eval`. |

**Close set.** Add both variables as `""`.

**Live pass criteria:**
- every STEP line carries the three keys;
- `action_eval` is non-null on straddle-path steps;
- no `{"error"}` blocks;
- the arm source is `LOGGED` with no slug mismatch;
- the monitor reports the logged-vs-replayed rate.

There is no expected $/day. This is observability.

**Release.** It needs a separate owner-approved release of `l5-btc5m-next`. Restore it from the bundle below onto `8f2cbe6f6`. No release branch push and no deployment were prepared, and the running campaign's release `release/l5-btc5m-recovery-rc5` was not touched.

## 7. Evidence (`reports/evidence/step_log_eval_20261205/`)

- **Branch:**
  - `l5-btc5m-next_8f2cbe6f6..6cb21dc63.bundle`: verified, and restored into a fresh repo holding only `8f2cbe6f6`; the restored tree equals the tip.
  - `l5-btc5m-next_8f2cbe6f6..6cb21dc63.patch`: `git am` onto `8f2cbe6f6` is clean and gives the same tree.
  - `bundle_verify.txt`: SHA-256 of both files.
  - `cumulative_diffstat.txt`.
- **Parity:** `parity_12000_states.txt`, `parity_compare_mapped.txt`, `parity_table.py`.
- **Cost and size:** `decide_eval_cost.txt` / `.py`, `step_line_size_and_cost.txt` / `.py`.
- **Tests:** `regression_btc5m_action_value.txt`, `regression_full.txt`.
- **Monitor:** `monitor_logged_vs_replayed_fixture.txt`, `monitor_1500z_reproduction.txt`.
