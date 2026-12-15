# BTC5m execution: latency breakdown, event-driven execution, pre-open preparation

Branch `dev/l5-btc5m-exec-eventdriven`, based on `2c69f765` (`dev/l5-btc5m-cycle-f1234`). It also merges
`dev/l5-btc5m-submission-regression` (`64a31756`, code `ab4f0bf1`), which adds the default-OFF
`L5_BTC5M_PREDECISION_ACCOUNT_READ=ON` fix. **That fix is the latency baseline in this report**: the event-driven path is
built on top of it and does not move the account reads again.

Offline work: nothing was deployed, armed or sent, no venue was called, and no variable was read from a deployment.

Labels used throughout:
- **MEASURED**: read from live log lines.
- **INFERRED**: derived from measurements and the code. Not observed directly.
- **SIMULATED**: produced by the offline harness in `tests/test_l5_btc5m_edx.py`. Never venue evidence.

## 1. Where the 5 to 6 seconds go

Sources:
- Today's campaign log lines, 2026-12-15 02:15 to 02:46Z: 5 windows, 193 STEP lines, 26 BLOCKED lines.
- 2026-12-13 20:10 to 20:30Z log lines (SUBMIT_EVIDENCE, OWN_FILL_SHADOW, PRIVATE_ORDER_STREAM).
- Campaign 4 analysis, 2026-12-13 13:00 to 14:35Z.
- The code at `2c69f765`.

Analysis script: `lat2.py`, kept in the session scratchpad, not committed.

| Stage | Value | Label | Source |
|---|---|---|---|
| Loop interval, decision to next decision | p50 5.45 s, p95 7.8 s | MEASURED | STEP `decision_utc`, today, n=187 |
| Fixed sleep `STEP_S` after each body | 5.0 s, about 95% of the interval | MEASURED (C4), code | C4 932 iterations; `wake_wait` |
| Book change to the next decision (the loop wait) | 0 to 5.45 s, mean about 2.7 s | INFERRED | uniform arrival over the interval; C4 end to end about 3.2 s p50 |
| Venue trade print to our receipt (authenticated socket) | p50 0.045 s, p95 0.51 s | MEASURED, mixed clocks | OWN_FILL_SHADOW `print_venue_time_to_receipt_s`, n=500 |
| Authenticated book frame age at decision | p50 0.038 s, p95 0.076 s | MEASURED | STEP `depth_at_decision.stream_age_s`, n=160 |
| Pre-decision work (health, gates with the account-risk read, public record) | p50 0.13 s, +3 s on a risk timeout | MEASURED (C4) | C4 |
| Decision to STEP log, step sent nothing | p50 0.205 s, p95 0.79 s | MEASURED | today, n=158 |
| **Decision to pre-send check, refused step with no POST** | **p50 0.95 s, p95 1.31 s, max 1.36 s** | MEASURED as an upper bound (includes about 0.1 s of logging) | today, n=11 |
| Decision to first POST sent, window opening | 1.44 s (n=5) | MEASURED | 2026-12-13 SUBMIT_EVIDENCE `t_send_local` against STEP `decision_utc` |
| Decision to first POST sent, mid-window | 0.31 to 0.52 s (n=5) | MEASURED | as above |
| Decision to second POST of the same step (serial legs) | about 3.1 s | MEASURED | as above, 2026-12-13, before pair pre-validation |
| Decision to STEP log, step placed orders | p50 2.15 s, p95 3.0 s | MEASURED | today, n=18 |
| Read-limiter wait per signed read when the bucket is empty | 0.667 s (1/1.5 rps) | code | `PMUS_RPS` default 1.5, `PMUS_BURST` 4; neither is set in the lane variables |
| What fills the decision-to-pre-send gap | Signed account reads per opening leg (open orders, positions, buying power: about 3 per leg according to the regression workstream), with both legs pre-validated before either pre-send read, waiting on the 1.5 rps / burst 4 limiter; plus round trips, claim, reservation and ledger write | INFERRED here; attributed in `analysis/l5/btc5m/submission_regression/` | about 2 × 0.667 s of limiter wait + round trips ≈ 1.5 s, which matches 1.2 to 1.4 s |
| **Same gap with `PREDECISION_ACCOUNT_READ=ON` (baseline fix)** | **0.0 s p50/p95 in the simulation (FAST_OPEN), against 1.87 s p95 without it** | SIMULATED | account rows read before the decision book and reused for 3 s or less inside the step |
| Signed GET round trip | `orders/open` 0.039 s, `positions` 0.042 s, `order/*` 0.053 s (p50) | MEASURED | today, OWN_FILL_SHADOW `signed_call_rtt` |
| POST to ack | p50 0.109 s (n=15); `POST /v1/orders` 0.078 s + `preview` 0.0375 s | MEASURED | SUBMIT_EVIDENCE; `signed_call_rtt` |
| Private stream ping RTT | p50 5.5 ms | MEASURED | PRIVATE_ORDER_STREAM |
| Venue order_update to our receipt (private stream, shadow) | p50 0.048 s, p95 0.26 s | MEASURED, mixed clocks | PRIVATE_ORDER_STREAM `venue_ts_to_receipt_s.order_update`, n=111 |
| Venue fill to the next decision (detected by polling) | p50 3.86 s, p95 32 s | MEASURED (C4) | C4 |
| Window start to first decision | p50 4.07 s; 2 of 5 windows at 39 to 47 s (BLOCKED `ALERTS_PRESENT`) | MEASURED | today |
| Window start to preflight PASSED | about 3.8 s | MEASURED (brief) | |
| Authenticated socket shows `MARKET_STATE_OPEN` | t = 1.1 s (one sample) | MEASURED, n=1 | 2026-12-13 AUTH_BOOK_HEALTH `pre_book_sample` |
| Own-side bid move at refusal | p50 3 ticks, p95 5.3, max 7 | MEASURED | today's presend records, n=18 |

