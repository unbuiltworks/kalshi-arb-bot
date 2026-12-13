# BTC5m Campaign 6: execution latency correction (2026-12-13)

Branch `dev/l5-btc5m-c6-latency`: the Campaign 5 release (18f912b3), merged with `dev/l5-btc5m-latency-fix` (f1acdf23), plus this change. **Every flag is off by default and no limit changed.** Nothing was deployed or armed, and nothing ran against a live service.

Labels: Campaign 4 (C4) numbers are **MEASURED** from lane logs (`latency/LATENCY_C4.md`). Every C6 number is **MODELLED**. Nothing here is venue evidence or realized P&L.

## What changed (`src/l5_btc5m_c6_timing.py`, with small hooks in the executor and runner; the Dockerfile copies the module)

| Flag (default OFF) | Effect |
|---|---|
| `L5_BTC5M_LATENCY_MEASURE=ON` | Adds a `latency` object to the STEP line, labelled MEASURED. Main fields: `fill_to_decision_s` (venue `lastTransactTime` from the order row that booked the fill, to our next decision; mixed clocks), `cancel_confirm_to_replace_submit_s` (cancel confirmed terminal by its exact-id re-read, to the next submit sent in that market; local clock), and `decision_to_ack_s` (local clock). `decision_to_venue_create_s` is included when the ack carries a createTime. Also included: `submit_rtt_s`, `cancels_confirmed`, `same_cycle_replace`, `fill_ts_missing`, and a per-field clock label. |
| `L5_BTC5M_EVENT_LOOP=ON` | Event-driven wait. Every wake is a full reconciliation step: gates, signed poll, `step`, `_place`. A wake comes from one of: an owned private-stream hint; an own cancel still pending (so it is re-read sooner); a top-of-book price change (size-only updates do not wake); or the heartbeat. Rate limit `..._MIN_INTERVAL_S`: default 1.0 s, floor 0.5 s. Heartbeat `..._HEARTBEAT_S`: default 2.0 s, at most 5 s. The STEP line gains an `event_loop` reason. |
| `L5_BTC5M_SAME_CYCLE_REPLACE=ON` | Win-Win seed step (single and two-sided set). If every cancel of the pass was confirmed terminal by its exact-id re-read, and those re-reads booked no fill, the step saves, refreshes the halt, syncs the reservation, and re-runs **once** on state re-derived from the ledger. If anything is in doubt, the replacement waits as before. |
| `L5_BTC5M_REPRICE_MIN_TICKS=n` (1..5) | Keeps a resting order when the wanted change is a same-side **raise** of fewer than n ticks and the resting quantity does not exceed the wanted quantity. A lower wanted price always reprices. |

**Preserved:**
- **Cancel before replace:** the cancel is confirmed by exact id through the `_read` reconciliation before any replacement.
- **No replacement while a cancel is pending:** no order is placed while one is `cancel_requested` and still open.
- **Ownership and reservations:** unchanged. The reservation is synced before re-entry, and `_place` takes its own hold.
- **One outstanding order:** the checks rerun on re-entry.
- **Risk checks:** every submit goes through the same `_winwin_step` and `_place` chain, with nothing bypassed.
- **Stream events are hints only:** `event_wait` reads in-process state only. It never sends a request and never books a fill or a cancel (asserted in tests).

**Tests:** `tests/test_l5_btc5m_c6_latency.py` (21 tests) covers:
- flags off leaves the STEP line unchanged;
- with same-cycle replace, venue calls happen in the order cancel, then terminal re-read, then submit;
- no replacement when the cancel is unconfirmed (the reservation stays held), when the re-read shows a fill, or when the shared reservation is exhausted;
- the MEASURED fields appear in both the unit test and the real session;
- **a 12-update book flicker produces 0 extra submits or cancels with the guard on** (the control run without the guard churns);
- the guard never keeps the more expensive order;
- the event loop: heartbeat; size-only updates not waking; rate limit holding under a price change every slice; an owned hint waking and a foreign one not; a pending cancel waking; bounds; runner routing only with the flag on.

## Engine plumbing: the shared engine's hook (owner scope revision)

There is **no blanket fast-move cancel rule**. One was drafted and then removed before push; it is not in the branch. The decision to keep or cancel a resting order belongs to the shared engine on `dev/l5-btc5m-c6-integrated`. This branch supplies only the plumbing the engine needs.

- **Hook, behind `L5_BTC5M_ENGINE_HOOK=ON`.**
  - The engine registers itself with `ex.set_resting_hook(fn)`.
  - The executor calls `fn(view)` on every step, after the signed poll and before the decision. With the event loop on, that means every market-move, fill-hint or cancel wake.
  - `view` holds our open orders (client ids only, no venue ids), the ledger inventory, the step's book, and the wake event (reason plus local detection time).
  - The engine returns `{"cancel": [client_order_id, ...]}`.
  - Each named order that is ours and open is cancelled at once by exact venue id through `_cancel`. Only the reconciliation re-read in `_read` confirms it.
  - The hook cannot place orders or touch orders it does not own. An exception or a malformed answer does nothing.
  - The replacement follows in the same cycle through the normal decision and `_place`; the Win-Win cancel path also uses `SAME_CYCLE_REPLACE`.
