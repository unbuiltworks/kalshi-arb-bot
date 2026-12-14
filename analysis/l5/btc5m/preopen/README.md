# Initial-acquisition latency (BTC5m, fc64b2ea live evidence plus offline work)

LIVE figures are taken from lane logs. Everything else is MODELED. Nothing here is realized.

## Open-to-submit breakdown

The table follows the 03:35Z window on 2026-12-14. Source: `w0320/lane_0335_open.json`, using `t_in_window_s` and `t_send_local`.

| step | t (s) | what runs |
|---|---|---|
| previous window's tail | 0 → ~7.8 | `one_window(prev)` returns only after these run serially, followed by `reconcile_pending` and `sync_reservation`: close/cancel grace, reconcile-before-settlement, settle, read-only settle/strike check, after-settlement venue read, fees, session report |
| preflight (first attempt PASSED) | 7.83 | transport preflight (fresh transport per window) |
| readiness, arm, recorder gate | 7.83 → 7.9 | `_readiness()`, `arm_fn`, recorder gate |
| first decision step (book read, engine) | 8.17 | `trade()` loop: gates, books, C6 engine → WINWIN_SEED set |
| first seed send | 10.61 | per-order executor checks (reservation, budgets, risk) then send; sequential |
| second seed send | 12.23 | same path, after the first leg (about 1.6 s per leg) |

At 03:30Z, preflight ran at 3.56 s and the first send came at about 5.06 s.

## What `L5_BTC5M_PREOPEN_ARMING=ON` changes

The flag is default OFF and lives in `src/l5_btc5m_runner.py`.

1. **Faster preflight retry.** For the first 20 s of the window, preflight retries every 0.25 s instead of 3/6/12/24 s, so the CLOSED→OPEN flip is caught within about 0.25 s.
   - Every check is still required: arming needs a PASSED preflight plus readiness.
2. **Off the critical path.**
   - The read-only settle/strike check now runs on a background thread.
   - The after-settlement venue read, which was never judged, is skipped.
3. **Unchanged.**
   - reconcile-before-settlement, settle, `reconcile_pending` and `sync_reservation` before the next window;
   - watchdog, halt, budget, unsettled gate and every executor check.

## Not done

These are listed with their measured cost and need owner review because they touch ordering or concurrency in the executor:
- Building the next window's transport and running preflight before the previous window's tail finishes (about 7.8 s).
- Concurrent submission of both seed legs (about 1.6 s).
- Precomputed per-order checks (about 2.4 s from decision to first send).

## Is faster entry worth it?

No, in this model. See `entry_delay_corpus.txt`: arm D seed, 1,093 windows, both fill models.
- The earliest entry is about t = 3.6 s, because the recorder has a 2 s cadence. In every configuration it is the worst or near-worst start.
  - At 5 ticks below the touch, central fills: −37.5 at the earliest entry against −30.3 at 10 s.
  - Pessimistic fills: −44.9 at the earliest entry against −41.9 at 10 s and −40.8 at 5 s.
- Entering at the open does not increase pair completions. The opening seconds carry more adverse one-sided fills.
- 03:20Z reconstruction (`w0320_reconstruct.txt`, settled DOWN, UP went 0.36 → 0.19 in about 23 s):
  - entries at 0–2 s fill only the UP leg, for −0.15 to −0.175;
  - entries at 5–15 s at the touch complete pairs.
- Simultaneous submission does not give simultaneous fills: the one-sided count is shown per row.

Latency reduction is therefore not an economic lever on this evidence. The flag stays default OFF.

## A–E comparison (`latency_abcde.txt`; identical windows and limits; MODELED)