**Reading the table**
- The 5 to 6 s cadence is the fixed sleep. Waking sooner removes that wait.
- The pre-send refusals, however, come from a second gap: the **1.0 to 1.4 s between pricing and the pre-send check**, measured on today's refused steps. The opening book moves 3 ticks (p50) in that time, so a faster wake leaves this gap unchanged.
- Inside that gap, the account reads waiting on an empty token bucket are the dominant cost (INFERRED).
- A fill is seen about 3.9 s (p50) after it happens by polling. The private stream delivers the same update in about 0.05 s, but it is still log-only.

**Not measured yet**
- The limiter's token level at the opening decision.
- A per-stage stamp between decision, pre-send and POST on live steps.
- `L5_BTC5M_EDX_TIMING=ON`, which is log only, now records the stage stamps `step_start`, `poll_done`, `decision`, `presend[]` and `post[]`, plus `read_tokens_after`, on the STEP line.

## 2. What was built (every switch default OFF, exact spelling `ON`)

| Switch | Effect |
|---|---|
| `L5_BTC5M_EVENT_DRIVEN_EXEC` | Event-driven wait. Each wake runs the **whole, unchanged loop body**: gates and halts, the public record, the verified authenticated quote, the signed poll, `Btc5mExecutor.step`, and everything `_place` enforces. |
| `L5_BTC5M_EDX_LATE_DECISION` | In `Btc5mExecutor.step`, after the poll, the decision book is rebuilt from the socket through the same `verified_auth_quote`, `auth_priced_book` and `step_book`. If it does not verify, the loop's book is kept. **With `PREDECISION_ACCOUNT_READ=ON` this is all it does.** Without that switch it first does its own account prefetch (only when flat, under the `STEP_ACCOUNT_SNAPSHOT` rules). |
| `L5_BTC5M_PREOPEN_PREP` | The first body waits for a verified tradable authenticated book, in memory, for at most `STEP_S`. Without `PREDECISION_ACCOUNT_READ`, the opening step also does its account read before the decision and reuses it for both legs (snapshot rules for that step only), then re-reads the book. With the baseline switch on, that read is left to the baseline. |
| `L5_BTC5M_EDX_TIMING` | Log only: MEASURED stage stamps. |
| `L5_BTC5M_EDX_MIN_GAP_S` | Default 0.25 s, floor 0.1 s, ceiling `STEP_S`. |
| `L5_BTC5M_EDX_MAX_PER_WINDOW` | Default 40, ceiling 120. |

