# Early recovery of a stranded opening: the correction (default OFF)

Base: 6deaf4400002c451243d04d8b14ba1ee87d6b5eb. Offline only. Nothing here is realized P&L. Incident figures are
log values priced through the production planner (`TO.plan_light_partial`). Sim runs are SIMULATED over recorded
books.

## Switch
- `L5_BTC5M_EARLY_RECOVERY` must be exactly `ON` (default off). Anything else gives today's behaviour, and a
  test shows the event stream is byte-identical.
- `L5_BTC5M_EARLY_RECOVERY_DELAY_S` is an integer 0..10. Unset means 0 (immediate: the step that first sees the
  fill).
- `L5_BTC5M_EARLY_RECOVERY_MOVE_TICKS` is an integer 1..20. Unset means **6**.
- An unreadable or out-of-range value turns the whole correction OFF.
- The correction is ignored when `L5_BTC5M_OPEN_PATIENT_WAIT_S` is set, because that switch promises the taker
  is never earlier.

## What it changes (and only this)
The change sits in the opening taker recovery (`_mh_fallback`, `src/l5_btc5m_execution.py`). It applies when one
opening leg has filled and the other has not; that path only runs when there is a gap. The existing trigger is
30 s wait / 20-tick move (live values). The correction also counts the trigger as met when **both** of these hold:
- the time since the first fill is in `[delay, delay + 10 s)`, and
- the light side has moved against us by at least MOVE_TICKS. The measure is the trigger's own `moved_ticks`:
  the light best bid above the light reference, on the same basis as fb_move_ticks.

Elapsed time alone never fires it. An unknown fill time or move means no early trigger. An elapsed of about
−0.02 s counts as 0. The same rule applies again in the re-check after the light leg is withdrawn.

Everything after the trigger is unchanged and must still pass:
- fresh book and the haircut depth walk;
- venue fee rounding;
- the $1.15 all-in pair ceiling, the $0.08/ct limit and the $0.40 cumulative allowance;
- window and any-subset risk, the shared reservation room and the slot bound;
- the exact-id cancel of the resting light leg, confirmed terminal before the cross;
- reconciliation.

No limit is changed; a test checks this.

### Why the trigger needs a move
Coordinator timelines show that in all 7 successful openings today, the second maker leg filled 5–23 s after the
first. A rule based on time alone (immediate or 5 s) would have fired on all 7.

The move threshold of 6 was chosen as follows:
- Seeds sit about 4 ticks behind each bid. When the heavy leg fills at the touch, the light bid rises by about
  that much.
- 00:50Z (sim) was a normal late maker completion and moved 1 tick.
- 19:20Z moved 8 ticks at fill + 0.03 s.
- So 6 sits above the normal-fill move and below the 19:20Z move. The tests show 19:20Z fires for any
  threshold from 1 to 8.

## Incidents (log values)
| | immediate, move ≥ 6 | 5 s | patient (today) | settled |
|---|---|---|---|---|
| 19:20Z, UP 5 @0.44 | moved 8 at +0.03 s. Crosses DOWN 5 @0.60, fee 0.13, pair 1.0664 → **−0.33 in both outcomes** (saves 1.87) | +6.4 s: pair 1.1726 > 1.15, then LIGHT_ABOVE_CAP. No cross | no cross | −2.20 |
| 15:15Z, UP 5 @0.43 | moved **0** at −0.02 s (seed basis). **Does not fire**. A cross would have locked −0.09 | +6.4 s: 0.1147/ct > 0.08. No cross | no cross | −2.15 |
| 10:25Z | no book or move in the evidence. If it crossed at the 1 − heavy bound: −0.13, saving ≤ 1.72 | – | – | −1.85 |

- The planner reproduces each logged plan exactly: limit, fee, pair_all_in, charge and refusal reason.
- Depth at the cross: 46.22 contracts at 19:20Z and 713 at 15:15Z, against 5 needed.
- **15:15Z cannot be told apart from a healthy fill by the move.** The light bid had not moved, so the default
  rule gives up that rescue. A threshold of 0 (time alone) is not allowed, by design.

## Maker sacrifice (`analysis/l5/btc5m/early_recovery/sacrifice.py`)
The script takes the coordinator's opening-timeline table: the built-in 2026-12-17 table, or a CSV with the same
columns.

The light ask at the first fill is recorded only for 19:20Z and 15:15Z. For every other window it is bounded
below by 1 − heavy price: the heavy maker fills when the heavy bid reaches our price. So each sacrifice figure
below is a **lower bound**.

| paired window | maker pair | taker pair at fill (bound) | surplus given up if it fired |
|---|---|---|---|
| 1000z | 0.90 | 1.028 | ≥ 0.64 |
| 1015z | 0.91 | 1.026 | ≥ 0.58 |
| 1510z | 0.91 | 1.024 | ≥ 0.57 |
| 1900z | 0.89 | 1.026 | ≥ 0.68 |
| 1905z | 0.91 | 1.022 | ≥ 0.56 |
| 1910z | 0.91 | 1.028 | ≥ 0.59 |
| 1915z | 0.91 | 1.014 | ≥ 0.52 |
| **sum** | | | **≥ 4.14** |

- Rule based on time alone: gives up at least 4.14 to save about 5.65. The 10:25Z part of that saving is a
  bound, and 10:10Z is unknown. Net is about +1.5 at best, which depends on the bounds and does not justify it.
- Move rule (6 ticks):
  - It fires on 19:20Z and saves 1.87.
  - It does not fire on 15:15Z.
  - **For the 7 paired windows the move at the first fill is not in the evidence.** Whether it fires on them,
    and what that would cost, needs their recorded books. Put the column `moved_ticks_0` into the table to
    compute it.
  - The one recorded healthy case, 00:50Z in the sim, moved 1 tick and is kept as a maker completion.

