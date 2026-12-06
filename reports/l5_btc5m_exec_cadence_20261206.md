# BTC5m execution cadence: latency audit and event-driven execution test (6 Dec 2026)

**Scope.** Research/simulation only. No order, deployment, arming, Railway read/write, release push or PR.
Latency figures are LOGGED live facts. **Every P&L figure is SIMULATED** (replay on PMData books that contain none
of our orders); none of it is shadow, live, filled, settled or realized.

**L5 fidelity.** This tests HOW FAST the deployed controller (8f2cbe6f6) acts, not WHAT it decides. The controller's
OPEN → EXTEND → COMPLETE logic is unchanged in every arm.

## 1. Verdict: negative. No event-driven variant passes and nothing is implemented.

- Three pre-registered variants were tested on 30 unseen windows: depletion cancel (E1), cancel + reprice (E2) and
  reassess on every touch move (E3). All three **FAIL** under the deciding p90-latency execution (SLOW).
- **Faster is not better at our latency.** E3 gains at median latency (+$0.0040/w, CI includes 0) and loses at p90
  latency (−$0.0052/w). Its value depends on the slow tail of our decision → venue path, not on the WebSocket.
- **The core hypothesis loses the race.** A sub-second cancel on own-level depletion fires ≈0.6 times a window, and
  67–76% of the orders it cancels fill anyway: the sweep that empties the level beats a cancel that needs ≈0.25 s.
- Per the pre-registration, the order-plan combination (task 4) is **not run** and no default-off flag is built.
  There is no re-tuning on held-out windows and no further download for this hypothesis.

## 2. Latency audit (task 1; `latency_audit.py` → `latency_audit.json`)

**Sources.** 162 live windows with STEP rows, 156 with per-order venue reports, 2,682 orders (Nov 21 – Dec 5): the
131-window study's raw log sources plus the committed navd/lockgrow/r1 dumps.

| Stage (s) | n | p50 | p90 | p99 | Note |
|---|---|---|---|---|---|
| STEP cadence (decision → next decision) | 6,698 | 5.18 | 6.98 | 9.46 | `sleep(5.0)` after each step; mean 5.58 |
| Step duration (decision → STEP logged) | 6,885 | 0.18 | 1.98 | 4.48 | gates, poll reads, decide, cancels, places |
| Auth-book stream age at decision | 4,444 | 0.035 | 0.083 | 0.102 | the book is fresh; the cadence is the lag |
| Decision → venue createTime, 1st order of step | 1,740 | 0.48 | 1.57 | 8.84 | 2 account reads + POST through the limiter |
| Decision → venue createTime, 2nd+ order | 942 | 2.01 | 4.31 | 12.83 | sequential placement, limiter-bound |
| Venue insert − create (venue internal) | 2,682 | 0.0018 | 0.0028 | 0.0037 | our local ack receipt is not logged |
| Step clock → cancel_sent_at | 569 | 0.085 | 0.137 | 0.338 | `cancel_sent_at` = the step's `now` |
| cancel_sent_at → venue cancel | 568 | 0.165 | 0.237 | 0.757 | 12 resend artefacts excluded |
| Order rests → fill (venue) | 1,262 | 0.89 | 7.02 | 71.2 | OPEN/EXTEND joins: p50 0.72–0.77 s |
| Venue fill → fill seen by a STEP | 1,247 | 4.69 | 6.27 | 6.58 | inventory is ≈4.7 s stale |
| Decision → post-only reject | 840 | 1.83 | 2.85 | 11.6 | |

- **Rejects:** 32.1% overall; 27.1% for the first order of a step, 41.1% for later orders. By decision → venue
  latency: <0.5 s 24.3%, 1.5–2 s 43.7%.
- **Fill speed:** 23% of fills come ≤ 0.25 s after the order rests, 36% ≤ 0.5 s, 53% ≤ 1 s. For OPEN/EXTEND joins,
  23–24% fill within 0.25 s, faster than any cancel can land.
- **Cancel races:** 620 cancel requests, 33 filled anyway. 30 of the 33 fills happened **before** the cancel was
  sent (median 0.75 s earlier): stale-inventory fills seen only at the next STEP. Only 3 are true races (fill
  ≤ 0.16 s after the send).
- **API budget** (estimated from logged actions: 1 read per open order per step, 3 per placement, 2 per cancel):
  p50 1 / p90 6 signed requests per step, p50 77.5 / p90 150 per window. Placing steps need p50 6, so 15.5% of
  steps exceed burst 4 and the second order waits on the shared limiter (1.5 req/s, burst 4); only 0.07% exceed
  the 8.25 tokens a 5.5 s step earns. Headroom is time, not volume: 450 tokens per window at 1.5/s; the venue
  allows 25/s per source IP, shared with other services on that IP.

