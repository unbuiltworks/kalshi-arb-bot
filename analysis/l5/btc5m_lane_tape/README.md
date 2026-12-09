# BTC5m lane-tape parity (2026-12-09, OFFLINE): openings PASS, P&L FAIL by $0.0048 -> STOP

Pre-registration: `PREREGISTRATION.md` (45811c26, pushed before any result; tolerance unchanged from 4d4e60cb).
Driver: the frozen 7c53618e controller (`../btc5m_frozen_replay/frozen_replay.py`), wrapped by `lane_tape.py`.
Aggregates: `result.json`. No order, deploy, arming, limit or variable change; Railway get-logs only (read-only),
no variable listed or read. Inputs not committed (lane STEP logs, recorder tape, exp40 rows e0f8d6b1).

## Input tape
Re-pulled `L5_BTC5M_STEP` (tag filter, 12 pages of 147-204 lines) for all three 2026-12-08 campaigns:
**36/36 windows, 1,830 steps** (0383c14a had 34/36; 1630Z and 1635Z are now logged). Book, top sizes, p_up,
schedule, BOOK_UNUSABLE and binding ceiling all come from the lane's own log. Fills: first venue-time recorder
print at side-equivalent <= limit (87f9c37a rule).

Gaps: 6 of 106 live orders have no STEP line within 1.5 s before their create (1640Z t=21.3, 1645Z t=23.4 and
35.8, 1715Z t=18.4, 1845Z t=10.8, 2135Z t=18.3). An unfiltered pull of 16:40:19-16:40:24Z returns nothing, so
those lines are absent from Railway, not filtered out.

## Parity (primary = lane tape, LANE reject, 0.45 s)
| run | openings | replay P&L (live -0.0183) | diff | windows within $0.002 | opening REJECTED->FILLED | verdict |
|---|---|---|---|---|---|---|
| **PRIMARY** | **36/36 PASS** | -0.0035 | **+0.0148 FAIL** (tol 0.010) | **33/36 PASS** | 7 | **FAIL** |
| reject = TAPE_LADDER (4d4e60cb rule) | 36/36 | -0.0678 | -0.0495 | 32/36 | 6 | FAIL |
| reject = PRINT_ONLY | 36/36 | -0.0035 | +0.0148 | 33/36 | 7 | FAIL |
| reject = NEVER | 36/36 | -0.0396 | -0.0213 | 33/36 | 10 | FAIL |
| latency 0.38 s | 36/36 | -0.0035 | +0.0148 | 33/36 | 7 | FAIL |
| latency 0.57 s | 36/36 | +0.0158 | +0.0341 | 33/36 | 1 | FAIL |
| lane book, BRTI p_up (secondary) | 34/36 | -0.0015 | +0.0168 | 33/36 | 6 | FAIL |

The 3 failing windows in the primary:
- **1640Z, +$0.0269 (the whole miss and more).** Live re-quoted UP 0.35 at t=21.3 after the opening reject and
  it filled. The lane step that placed it has no STEP line, so the replay never runs that step. Its next
  steps are therefore stopped by the 30 s open-after-reject guard. This is missing evidence, not a model error.
- **2145Z, -$0.0132.** An opening reject the lane book cannot see: live REJECTED, replay FILLED at 0.41.
- **2155Z, +$0.0031.** A later fill differs.

Without 1640Z the remaining diff is -$0.012. That is post hoc and not a verdict.

## Reject analysis (17 live rejects: 16 OPENING, 1 COMPLETION; venue lifetime 1-3 ms, rejected at insert)
- **On the lane's own book at decision, 0/17 rejects cross**, because `auth_post_only_guard` refuses
  anything that would. A reject model built on the lane book at submit plus 0.45 s therefore reduces to the
  print rule, and the LANE result equals the PRINT_ONLY result exactly. On the controller path it catches 3 of
  the 10 opening rejects.
- **Of the 5 REJECTED->FILLED mismatches in 0383c14a, all remain.** With 36 logged windows there are now 7.
  5 of the 7 cost <= $0.002, because the lane re-quotes a step later at a similar price and that order fills.
  Only 2145Z is material.
- Other books at order level (flags on rejected / non-rejected orders):
  - recorder ladder at create: 6/17 vs 21/89;
  - the lane's next step book: 11/17 vs 29/89.
  - Neither discriminates.
- **7 of the 17 rejects were priced at or below the lane bid with a 1-tick spread, and no recorded book shows
  a cross** (for example 1920Z UP 0.36 vs 0.36/0.37 on both the lane and the tape). Top-of-book crossing cannot
  explain them. The cause is unknown.
- **The venue gives no reject reason that we have.** The order row kept by `venue_order_evidence` (it keeps
  any key named reason/text/state) shows only `state=ORDER_STATE_REJECTED`, createTime and insertTime.
  Example: 1940Z `E70144MG15PA` in `L5_BTC5M_LAST_TRADED_WINDOW_ORDERS`. The public docs (pmusdocs/orders.md)
  list Rejected only as a state.
- **`open_after_reject_detail` never appears**: 0 `refused_detail` entries, even though 21
  OPEN_AFTER_REJECT_GUARD refusals were logged in C1845 and C2105. 7c53618e's logging was not in the deployed
  build for these campaigns.

## Decision (pre-registered): STOP, no strategy comparison
O passes (36/36) but P fails (+$0.0148 > $0.010; 33/36 windows passes). The queue-aware maker, selective taker
and same-side accumulation arms were not run.

## Missing evidence -> minimal LOGGING-ONLY change
1. **Lost STEP lines** (6/106 live orders without a STEP). Needed: one durable line per submit, independent of
   the large STEP line.
2. **The book and clock at submit**, not at step start: the book the step priced on, and the local
   send/ack wall clock. Venue createTime is already in the order row.
3. **The venue's reject reason**, if the submit ack carries one. The order row does not.
4. The 7c53618e `refused_detail` logging, deployed.

Proposed change: branch `dev/l5-btc5m-submit-evidence-log` from 7c53618e. `L5_BTC5M_SUBMIT_EVIDENCE_LOG=YES`
(default off) prints one `L5_BTC5M_SUBMIT_EVIDENCE` line per successful submit. The line carries the market,
coid, side/price/qty/post_only, the step book's scalars (and `depth_at_decision`), the local time before and
after `transport.submit`, and the ack's descriptive scalars (same key filter as `venue_order_evidence`).
It decides nothing and swallows its own errors. Off, it is bit-identical.