Code:
- `src/l5_btc5m_edx.py`
- hooks in `src/l5_btc5m_runner.py` (`trade()` and `edx_book_fn`) and `src/l5_btc5m_execution.py` (`step`, `_place` stamps, `account_exposure` snapshot flag)
- `deploy/l5_btc5m_live/Dockerfile` (COPY of the new module)

**When EDX wakes.** It wakes on four triggers:
- **RETRY**: the previous body was refused at pre-send for a stale book. This fires at once, subject to the bounds below.
- **OWN_SIDE_BOOK**: an order of ours rests and its own-side top moved, or the far side reached its price (`CROSS_OWN_PRICE`).
- **OPENING_BOOK**: nothing has been placed yet in this window, it is the first 60 s, and the top or the market state changed.
- **ORDER_EVENT**: an owned private-stream update. It is a hint only: the body's signed poll is what books a fill. An update for an order we do not own is counted and ignored.

Size-only changes never wake it.

**Bounds**
- Minimum gap after the previous body ended.
- Per-window cap on event bodies.
- A READ_BUDGET hold: no event body while the read limiter is cooling off or holds fewer tokens than the body's signed reads need. The event waits for the bucket to refill instead of queueing behind it.
- No event body in the last 1 s, after a gate refusal (until the next cadence body), with the ledger halted, or with any UNCERTAIN order or order without a venue id.
- With no event, the next body runs at the original cadence.
- While EDX is on, it replaces `EVENT_WAKEUP`, `OWN_FILL_WAKE`, `EVENT_LOOP` and F2, so wait policies never stack.

**Unchanged**
- Every risk limit, `verified_auth_quote`, `presend_book_fault` and its tolerance, claims and reservations, per-class submission budgets, the max-live-orders cap, profit protection, exact-id cancel, and every fail-closed path.
- Prices are never changed after the decision.
- Nothing is pre-signed.
- No claim or reservation is taken before a decision.
- Nothing is sent before the book verifies tradable.

## 3. Simulation (SIMULATED)

**Harness.** The production runner, controller, executor and maker-hybrid set step, run against the maker-hybrid simulated venue, with a latency model added:
- a token bucket at 1.5 rps with burst 4, on the virtual clock;
- signed GET 0.035 s, POST to ack 0.11 s, cancel 0.10 s, pre-decision work 0.13 s;
- 2 tokens left at the open, INFERRED from the live 1.2 to 1.4 s gap;
- fills checked every 0.05 s whatever the loop does;
- a socket update counter that advances only on a top change.

**Settings.** The deployed execution switches are on (`PRESEND_BOOK_REFRESH=ON`, `PRESEND_TOUCH_TOL_TICKS=1,2`, MH_INIT and open-pair pre-validation), and EDX_TIMING is on in every arm.

**Arms.** "PDA" means `L5_BTC5M_PREDECISION_ACCOUNT_READ=ON`, the baseline. Every `PDA_*` arm adds switches on top of it. `EDX` and `EDX_LATE_PREOPEN` (the latter with `STEP_ACCOUNT_SNAPSHOT=1`) are the pre-merge arms, without the baseline, kept for comparison.

**Scenarios**
- **FAST_OPEN** reproduces 1405z: bid 0.45 at the open, 0.57 about 1.5 s later, then ±2-tick moves every 0.35 s for a minute. Preflight passes at 3.8 s.
- ONE_WAY, TWO_REVERSALS and FAST_OSC are the existing paths. They open at t=0, and the book becomes tradable at 1.0 s (assumption from the single t=1.1 s sample).

Full numbers: `sim_table.json`.

**FAST_OPEN (1405z)**