- **MEASURED, with `L5_BTC5M_LATENCY_MEASURE=ON`:**
  - `event_to_cancel_request_s`: from detection of the wake event to the first cancel request.
  - `cancel_request_to_confirm_s`: from the cancel request to the terminal re-read, in the same step or a later poll.
  - `fills_while_cancel_in_flight`: quantities booked on an order whose cancel had already been sent.
- **Tests:**
  - the flag off means no call;
  - exact-id cancel, then the terminal re-read, then a replacement submit in the same step;
  - foreign or unknown ids are refused;
  - a hook error does nothing;
  - the MEASURED intervals, including a fill that beats the cancel (booked by the re-read);
  - an unconfirmed cancel is confirmed on a later poll, with nothing placed while it is in flight;
  - the event loop hands the wake event to the executor.

The module is `src/l5_btc5m_c6_timing.py`. The executor imports it lazily so that its import allow-list stays unchanged.

## Latency on its own, against C5 (MODELLED)

C5 has the same loop timing as C4: a fixed 5 s sleep after the work.

| Interval | C4/C5 MEASURED | C6 MODELLED (flags on) | Basis |
|---|---|---|---|
| fill-to-decision, unblocked iterations | p50 3.86 s | ~0.8 s p50, ~1.3 s p95 | Steps run at the 1.0 s minimum interval because the book moves several times a second: a uniform 0–1 s wait plus ~0.3 s of pre-decision work and poll. The gate-blocked tail (24% of iterations, p95 32 s) is **unchanged**. |
| cancel-confirm to replacement submit | p50 5.82 s; 0 of 106 placed in the same step | ~0.3–1.6 s; ~0.2–0.4 s with `L5_BTC5M_STEP_ACCOUNT_SNAPSHOT=ON` | Re-read ~0.17 s, plus up to ~1.3 s waiting on the read limiter for `_place`'s two signed reads, plus the submit. |
| decision to venue ack | 1st order p50 0.45 s, p95 1.52 s; 2nd order p50 2.09 s | Unchanged by these flags; 2nd order ~0.5 s with the snapshot flag | Submit path untouched. |
| loop interval | p50 5.28 s | 1.0–2.0 s | |

**Read budget:** up to 1 iteration per second, against a shared limiter of `PMUS_RPS` 1.5. Polling two resting orders every second exceeds that, so the limiter will stretch cycles to about 1.3–2 s. Recommendation: run C6 with the snapshot flag and a minimum interval of 1.5–2.0 s.

## Outcomes on C4 windows (MODELLED)

The harness `c6_sim_harness.py` runs the real runner, executor and Win-Win path against the fix2 simulated venue, using C4 recorder ladder book paths (`path_*.json`, built by `extract_book_path.py`). Results are in `sim_out/`. Run it with `python -m pytest -p tests.conftest analysis/l5/btc5m/c6_latency/c6_sim_harness.py`.

| Window | Config | Steps | Submits | Cancels | Sim settlement |
|---|---|---|---|---|---|
| 1400 | C5 baseline | 54 | 11 | 10 | -0.225 |
| 1400 | event loop + same-cycle | 220 | 11 | 10 | -0.225 |
| 1400 | + reprice guard (2 ticks) | 220 | 6 | 5 | -0.225 |
| 1355 | C5 baseline | 54 | 10 | 9 | -0.085 |
| 1355 | event loop + same-cycle (with or without guard) | 218 | 7 | 4 | +0.049 |

**These simulator caveats dominate:**
- Replay has no parity with live.
- The simulator uses a fixed p_up of 0.63 and opens at t=0.
- It fills on a book touch, and it evaluates fills **only when a step reads the book**. Faster stepping therefore "catches" transient touches that a real venue would have filled at any cadence. **The simulated 1355 gain is that artifact and is not credited.**

**Window 1400 (live):**
- The fill at 14:00:16.3 was detected in the 18.1 step, and the 0.57 partner's cancel was confirmed in that same step.
- The 0.58 replacement went out only in the 24.1 step: a one-step lag that repeated on every rung.
- Same-cycle replace places each rung about 5–6 s sooner (the simulator shows the same shift: t=2.5 instead of t=10).
- The outcome does not change. The DOWN ask never reached our 0.57–0.59 during the 11.7 s break-even (BE) window: the ask bottomed at 0.59, and no prints went through our price.
- The binding constraint is the price cap and HOLD_BETTER (class c in `c4/ONE_SIDED_7.md`).
- Modelled recovery from latency alone: **$0.00 of the -$0.16**.

**Window 1355 (live):**
- The fill came 70 ms after placement. The pair <= 1.02 window was open from 10.8 to 16.5 s, but the first step to see the fill ran at 17.8.
- With the event loop, the fill would be known after about 1–1.3 s.
- But the completion is a maker bid at about 0.66, while the ask was at least 0.81 after the window closed. Only a cross (currently disabled; an owner decision) could have used the faster detection.
- Modelled recovery from latency alone: **$0.00**. With an approved defensive cross, about $0.05–0.10 expected (per `ONE_SIDED_7.md`).

**Conclusion:**
- The correction removes the scheduling delays: the replace cycle drops from about 5.8 s to under 1.6 s, and the cadence from 5.3 s to 1–2 s.
- C6 will record the three intervals live as MEASURED fields.
- On the C4 evidence, latency alone does not recover the 1400 or 1355 losses: those are bound by the completion price policy and by having no cross.

## Owner gates
Turning on any of these flags is a live configuration change. It requires the owner's explicit approval for the exact SHA.