## Accumulation after a loss-making completion
Test: `test_accumulation_continues_after_a_loss_making_completion_SIMULATED`, 01:40Z.
- The completion: UP 0.28 maker + DOWN 0.74 taker + fee. Worst case −0.01 in both outcomes.
- In the same step the controller places a two-sided maker set, UP 0.22 + DOWN 0.67 = 0.89 (ACCUM_2S), and keeps
  working both sides maker-only for the rest of the window.
- Each add is admitted on its own pair economics plus the any-subset limits: floor ≥ −window_loss, unmatched,
  side and exposure caps.
- No guard was found that compares an add against the whole opening deficit.
- After a loss opening, retention is NOT_PROTECTED by default (`DI.retention`,
  `src/l5_btc5m_dynamic_inventory.py:193-196`). The optional `L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD`
  (`WW.loss_open_required`, `src/l5_btc5m_winwin_seed.py:755`) protects min(high-water − budget, floor). That is
  not a deficit-recovery requirement either.
- Not shown:
  - that such adds fill, or recover the deficit;
  - behaviour at 5-contract stage limits. A direct `DI.engine` call with a hand-built 5/5 inventory returned
    HOLD_RISK for both the loss pair and a profitable pair. So that outcome comes from my harness or config, not
    from the loss, and it is unverified.

## Latency, reservation, uncertainty
- **Cancel latency.** The cross needs the resting light leg confirmed terminal in the same step. If it is not,
  the result is CANCEL_PENDING and the next step comes about 6 s later, which at 19:20Z was too late.
  `L5_BTC5M_FB_FAST_CANCEL_CONFIRM=ON` adds one more read in the same step. The 19:20Z log shows an order-ack
  round trip of about 0.09 s; the cancel-confirm latency is not in the evidence. **The rescue assumes the cancel
  confirms in the same step.**
- **Fill.** A limit at the ask is not a guaranteed fill: the price moved from 0.60 to 0.71 within 6 s.
- **Reservation.** The 15:15Z block started 42 s after the fill. At 19:20Z no block is recorded. The check runs
  unchanged.
- **Evidence size.** Two recorded incidents and one sim. The default threshold is not validated on the paired
  windows' books.
- **Next step.** A disarmed or shadow run that logs `by_early` / `moved_ticks` on every opening. After that,
  any change needs an owner decision for an exact SHA.

## Owner scope A–D (status)
**A. Private-stream wake: no new code, because it already composes.** `L5_BTC5M_OWN_FILL_WAKE=ON`
(src/l5_btc5m_runner.py:4806-4926) turns these hints into an earlier start of the *next full reconciliation step*:
- a print through our price;
- the book leaving our price;
- with `L5_BTC5M_PRIVATE_ORDER_STREAM=ON`, an order event from the private stream.

That step is the unchanged loop body: gates, the signed venue poll, then `Btc5mExecutor.step`, which runs the
opening recovery and this trigger. So the venue read stays the record of truth, and a hint never books a fill.
Polling cadence is the fallback. Hints are deduplicated (each print used once, plus the order-event sequence
checks). The wake fails closed on any UNCERTAIN order, a cancel pending or a gate refusal. It adds no requests.

Detection lag:
- 19:20Z: venue fill at 44.8 s, first evaluation at 50.3 s, a lag of 5.5 s. At 50.3 s the DOWN ask was 0.60.
  At 44.8 s it was at least 0.56 (bound 1 − 0.44). A cross at 0.56 would lock −0.14 instead of −0.33, if the
  wake fires at the fill.
- Caution: at the moment of the fill the light move is about the seed offset (~4 ticks). So with fast detection
  the 6-tick move rule may NOT fire until the move develops. Speed and the move gate pull against each other.
- 15:15Z: fill at 104.3 s, evaluation at 104.6 s. A lag of 0.3 s, so nothing to gain from waking.

**B. One record per recovery.** The fallback trace carries `er_path` (only with the switch ON):
- `fill_t_s` (the venue fill time as reconciled), `step_t_s`, `elapsed_s`;
- `decision_unix`, `cancel_req_unix`, `cancel_done_unix`;
- the send time in `attempt.t_send_unix`.

Not yet in that record: hint receipt time (the runner has it in the wake log), and ack and execution time (they
come from the reconciled order row). Joining them needs a log join, not a new field.

**C. Economics first.** The cross is decided only by the unchanged plan, from the fresh book:
- executable depth, fees, the 1.15 all-in ceiling, $0.08/ct, and the $0.40 cumulative allowance;
- the PARTIAL plan sizes the largest quantity that still passes.

The move gate is a secondary *eligibility* test: "is the maker leg being lost?". Its default comes from structure,
not a fit. Seeds rest about 4 ticks behind the bid, so a normal heavy fill moves the light bid by about that much.
A gate at or below the offset would fire on every healthy fill. 6 is offset + 2.

Sensitivity rather than an optimum:
- 19:20Z fires for any threshold from 1 to 8.
- 15:15Z fires for none.
- 00:50Z (sim, 1-tick move) is converted only at a threshold of 1.
- The paired windows are unknown until their books are joined.

Not implemented: a headroom-erosion gate (fire when the ceiling headroom is shrinking between steps). With steps
about 6 s apart, at 19:20Z the headroom was gone by the second look, so that gate would never get a second
reading.

**D. Accumulation after a loss.**
- Opening completed at −0.01 in both outcomes (01:40Z sim, recorded book): the controller keeps placing
  two-sided maker sets.
- With a constructed reversal at 60–70 s and trade-through fills (a what-if), it ends at **UP +0.2825 /
  DOWN +0.0325**, both positive, with no further taker order.
- No blocker found. In particular, no guard compares an add against the whole opening deficit.
