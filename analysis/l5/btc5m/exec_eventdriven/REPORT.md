# BTC5m execution: latency breakdown, event-driven execution, pre-open preparation

Branch `dev/l5-btc5m-exec-eventdriven`, based on `2c69f765` (`dev/l5-btc5m-cycle-f1234`). Offline work: nothing was
deployed, armed or sent, no venue was called, and no variable was read from a deployment.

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
| What fills the decision-to-pre-send gap | 2 accounts reads × 2 legs (open orders + positions); 2 of them waited on the limiter, plus round trips, claim, reservation and ledger write | INFERRED | 4 reads with about 2 tokens left gives 2 × 0.667 + 4 × 0.04 ≈ 1.5 s, which matches 1.2 to 1.4 s |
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
| `L5_BTC5M_EDX_LATE_DECISION` | In `Btc5mExecutor.step`, after the poll: first the account read (only when flat and with `L5_BTC5M_STEP_ACCOUNT_SNAPSHOT=1`, under that flag's existing rules), then the decision book is rebuilt from the socket through the same `verified_auth_quote`, `auth_priced_book` and `step_book`. If it does not verify, the loop's book is kept. |
| `L5_BTC5M_PREOPEN_PREP` | The first body waits for a verified tradable authenticated book, in memory, for at most `STEP_S`. The opening step does its account read before the decision and reuses it for both legs (snapshot rules for that step only), then re-reads the book. |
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

**Scenarios**
- **FAST_OPEN** reproduces 1405z: bid 0.45 at the open, 0.57 about 1.5 s later, then ±2-tick moves every 0.35 s for a minute. Preflight passes at 3.8 s.
- ONE_WAY, TWO_REVERSALS and fast_osc are the existing paths. They open at t=0, and the book becomes tradable at 1.0 s (assumption from the single t=1.1 s sample).

Full numbers: `sim_table.json`.

**FAST_OPEN**

| Arm | POSTs | Stale pre-send refusals | Refusals per POST | First POST body t (s) | Decision to pre-send p50 / p95 (s) | Decision to POST p50 / p95 (s) | Signed reads | Max reads in 10 s | Event bodies | Event to body p50 (s) | Filled UP / DOWN |
|---|---|---|---|---|---|---|---|---|---|---|---|
| OFF | 15 | 5 | 0.33 | 10.84 | 0.14 / 1.87 | 0.07 / 0.39 | 136 | 9 | - | - | 1.04 / 2.05 |
| F2_RECOMPUTE | 16 | 5 | 0.31 | 10.84 | 0.14 / 2.29 | 0.105 / 0.70 | 136 | 13 | - | - | 1.04 / 2.06 |
| EDX | 15 | 5 | 0.33 | 8.47 | 0.105 / 1.87 | 0.07 / 0.58 | 170 | 16 | 40 | 0.61 | 1.01 / 1.99 |
| LATE (+snapshot) | 6 | 0 | 0.00 | 3.84 | 0.07 / 0.07 | 0.07 / 0.10 | 77 | 8 | - | - | 0 / 0.85 |
| PREOPEN | 6 | 0 | 0.00 | 3.84 | 0.07 / 0.07 | 0.07 / 0.10 | 77 | 8 | - | - | 0 / 0.85 |
| EDX+LATE+PREOPEN | 5 | 0 | 0.00 | 3.84 | 0.07 / 0.07 | 0.07 / 0.10 | 106 | 16 | 40 | 0.32 | 0 / 0.84 |

**Other paths**

| Path | Arm | POSTs | First POST body t (s) | Decision to pre-send p95 (s) | Signed reads | Max reads in 10 s | Event bodies | Filled UP / DOWN |
|---|---|---|---|---|---|---|---|---|
| ONE_WAY | OFF | 7 | 5.17 | 0.14 | 57 | 7 | - | 0 / 0 |
| ONE_WAY | EDX | 5 | 2.0 | 0.59 | 172 | 11 | 39 | 0.75 / 0 |
| ONE_WAY | PREOPEN | 5 | 1.01 | 0.58 | 122 | 7 | - | 0.75 / 0 |
| ONE_WAY | EDX+LATE+PREOPEN | 5 | 1.01 | 0.10 | 170 | 9 | 39 | 0.75 / 0 |
| TWO_REVERSALS | OFF | 6 | 5.17 | 0.14 | 46 | 7 | - | 0 / 0 |
| TWO_REVERSALS | EDX | 22 | 2.0 | 0.93 | 212 | 11 | 40 | 1.50 / 0.75 |
| TWO_REVERSALS | PREOPEN | 13 | 1.01 | 0.70 | 143 | 7 | - | 1.50 / 0.75 |
| TWO_REVERSALS | EDX+LATE+PREOPEN | 24 | 1.01 | 0.10 | 202 | 11 | 40 | 0.75 / 0.75 |
| FAST_OSC | OFF | 23 | 5.17 | 0.70 | 162 | 8 | - | 2.00 / 2.00 |
| FAST_OSC | EDX | 42 | 2.0 | 0.14 | 300 | 13 | 40 | 1.00 / 0.75 |
| FAST_OSC | EDX+LATE+PREOPEN | 43 | 1.01 | 0.11 | 262 | 13 | 40 | 1.25 / 1.13 |

### What the simulation shows

1. **Waking sooner alone (EDX) does not reduce stale refusals.**
   - FAST_OPEN: 5 refusals and 0.33 per POST, the same as OFF.
   - The decision-to-pre-send gap is unchanged because the account reads still sit between pricing and the check.
   - F2 recompute does no better.
2. **Pricing last (LATE_DECISION, or PREOPEN_PREP for the opening) removes them in the model.**
   - Stale refusals 5 → 0.
   - Decision to pre-send p95 falls from 1.87 to 0.07 s.
   - Decision to POST p95 falls from 0.39 to 0.10 s, which meets the sub-second target in simulation.
   - The opening is sent at the first body (3.84 s) instead of 10.84 s.
3. **Faster is not automatically better. This is an economic risk, not a mechanical one.**
   - On FAST_OPEN, the arms that send at 3.84 s put both legs in before the 12-tick climb.
   - DOWN was picked off as UP rose. UP never filled, and the window ended DOWN-only at 0.85, with a cost of $0.40.
   - OFF was refused at the open, entered later, and finished at 1.04 UP / 2.05 DOWN.
   - In this path, the pre-send refusal acted as an accidental fast-move filter. Whether that is true live is unknown (see section 6).
4. **Bounds held.** In every scenario with EDX+LATE+PREOPEN, the test file asserts:
   - the window's outstanding worst case and order slots after every step (`bounded`);
   - at most 40 event bodies;
   - every event body starting at least 0.25 s after the previous body ended;
   - signed reads within the bucket ceiling (max 16 in any 10 s, against a ceiling of 19);
   - post-only sends only;
   - no duplicate client order id, and every send owned by the ledger;
   - inventory equal to the venue's fills, which are booked only by the poll.

   Further tests show:
   - an owned private-stream event triggers a reconciliation body;
   - a foreign event wakes nothing;
   - the window cap holds at 3;
   - a shared halt raised mid-window blocks every later body.
5. **Cost.**
   - EDX roughly doubles or triples the signed reads (FAST_OPEN: 136 → 170; FAST_OSC: 162 → 300).
   - The READ_BUDGET hold keeps event bodies from queueing, but it is also what bounds reaction time: event to body is 0.3 to 0.6 s at p50, and up to about 2.5 s while the bucket refills.
   - The shared limiter also serves the rest of the process.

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
- About 1.0 to 1.3 s off the opening decision-to-POST (INFERRED from the measured 1.0 to 1.4 s refused-step gap). Simulation: 1.87 → 0.07 s p95.
- The tradable hold gains nothing today, because the first body (t ≈ 4.0) is already after the socket shows OPEN. It gains up to `STEP_S` whenever the first body runs before the book verifies. In simulation the first POST moved from 5.17 s to 1.01 s when the book became tradable 1 s after the body.

**Investigated, not implemented**
- **Pre-claiming or pre-reserving before the price is known.** A claim is a single-use, budget-spending ticket bound to a client order id and notional. A reservation sized before the price overstates exposure. Both are local file operations, so their time is small (INFERRED). The safety cost is real and the gain is small.
- **Pre-signed orders.** These are forbidden.
- **Moving preflight earlier.** The 3.8 s to PASSED is a venue-state gate (REST) and stays a gate. The 2.7 s between the socket's OPEN and PASSED is the largest remaining opening delay, but closing it needs live measurement of which preflight check flips last. `preflight_attempts` in START carries it.
- **Read-bucket conservation before the open.** Whether the prepared preflight drains the bucket at the open is INFERRED. `read_tokens_after` (EDX timing) will measure it.

## 5. Tests

| Run | Result |
|---|---|
| `tests/test_l5_btc5m_edx.py` | 12 passed, 1 skipped (the table dump, which runs only with `EDX_SIM_OUT` set) |
| `tests/test_l5_btc5m_f1234_all_off_parity.py` | 2 passed |
| Related suites (maker hybrid, runner, execution, event wakeup, own-fill wake and repay, stale recompute, C6, exec corrections v1–v3, preopen arming, start latency, step snapshot, dockerfile and image deps) | see the final hand-off for counts |
| Full suite against the 43 base failures | see the final hand-off |

**All-off parity.** `test_all_off_sends_exactly_what_base_2c69f765_sends` runs the production stack on four paths in three ways:
- with every EDX switch unset;
- with every switch set to a non-enabling value;
- on base `2c69f765`, extracted with `git archive` and run in a subprocess.

In all three, every send (minus the client order id), every exact-id cancel and every per-step open set are identical. `test_timing_switch_is_log_only` proves that `EDX_TIMING` changes no send.

## 6. Risks and what still needs live evidence

**Adverse selection at a fast opening (SIMULATED risk).** Pricing last removes the stale-book refusals that, at a fast open, also kept us out of the move. The live question:
- Do opening legs sent within the first seconds of a fast move fill one-sided more often, and settle worse, than legs entered after the move?

This needs a bounded, owner-approved A/B, with settled per-window accounting. It must not be inferred from this simulation.

**Read budget.**
- EDX raises signed-read demand. It never exceeds the bucket, but it competes with settlement and reconciliation reads in the same process.
- `PMUS_RPS` and `PMUS_BURST` were not changed. Raising them is a venue rate-limit question.

**ORDER_EVENT is inert today.** The private stream runs SHADOW_LOG_ONLY (`events_forwarded: 0`) and its wire format is unvalidated. The trigger is wired and tested, but it only fires once the stream forwards events.

**The 3 s snapshot age.** LATE_DECISION and PREOPEN_PREP reuse account rows up to 3 s old. These are the existing `STEP_ACCOUNT_SNAPSHOT` rules: own ledger recomputed, failed reads never cached.

**Simulation fidelity.**
- Latencies are MEASURED medians, not distributions.
- The 2-token opening bucket is INFERRED.
- The fill model is trade-through.
- Paths are synthetic.
- No economic number here is evidence.

**Live evidence needed before any promotion**
- `L5_BTC5M_EDX_TIMING=ON` on a disarmed or resident lane, to measure the real decision → pre-send → POST stages and the token level at the opening.
- The decision-to-pre-send gap with LATE_DECISION + STEP_ACCOUNT_SNAPSHOT.
- Refusals per POST.
- The fill and settlement outcome of opening legs (adverse selection).
- Event-body counts against the cap.
- The limiter's `throttled_waits` and any 429.
- A settlement audit per window.

Any live use needs the owner's explicit approval for an exact SHA.
