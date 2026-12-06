# BTC5m execution latency: instrumentation, four bottleneck fixes (default-off), before/after, retest — 2026-12-06

Research and code only. No Railway access, no order, no credential, no PR, no worktree-branch push, **zero PMData
downloads**. Latency "after" numbers are SIMULATED (live code on a simulated clock against a mock venue); every P&L
is SIMULATED replay; nothing is shadow, live, filled, settled or realized. **No production change is proposed
without approval**; the deployment package below is NOT AUTHORIZED.

## 1. Code (worktree `/home/user/wt-latency2`, branch `l5-btc5m-latency`, base dd840d06c, not pushed)

| commit | content | flag (all default-off) |
|---|---|---|
| 81415f4bf | whole-order-plan evaluator integrated (reporting/shadow only; PS1 selector NOT included) | — |
| 6b08a893c | STEP_LOG_EVAL schema 2 keeps `worst_if_filled` (order-plan review D3) | — |
| e2370bf39 | 1/4 timing instrumentation: per-step marks, per-request class n/wait/RTT/429, limiter tokens, account reads vs reuses, venue create/insert/fill times, `L5_BTC5M_LATENCY_WINDOW` | `L5_BTC5M_LATENCY_LOG=YES` |
| 910b8ade7 | 2/4 WS wake replaces the fixed 5 s sleep with an event wait (max = old timeout, debounce ≥ 1 s, waits for limiter tokens, same `gates()`+`ex.step()` path); frame observer reads `book.state` (no `snapshot()` under the book lock); private order stream only kicks the wake | `L5_BTC5M_WS_WAKE=FILL\|FILL_BOOK`, `_DEBOUNCE_S`, `_MIN_TOKENS`, `L5_BTC5M_PRIVATE_WS=YES` |
| 5783bb032 | 3/4 account-state reuse within one step (age ≤ 1.0 s, ceiling 2.0; invalidated at step start, fill, cancel send, uncertain/unknown result; buying power less prepared-unsent notional) | `L5_BTC5M_ACCOUNT_REUSE=YES`, `_MAX_AGE_S` |
| 1436f16ac | 4/4 concurrent submission of independent legs (≥ 2 post-only BUYs on distinct sides, no taker/recovery): all checks, claims, reservations and fsync'd NEW rows BEFORE any send; together only if limiter tokens ≥ 2·n; a raising leg → SUBMIT_UNCERTAIN + halt, unsent rows closed; limiter made thread-safe (RLock), rps/burst unchanged | `L5_BTC5M_CONCURRENT_LEGS=YES` |

Bundle `l5_btc5m_latency.bundle` + `l5_btc5m_latency.patch` (dd840d06c..1436f16ac) in
`reports/evidence/btc5m_latency_20261206/`.

## 2. Parity and regression

* `decide()`: controller file byte-identical base/tip (sha256 95f4d29a792db07c); no controller diff.
* Executor (`lat_parity_out.txt`, 150 windows × 55 steps = 8,250 steps, 617 submissions, live straddle params):
  base vs base rerun, base vs tip flags-off, base vs tip with instrumentation on: **0 differing steps** (sha256 of
  submissions + cancels + full step report). Reuse / concurrency / both: identical orders, cancels and refusals at
  every step; account reads 1,234 → 848 with reuse; 193 two-leg steps, all 193 sent together with concurrency.
* Runner: STEP lines byte-identical with every flag off and a waker installed (`test_session_steps_are_unchanged…`).
* Full suite (`suite_compare.txt`): base 26 failed / 14 errors / 24,708 passed; tip 26 / 14 / 24,819 passed;
  **failing IDs identical (40)**. 138 new/changed tests pass. Watchdog / series-registry files untouched.
* One defect found and fixed by the suite: splitting `_place` broke three source-structure guards
  (`test_l5_taker_pair_completion`); `_place` again holds every check in order (`send=False` stops before the send).

## 3. Safety proofs (tests in `tests/test_l5_btc5m_{latency_log,latency_wake,account_reuse,concurrent_legs}.py`)