| Arm | POSTs | Stale pre-send refusals | Refusals per POST | First POST body t (s) | Decision to pre-send p50 / p95 (s) | Decision to POST p95 (s) | Signed reads | Max reads in 10 s | Event bodies | Event to body p50 / p95 (s) | Filled UP / DOWN (cost $) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| OFF (deployed today) | 15 | 5 | 0.33 | 10.84 | 0.14 / 1.87 | 0.39 | 136 | 9 | - | - | 1.04 / 2.05 (1.37) |
| **PDA (baseline)** | 6 | 0 | 0.00 | 3.84 | 0.00 / 0.00 | 0.08 | 168 | 8 | - | - | 0 / 0.85 (0.40) |
| PDA + F2 recompute | 6 | 0 | 0.00 | 3.84 | 0.00 / 0.00 | 0.08 | 168 | 8 | - | - | 0 / 0.85 (0.40) |
| PDA + LATE | 6 | 0 | 0.00 | 3.84 | 0.00 / 0.00 | 0.08 | 168 | 8 | - | - | 0 / 0.85 (0.40) |
| PDA + PREOPEN | 6 | 0 | 0.00 | 3.84 | 0.00 / 0.00 | 0.08 | 168 | 8 | - | - | 0 / 0.85 (0.40) |
| PDA + EDX | 5 | 0 | 0.00 | 3.84 | 0.00 / 0.00 | 0.09 | 238 | 17 | 40 | 1.46 / 2.52 | 0 / 0.84 (0.40) |
| PDA + EDX + LATE + PREOPEN | 5 | 0 | 0.00 | 3.84 | 0.00 / 0.00 | 0.09 | 238 | 17 | 40 | 1.46 / 2.52 | 0 / 0.84 (0.40) |
| EDX, no baseline | 15 | 5 | 0.33 | 8.47 | 0.105 / 1.87 | 0.58 | 170 | 16 | 40 | 0.61 / 2.54 | 1.01 / 1.99 (1.37) |
| EDX + LATE + PREOPEN, no baseline | 5 | 0 | 0.00 | 3.84 | 0.07 / 0.07 | 0.10 | 106 | 16 | 40 | 0.32 / 2.54 | 0 / 0.84 (0.40) |

**Other paths (book tradable at 1.0 s)**

| Path | Arm | POSTs | First POST body t (s) | Decision to pre-send p95 (s) | Signed reads | Max reads in 10 s | Event bodies | Event to body p50 (s) | Filled UP / DOWN |
|---|---|---|---|---|---|---|---|---|---|
| ONE_WAY | OFF | 7 | 5.17 | 0.14 | 57 | 7 | - | - | 0 / 0 |
| ONE_WAY | PDA | 7 | 5.70 | 0.00 | 142 | 10 | - | - | 0 / 0 |
| ONE_WAY | PDA + PREOPEN | 5 | 1.01 | 0.09 | 214 | 10 | - | - | 0.75 / 0 |
| ONE_WAY | PDA + EDX | 5 | 2.00 | 0.09 | 268 | 13 | 38 | 1.06 | 0.75 / 0 |
| ONE_WAY | PDA + EDX + LATE + PREOPEN | 5 | 1.01 | 0.09 | 266 | 13 | 37 | 1.06 | 0.75 / 0 |
| TWO_REVERSALS | OFF | 6 | 5.17 | 0.14 | 46 | 7 | - | - | 0 / 0 |
| TWO_REVERSALS | PDA | 6 | 5.70 | 0.00 | 135 | 9 | - | - | 0 / 0 |
| TWO_REVERSALS | PDA + PREOPEN | 13 | 1.01 | 0.11 | 224 | 11 | - | - | 1.50 / 0.75 |
| TWO_REVERSALS | PDA + EDX | 22 | 2.00 | 0.11 | 302 | 16 | 40 | 0.00 | 1.25 / 0.75 |
| TWO_REVERSALS | PDA + EDX + LATE + PREOPEN | 20 | 1.01 | 0.11 | 298 | 16 | 40 | 0.00 | 0.75 / 0.75 |
| FAST_OSC | OFF | 23 | 5.17 | 0.70 | 162 | 8 | - | - | 2.00 / 2.00 |
| FAST_OSC | PDA | 18 | 5.70 | 0.11 | 179 | 9 | - | - | 1.75 / 1.75 |
| FAST_OSC | PDA + PREOPEN | 25 | 1.01 | 0.11 | 209 | 9 | - | - | 1.50 / 2.30 |
| FAST_OSC | PDA + EDX | 36 | 2.00 | 0.11 | 311 | 17 | 40 | 1.39 | 1.50 / 2.12 |
| FAST_OSC | PDA + EDX + LATE + PREOPEN | 23 | 1.01 | 0.11 | 266 | 17 | 40 | 1.44 | 1.57 / 2.38 |