**Not measurable from existing logs:** (a) when the POST/DELETE left, and HTTP ack receipt (`cancel_sent_at` is
the step clock); (b) per-request limiter wait and HTTP 429s; (c) our host's WS receive lag (PMData's p50 31 ms is
AWS us-east-1); (d) the age of the last BBO change at decision (`last_update_t` is in the snapshot, not logged);
(e) book events at our level between STEPs (route: the recorder's BTC5m capture, default-off a816dd471).

**Instrumentation to add** (default-off, log-only, e.g. `L5_BTC5M_LATENCY_LOG=YES`; changes no decision):
per order `t_post_sent`, `t_post_ack`, `limiter_wait_s`; per cancel `t_delete_sent`, `t_delete_ack`; per STEP
`auth_book.last_update_t`, `limiter_tokens_before`, `venue_requests`, `http_429`; in SHADOW, per window, the count
of touch changes and own-level depletion events that E1/E3 would have acted on.

## 3. Event-driven design using existing infrastructure only (task 2)

**Today (8f2cbe6f6).** Runner `trade()`: `gates()` → public book + `book_depth()` → `verified_auth_quote` → `ex.step()` → `sleep(5.0)`.
- `ex.step()`: poll each own open order (`GET /v1/order`), `decide()`, cancels (DELETE + read-back), then
  sequential places (`open_orders` + `positions` + POST each).
- `AuthBook` (`src/l5_pmus_auth_book.py`, daemon thread): authenticated `wss://api.polymarket.us/v1/ws/markets`,
  MARKET_DATA + TRADE for the current and next 5m slugs, top-of-book size, last 500 trades, an unused
  `frame_observer` hook. BTC5m uses no private order stream (`src/pmus_private_ws.py` exists, default-off, sports).

**Design (specified, not built).**
- `frame_observer` only sets a `threading.Event`: it runs under AuthBook's lock, so it must not call `snapshot()`.
- `trade()` replaces `sleep(STEP_S)` with `wake.wait(timeout)`, the pattern of `pmus_sports_two_sided._sleep`.
- On a wake the runner reads the snapshot and runs the SAME `gates()` + `ex.step()` path when the touch price
  changed (E3), or when the own level fell to ≤ θ of its size at join (E1: cancel by exact id via `ex._cancel`).
- Debounce ≥ 1 s; each event step requires a limiter token; COMPLETE legs, recovery and takers are never touched.
- The private order stream would add fill wakes; fill-wake alone was null on train (§4).
- **Cost:** E3 adds ≈100–110 decisions per window; simulated signed requests rise from 76–78 to 147–160 per window
  (≈0.5 req/s), within the process limiter but competing with boundary fee and settlement reads.

## 4. Pre-registered test (task 3)

**Freeze.** `reports/evidence/btc5m_exec_cadence_20261206/PREREG_exec_cadence_v1.md` + `.sha256`, commit
**415158ea6**, pushed before any held-out download; `sha256sum -c` passed at test time.

**Simulator** (`ec_sim.py`): event-by-event hftbacktest 2.4.4, RiskAverse queue, the controller's own `decide()`;
measured submit latency by order position, cancel_pre and cancel latency, PMData receive lag. OBS = p50; **SLOW
(deciding) = p90**: place 1.57/4.31 s, cancel 0.237 s, +0.08 s event reaction. Limiter 1.5/s, burst 4. Cancel races,
back-of-queue re-placement and missed fills come from hbt and count against a variant. Live reject rate via a join
top-up p_top = 0.1244, calibrated on train (control 32.9% vs live 32.1%).

**Arms.** **C** current schedule; **E1** depletion cancel, θ = 0.10; **E2** E1 + immediate reassess; **E3**
reassess on any touch move, debounce 1 s. Random controls (10 seeds each): RC1/RC2 cancel at random at E1's/E2's
per-window fire rate; RS3 makes E3's number of event steps at random times.

**Pass rule.** Under SLOW, the lower bound of the 98.33% window-cluster CI is > 0 vs C AND vs random.
**Data.** Train/tune: the 89 windows already used, Nov 8–14 (`train_windows.json`); nothing passes even in sample
(`train_design_out.txt`, disclosed in the pre-registration). Test: 30 NEW windows, Nov 13–14 (`manifest_test.json`),
salted outcome-blind order, 0 overlap with any ledger row or order-plan manifest; **60** downloads (ledger 300 →
360). No AMBIGUOUS or simulator-error window under SLOW; under OBS 1 RS3 window errors and is dropped pairwise.

**Held-out results** (30 windows, $/window, 98.33% CIs, SIMULATED; `test_result_out.txt`, `test_result.json.gz`):

| variant | SLOW Δnet vs C | SLOW Δnet vs random | SLOW Δnet/$ vs C | OBS Δnet vs C | OBS Δnet vs random | pass |
|---|---|---|---|---|---|---|
| E1 depletion cancel | −0.00017 [−0.00064, +0.00015] | −0.00048 [−0.00144, +0.00005] | −0.12c [−0.41, +0.29] | +0.00069 [−0.00012, +0.00285] | +0.00049 [−0.00033, +0.00153] | ✗ |
| E2 cancel + reprice | −0.00187 [−0.00544, +0.00046] | +0.00021 [−0.00232, +0.00231] | −1.30c [−4.03, +0.34] | +0.00016 [−0.00020, +0.00082] | −0.00063 [−0.00176, +0.00016] | ✗ |
| E3 event reassess | −0.00522 [−0.01192, +0.00323] | −0.00263 [−0.00712, +0.00225] | −4.07c [−8.87, +2.41] | +0.00396 [−0.00398, +0.01192] | +0.00311 [−0.00304, +0.00930] | ✗ |

**Arm detail, SLOW / OBS** (per window; through = maker fill with own bid below the fill price 0.5 s later):

| arm | net $/w | net/$ | fills/w | through share | through m30 c/ct | queue m30 c/ct | cancels/w | event steps/w | requests/w | reject share |
|---|---|---|---|---|---|---|---|---|---|---|
| C | −0.00016 / −0.00599 | −0.1c / −3.7c | 6.03 / 6.57 | 0.58 / 0.60 | −0.2 / −1.9 | +1.8 / +0.6 | 4.3 / 3.7 | 0 | 78 / 76 | 0.41 / 0.29 |
| E1 | −0.00033 / −0.00530 | −0.2c / −3.3c | 6.13 / 6.50 | 0.58 / 0.63 | +0.1 / −2.2 | +1.2 / −0.1 | 5.1 / 4.2 (0.6 event) | 0 | 84 / 77 | 0.41 / 0.30 |
| E2 | −0.00203 / −0.00584 | −1.4c / −3.8c | 6.10 / 6.33 | 0.59 / 0.61 | −0.3 / −2.7 | +1.4 / +0.3 | 5.3 / 4.3 | 0.6 / 0.5 | 84 / 77 | 0.41 / 0.30 |
| E3 | −0.00537 / −0.00203 | −4.2c / −1.2c | 5.07 / 7.13 | 0.61 / 0.65 | −2.7 / −0.1 | +0.4 / +1.0 | 9.1 / 6.6 | 100 / 109 | 160 / 147 | 0.31 / 0.27 |
| RS3 | −0.00275 / −0.00558 | −1.8c / −3.4c | 5.79 / 6.93 | 0.60 / 0.62 | −3.6 / −2.8 | +3.0 / +1.6 | 7.3 / 5.7 | 87 / 94 | 142 / 139 | 0.31 / 0.30 |

**Event-cancel races:** fills after an event cancel, E1 0.40 of 0.60 per window (SLOW), 0.43 of 0.57 (OBS).
**Disclosures.** The SLOW control's reject share (41%) is above live because p_top was calibrated under OBS (frozen
per the pre-registration). hbt RiskAverse under-fills against live: 5.1–7.1 vs 7.73 fills/window. E3's OBS → SLOW
sign flip is consistent across train (+0.0033 → +0.0015) and test (+0.0040 → −0.0052).