**Setup.**
- Arm D seed: 0.5/side, 5 ticks below each touch.
- Maker fill: by trade-through, which is back-of-queue (no queue priority is modeled).
- Taker: fee 0.0695·p(1−p), with 1 tick of slippage under the pessimistic model. Depth is assumed to cover the gap.
- Submit times:
  - A uses the live 03:35Z submit times, 10.6 and 12.2 s (A′ uses the 03:30Z times, 5.1 and 6.6 s).
  - B–E send both legs at the first row (about 3.6 s on the 2 s tape; 2.6 s on the 03:20Z ws ladder).

Net difference against A, in $:

| config | tune central | tune pessimistic | holdout Nov 19–20 central | holdout pessimistic | Nov 20 central | Nov 20 pessimistic | 03:20Z fresh |
|---|---|---|---|---|---|---|---|
| B fast simultaneous | +0.59 | +0.84 | −7.62 | −5.00 | −4.01 | −2.23 | −0.035 |
| C = B + taker 0.96 | +1.13 | +1.24 | −5.65 | −4.04 | −3.14 | −1.37 | −0.035 |
| D = B + C7/C8 | −5.11 | −4.58 | −13.55 | −10.88 | −6.05 | −4.30 | −0.041 |
| E full hybrid | −4.69 | −3.64 | −10.14 | −8.85 | −4.05 | −2.81 | −0.041 |

Fast entry does fill earlier: the mean first fill moves from 24.9 s to 14.9 s on the holdout. The extra fills are adverse: there are more one-sided windows (170 → 193) and a larger residual loss (−29.8 → −36.8). The mean pair cost is slightly lower (0.889 → 0.886).

**Conclusion.** Faster acquisition alone does not improve economics on unseen data. **Selected: A (arm D timing), with all flags OFF.**

## Code added after the A–E results

All of this is default OFF and is code only.

**`L5_BTC5M_PREOPEN_ARMING=ON`**
- Starting at window N, a thread builds window N+1's transport, waits for N+1's open and preflights it every 0.25 s (`prepare_window`). It uses its own transport, arms nothing and sends nothing.
- The main loop still completes N's close, reconcile-before-settlement, settle, `reconcile_pending` and `sync_reservation` before it builds N+1's Session.
- That Session takes the prepared transport. It also takes the prepared PASSED preflight only if it is at most 10 s old (`take_prepared`), and otherwise preflights normally.
- Readiness and arm then run fresh. A read-only readiness pass also runs before the open (`L5_BTC5M_PREOPEN_READINESS`).
- Every per-step gate (halt, envelope, budget, unsettled gate, reservation) runs before the first send.

**`L5_BTC5M_SIMUL_OPEN=ON`** (in `src/l5_btc5m_execution.py`)
- It applies only to the opening two-sided WINWIN set: no order of ours in the market, flat inventory, and dynamic inventory or ATOMIC_SET OFF (arm D), so no rollback can be needed.
- Each leg goes through `_place` exactly as before: guards, claim, shared reservation and a durable ledger row (state NEW, so the next leg's subset re-check counts it).
- Only the POSTs are deferred, then sent concurrently (`simul_send`). Each result is processed in order by the unchanged post-POST path, so an exception or a missing order id still makes the order UNCERTAIN and it is never resent.
- Pricing and sizing are the arm D set, unchanged (tested).
- To react to a fill immediately, reuse the existing own-fill / event wake flag.

**Release pin, `L5_BTC5M_RELEASE_PIN=ON`** (readiness gate `release_pin`)
- The gate compares `RAILWAY_GIT_COMMIT_SHA` with the approval's `release_sha`. Railway sets `RAILWAY_GIT_COMMIT_SHA`, and the repo already reads it in `src/pmus_l5_continuous_session.py`.
- A full SHA or a prefix of at least 7 hex characters matches.
- If the running SHA is unknown, the field is absent or short, or the SHAs differ, the gate raises a blocker: preflight FAILED, never armed, nothing submitted.
- The running SHA is reported either way.
- `scripts/l5_btc5m_arming_package.py --release-sha <sha>` writes the field.

**Not changed.** Selective taker (config C) remains an offline, default-OFF evaluation item.