### What the simulation shows

1. **The baseline fix alone closes the decision-to-pre-send gap.**
   - FAST_OPEN: stale refusals 5 → 0, decision to pre-send p95 1.87 → 0.00 s, decision to POST p95 0.39 → 0.08 s, and the opening is sent at the first body (3.84 s instead of 10.84 s).
   - This matches the regression workstream's 2.92 → about 0 s.
2. **LATE_DECISION and F2 add nothing on top of the baseline.** They give byte-identical outcomes to PDA in every scenario. LATE only re-reads the book after the poll, and with the baseline that book is already fresh. LATE is redundant once PDA is on and should not be promoted separately. Without the baseline it does the same job by itself (pre-merge rows).
3. **PREOPEN_PREP's remaining value is the tradable hold.** On paths where the first body runs before the book is tradable, the first POST moves from 5.70 s to 1.01 s. At 1405z (preflight at 3.8 s, after the socket shows OPEN) it gains nothing.
4. **EDX's remaining value is reaction time, and it costs reads.**
   - On top of the baseline, EDX moves the first POST from 5.70 s to 2.00 s on the t=0 paths and gives more requotes (TWO_REVERSALS 6 → 22 POSTs).
   - Its event-to-body delay is now 1.0 to 1.5 s at p50, against 0.3 to 0.6 s without the baseline. The baseline spends a read before every body, so the READ_BUDGET hold binds more often.
   - Signed reads rise 1.4 to 2.2× over PDA alone (for example FAST_OPEN 168 → 238). The busiest 10 s window reaches 17 reads against a ceiling of 19.
   - The window cap (40) is hit in most scenarios.
5. **Faster is not automatically better. The adverse-selection risk now belongs to the baseline.**
   - On FAST_OPEN, every arm that sends at the first body (PDA alone included) puts both legs in before the 12-tick climb. DOWN is picked off as UP rises, UP never fills, and the window ends DOWN-only at 0.85, with a cost of $0.40.
   - OFF is refused at the open, enters later, and ends at 1.04 UP / 2.05 DOWN.
   - In this path the stale pre-send refusal acted as an accidental fast-move filter. Removing the delay, whether by PDA, LATE or PREOPEN, removes that filter.
   - Whether this happens live is unknown (section 6). It applies to `PREDECISION_ACCOUNT_READ` as much as to anything in this branch.
6. **Bounds held.** The limits test runs in every scenario for both `EDX_LATE_PREOPEN` and `PDA_EDX_LATE_PREOPEN`. It asserts:
   - the window's outstanding worst case and order slots after every step (`bounded`);
   - at most 40 event bodies;
   - every event body starting at least 0.25 s after the previous body ended;
   - signed reads within the bucket ceiling;
   - post-only sends only;
   - no duplicate client order id, and every send owned by the ledger;
   - inventory equal to the venue's fills, which are booked only by the poll.

   Further tests show:
   - an owned private-stream event triggers a reconciliation body;
   - a foreign event wakes nothing;
   - the window cap holds at 3;
   - a shared halt raised mid-window blocks every later body.

## 4. Pre-activation preparation (task 4)

**Measured opening timeline**

| Time in window | Event | Source |
|---|---|---|
| about 1.1 s | Socket shows OPEN | one sample |
| about 3.8 s | Preflight PASSED | |
| about 4.0 s | First decision | p50 4.07 s |
| about 5.0 to 5.4 s | First POST | 4.0 + 1.0 to 1.4 s decision to pre-send + 0.1 s POST (INFERRED) |

**Implemented under `L5_BTC5M_PREOPEN_PREP`**
- **Tradable hold.** The first body waits for a verified tradable book.
- **Opening account read before the decision**, reused by both legs.
- **Book re-read after that read.**

**Expected gain**
- About 1.0 to 1.3 s off the opening decision-to-POST (INFERRED from the measured 1.0 to 1.4 s refused-step gap). Simulation: 1.87 → 0.07 s p95. The baseline `PREDECISION_ACCOUNT_READ` now delivers this part on its own, so with the baseline on, PREOPEN_PREP leaves it alone.
- The tradable hold gains nothing today, because the first body (t ≈ 4.0) is already after the socket shows OPEN. It gains up to `STEP_S` whenever the first body runs before the book verifies. In simulation the first POST moved from 5.17 s to 1.01 s when the book became tradable 1 s after the body.