## 5. Interpretation for the L5 program (evidence, not authorization)

- **The WebSocket is not the bottleneck.** The book is 35 ms fresh at decision. The lag is in our path: the 5 s
  sleep; 0.48 / 2.0 s decision → venue for the first / second order (two account reads per placement, sequential
  legs, the 1.5 req/s limiter); fills seen ≈4.7 s late.
- **Cancelling on depletion cannot beat price-through.** Half of OPEN/EXTEND join fills come within ≈0.75 s and
  almost a quarter within 0.25 s: the sweep empties the level and fills us in one event. When we do cancel in
  time, the next STEP re-places into the same move.
- **Event-driven reassessment helps only if the decision → venue path is fast.** The prerequisite is latency work:
  one account read per step instead of one per placement; placing both legs in parallel; replacing per-order
  polling with the private order stream (already built for sports). The post-only report (§4) found that turning
  rejects into own-price fills costs about −3.5 c/contract; any such change needs its own pre-registered test with
  that cost charged.
- **Next decisive measurement:** the §2 instrumentation plus a SHADOW counter of E3 triggers on the live lane, then
  a recorder/PMData overlay of our own windows. No live change is proposed.

## 6. Files and commits

- **Scripts** `scripts/l5_btc5m_eval/exec_cadence/`: `latency_audit.py`, `ec_sim.py`, `ec_run.py`, `ec_manifest.py`,
  `ec_explore.py` (train only), `test_ec_sim.py` (5 passed).
- **Evidence** `reports/evidence/btc5m_exec_cadence_20261206/`: the pre-registration + sha256, `latency_audit.*`,
  `train_{calib,tune,explore,design}*`, `test_result*`, `manifest_test.json`, `train_windows.json`, `tests_out.txt`.
- **Reproduce** (R = checkout of 8f2cbe6f6, run in `scripts/l5_btc5m_eval/exec_cadence`):
  `python3 -I ec_run.py test --set test --controller-root $R --p-top 0.1244 --theta 0.10 --json OUT`