* **Reservations**: every order still takes `RESV.reserve` before its send; reuse never covers RESV; concurrent legs
  are both reserved and on disk before either submit starts (asserted inside the venue's submit).
* **Account-wide exposure**: 40-seed property test — identical decisions with reuse/concurrency vs fresh reads, and
  own ≤ cap, own + foreign ≤ cap whenever a placement is made (144 placements, 31 two-leg steps). One bounded
  relaxation, documented and tested: a FOREIGN order appearing between two placements of one step (≤ max age) is
  seen at the next read, not the second placement.
* **Exact-order reconciliation**: fills are booked only from exact order reads; the private stream and print
  events only wake the loop. **Fail-closed**: a raised leg halts the ledger; wake errors fall back to the plain sleep.
* **Limiter**: limits never raised; reuse reduces requests; event steps wait for tokens.

## 4. Before / after latency (SIMULATED harness `lat_harness.py`, 89 cadence-TRAIN windows, seconds p50/p90/p99)

Live code (runner Session + executor) on a sim clock; mock venue replays the recorded PMData book, charges each request
a lognormal RTT (median 0.12 s, calibrated so simulated BEFORE 1st-order p50 ≈ live 0.48) through the real limiter,
fills on trade-through, rejects a post-only buy that crosses on ARRIVAL. CTRL = live controller workload (≤ 1 order
per step); PAIR = synthetic opposite leg added to single-leg opens (exercises the 2nd-order path).

| metric | live before (audit) | sim BEFORE | sim REUSE+CONC | sim AFTER (all: FILL wake+reuse+conc) | sim FILL wake+reuse, min 4 tokens |
|---|---|---|---|---|---|
| step cadence (CTRL) | 5.18 / 6.98 / 9.46 | 5.00 / 5.55 / 6.06 | = BEFORE | 5.00 / 5.48 / 6.06 | 5.00 / 5.49 / 6.02 |
| step → venue, 1st order (PAIR) | 0.48 / 1.57 / 8.84 | 0.49 / 1.64 / 1.76 | 0.49 / 1.63 / 2.99 | 0.55 / 3.33 / 4.04 | 0.53 / 1.67 / 1.93 |
| step → venue, 2nd+ order (PAIR) | 2.01 / 4.31 / 12.83 | 1.67 / 2.42 / 3.33 | **0.74 / 1.26 / 3.26** | 0.77 / 4.02 / 4.41 | 0.77 / 3.18 / 3.59 |
| step → cancel at venue (CTRL) | (sent→venue 0.165 / 0.237 / 0.757) | 0.19 / 0.26 / 0.61 | = BEFORE | 0.19 / 0.26 / 0.57 | 0.19 / 0.27 / 0.55 |
| fill detection (CTRL) | 4.69 / 6.27 / 6.58 | 3.76 / 5.07 / 5.24 | = BEFORE | **0.19 / 0.99 / 1.37** | 0.98 / 2.32 / 2.70 |
| fill detection (PAIR) | | 4.28 / 6.20 / 6.74 | 3.89 / 5.16 / 5.54 | 0.37 / 1.40 / 5.52 | 1.52 / 2.85 / 6.17 |
| requests/window p50 (max), PAIR | 77.5 p50 | 101 (215) | 90 (183) | 113 (251) | 104 (257) |
| limiter wait s/window, PAIR | | 7.5 | 1.6 | 7.5 | 3.6 |

Budget: 1.5 rps × 300 s + 4 = 454 tokens/window; every config stays below it. FILL_BOOK (wake on every touch
change) gives 1 s cadence but 165 requests/window p50 and 19 s of limiter waits — not recommended.
**Reading**: the four bottlenecks map to (sleep) fill detection p50 −95%, p90 −80% with FILL wake; (duplicate account reads) and
(sequential submission) 2nd-order latency −56% p50 / −48% p90 with reuse+concurrency; (limiter) waits −79% from
reuse. The wake and the order path compete for the same 1.5 rps: all flags together give back the order-path tail
gain (1st-order p90 1.64 → 3.33). The simulated venue's post-only reject share is 11–18%, not live's 32% — rejects
are mostly not latency-driven; harness rejects are timing-only. Nothing here measures live latency;
`L5_BTC5M_LATENCY_LOG` exists to do that.

## 5. Retest (pre-registered `PREREG_latency_v1.md`, sha256 committed + pushed in af7dd1754 BEFORE the run)

Frozen cadence simulator (unchanged), dd840d06c controller, 90 held-out windows (cadence test 30 + order-plan
held-out 60; **disclosed: both previously used as test sets**, none used here for calibration), FAST = OBS/SLOW
with 2nd+ order latency scaled by the harness ratio and reuse token costs, p_top 0.1244 → 0.1106, converted rejects
charged −3.5 c/contract (net_adj). Δ$/window, 98.33% window-cluster CIs. **Decided under the slow pair.**

| hypothesis | SLOW pair Δnet_adj/window | vs control | OBS pair (reported) | verdict |
|---|---|---|---|---|
| H1 acquisition: C_FAST vs C_CUR | −0.00136 [−0.00552, +0.00268]; Δ/$ −0.0093 [−0.0366, +0.0175] | (equal capital) | −0.00165 [−0.00503, +0.00159] | **FAIL** |
| H2 fill-wake replenishment F vs C_FAST | +0.00082 [−0.00135, +0.00289] | vs random steps +0.00023 [−0.00157, +0.00202] | −0.00070 [−0.00259, +0.00124] | **FAIL** |
| H3 depletion cancel E1 vs C_FAST | +0.00014 [−0.00144, +0.00149] | vs random cancel −0.00050 [−0.00167, +0.00057] | +0.00090 [−0.00063, +0.00287] | **FAIL** |

Converted rejects: 0.14–0.22 orders and ≈ 0.09–0.10 fills/window. Faster sending lowered the simulated reject share
(32.3% → 28.0% OBS) and requests (69.7 → 56.5/window) but did not improve net. Nothing is promoted (PS1, E1–E3
stay unpromoted per instruction); no re-tuning on these windows.

## 6. Recommendation and disarmed package

* Worth deploying first: **`L5_BTC5M_LATENCY_LOG=YES` only** (observer: same requests, same decisions, parity
  proven) — `DEPLOY_PACKAGE_latency_log_NOT_AUTHORIZED.md`. **NOT AUTHORIZED**; nothing applied.
* Next, after live baselines: `L5_BTC5M_ACCOUNT_REUSE` (+ `CONCURRENT_LEGS`) as execution hygiene (fewer requests,
  shorter 2nd-order latency); FILL wake only with `WAKE_MIN_TOKENS=4`; private stream stays off (unverified on the
  wire). None of these is justified by P&L (§5); each needs its own approval.

## 7. Files

Scripts `scripts/l5_btc5m_eval/latency/`: `lat_harness.py`, `lat_summary.py`, `lat_parity{.sh,_case.py,_compare.py}`,
`lat_sim.py`, `lat_run.py`. Evidence `reports/evidence/btc5m_latency_20261206/`: prereg + sha256, `profiles.json`,
`train_calib*`, `latency_sim_{ctrl,pair}*`, `lat_parity_*`, `suite_compare.txt`, `tests_new_out.txt`,
`test_result*`, bundle, patch, deployment package. Reproduce (R = checkout of dd840d06c):
`python3 -I lat_run.py test --controller-root $R --p-top-cur 0.1244 --p-top-fast 0.1106 --json OUT`.