**Investigated, not implemented**
- **Pre-claiming or pre-reserving before the price is known.** A claim is a single-use, budget-spending ticket bound to a client order id and notional. A reservation sized before the price overstates exposure. Both are local file operations, so their time is small (INFERRED). The safety cost is real and the gain is small.
- **Pre-signed orders.** These are forbidden.
- **Moving preflight earlier.** The 3.8 s to PASSED is a venue-state gate (REST) and stays a gate. The 2.7 s between the socket's OPEN and PASSED is the largest remaining opening delay, but closing it needs live measurement of which preflight check flips last. `preflight_attempts` in START carries it.
- **Read-bucket conservation before the open.** Whether the prepared preflight drains the bucket at the open is INFERRED. `read_tokens_after` (EDX timing) will measure it.

## 5. Tests

| Run | Result |
|---|---|
| `tests/test_l5_btc5m_edx.py` + predecision tests + f1234 parity | 47 passed, 1 skipped (the table dump, which runs only with `EDX_SIM_OUT` set) |
| Related suites (maker hybrid, runner, execution, event wakeup, own-fill wake and repay, stale recompute, C6, exec corrections v1–v3, preopen arming, start latency, step snapshot, dockerfile and image deps; 25 files) | 974 passed, 2 skipped |
| Full suite, serial | 27716 passed, 29 failed, 14 errors, 36 skipped, 1 xfailed. The 43 failing ids are exactly the 43 base failures (29 failures plus the 14 `test_pmus_status_live_handoff` setup errors), with 0 new |

**All-off parity.** `test_all_off_sends_exactly_what_base_2c69f765_sends` runs the production stack on four paths in three ways:
- with every EDX switch unset;
- with every switch set to a non-enabling value;
- on base `2c69f765`, extracted with `git archive` and run in a subprocess.

In all three, every send (minus the client order id), every exact-id cancel and every per-step open set are identical. `test_timing_switch_is_log_only` proves that `EDX_TIMING` changes no send.

## 6. Risks and what still needs live evidence

**Adverse selection at a fast opening (SIMULATED risk).** Pricing last removes the stale-book refusals that, at a fast open, also kept us out of the move. This applies equally to the baseline `PREDECISION_ACCOUNT_READ` fix. The live question:
- Do opening legs sent within the first seconds of a fast move fill one-sided more often, and settle worse, than legs entered after the move?

This needs a bounded, owner-approved A/B, with settled per-window accounting. It must not be inferred from this simulation.

**Read budget.**
- EDX raises signed-read demand. It never exceeds the bucket, but it competes with settlement and reconciliation reads in the same process.
- `PMUS_RPS` and `PMUS_BURST` were not changed. Raising them is a venue rate-limit question.

**ORDER_EVENT is inert today.** The private stream runs SHADOW_LOG_ONLY (`events_forwarded: 0`) and its wire format is unvalidated. The trigger is wired and tested, but it only fires once the stream forwards events.

**The 3 s snapshot age.** The baseline (and, without it, LATE_DECISION and PREOPEN_PREP) reuses account rows up to 3 s old. These are the existing `STEP_ACCOUNT_SNAPSHOT` rules: own ledger recomputed, failed reads never cached.

**Simulation fidelity.**
- Latencies are MEASURED medians, not distributions.
- The 2-token opening bucket is INFERRED.
- The fill model is trade-through.
- Paths are synthetic.
- No economic number here is evidence.

**Live evidence needed before any promotion**
- `L5_BTC5M_EDX_TIMING=ON` on a disarmed or resident lane, to measure the real decision → pre-send → POST stages and the token level at the opening.
- The decision-to-pre-send gap with the baseline `PREDECISION_ACCOUNT_READ=ON`.
- Refusals per POST.
- The fill and settlement outcome of opening legs (adverse selection).
- Event-body counts against the cap.
- The limiter's `throttled_waits` and any 429.
- A settlement audit per window.

Any live use needs the owner's explicit approval for an exact SHA.
