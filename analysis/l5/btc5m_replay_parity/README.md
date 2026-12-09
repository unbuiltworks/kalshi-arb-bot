# BTC5m replay/live parity (2026-12-09, OFFLINE)

Directive #251 comment 7537831469. Pre-registration `PREREGISTRATION.md` (6a13b766, committed before results).
Script `parity.py`, aggregates `result.json`, recorder burst sizes `burst_sizes.py`. Inputs: exp40 rows (e0f8d6b1;
106 lane orders, 67 venue fills, 36 windows, C1630/C1845/C2105 on 2026-12-08), recorder dumps of exec-attribution
(tape A) and a fresh read-only re-pull of recorder 71b6ea99 (tape B). No order, deploy, arming, limit or variable change.
Raw logs are not committed.

## 1. Recorder completeness
The old dumps came from 500-line `get-logs` pages and lost whole emissions. A re-pull filtered by tag, each page under
500 lines, recovers them: trade emissions missing 102 -> 3, ladder 34 -> 15. That changes nothing downstream: trade rows
overlap between emissions, so the union is identical (110,389 trade rows, 80,587 ladder states in the 36 windows).
The remaining losses are the caps:

| per window (36) | ladder (cap 40) | trades (cap 200) |
|---|---|---|
| emissions at cap | 37-58 of ~60 (1,862 total) | 0-9 (72 total) |
| seconds without retained rows, median [max] | ~16 [28] | ~0.3 [5.0] |
| missing emissions after re-pull | 0-2 (15) | 0-1 (3) |
Per-window rows are in `result.json` `missingness.B_repaired.per_window`.

Own fills on the tape: 64/67 venue fills appear as a print with our exact price and qty. Timed by venue `trade_time`,
the print is within 3 ms of the venue fill (p10/p50/p90 -0.003/+0.001/+0.003 s). Timed by recorder receipt `t`, which
both replays used, it is +0.03/+0.07/+1.61 s. The 3 missing own prints sit next to trade-capped emissions.

## 2. Order lifecycle (venue vs lane vs replay)
There are 106 lane orders: OPENING 37 filled, 14 cancelled, 16 rejected; COMPLETION 30 filled, 8 cancelled, 1 rejected.
There are 0 partial fills, 0 fills without a fill record, 0 rejects with a fill, and every order has a venue id.
- Decision to venue create: median 0.052 s, max 1.59 s.
- Time to fill: median 1.54 s, p90 14.1 s.
- Cancel lifetime: median 5.3 s. Reject lifetime: median 0.002 s.

Replay with venue-time prints (PRINT_ONLY_TOUCH) predicts 65/67 fills and 0/22 false fills, with median fill-time
error 0.00 s. The 2 misses are the capped own prints. There are 0 same-side EXTEND fills, so accumulation is not
tested live.

## 3. Parity (pre-registered tolerances; PASS/FAIL)
| level | receipt time (attrib) | venue time, TOUCH_PRINT | venue time, PRINT_ONLY_TOUCH (post-hoc) |
|---|---|---|---|
| L1 orders: recall / false fill | 0.70 / 0.18 FAIL | 0.97 / 0.09 PASS | 0.97 / 0.00 PASS (0.91 / 0.00 with +0.45 s ack) |
| L2 live orders replayed: diff $ / windows within $0.002 | -0.006 / 17 FAIL | +0.037 / 32 FAIL (2 ladder false crossings) | +0.006 / 34 PASS |
| L3 controller (repro LIVE_SIM_APPROX) per share vs live -0.011 | +0.030 (gap +0.040), openings matched 0/36 FAIL | +0.026, 0/36 FAIL | +0.028 zero latency / +0.018 measured, 0/36 FAIL |
| L3 anchored on the live opening fill | -0.014, 36/36 PASS | -0.014 PASS | -0.014 PASS |

Two choices in that table came from diagnosis after the pre-registration: the venue-time basis and the
PRINT_ONLY_TOUCH rule. They are disclosed, not pre-registered. L1 is partly circular, because a live fill creates its
own print. Without our own print, PRINT_ONLY_TOUCH still gives recall 0.94 and false fills 0.

**Divergence sources for the +0.030 vs -0.011 gap (about +0.040 per share):**
- **Opening selection: the whole gap.** Anchoring the opening on the live fill and replaying only the completion closes
  it to -0.003 [-0.006, -0.001]. This is why the completion-opt LIVE_SIM matched 35/35: it is anchored too.
- **The replay controller is not the frozen controller.** repro LIVE_SIM_APPROX posts both sides at the tape bid on a
  2 s grid. With zero latency, both sides fill in the same step in 12-18 of 36 windows and lock about +0.03, so the
  +0.030 is mostly this artifact. Live opens one side at the lane price, on the lane's step times. The replay opening
  (side, price within 1 tick, time within 5 s) matches live in 0/36 windows, or 1/36 one-sided.
- **Latency** removes about 0.012-0.015 of the gap. It does not close it.
- **Missing prints** account for 0.000: tape A and tape B give identical results.
- **Fill rule and time basis** matter at the order level (L1/L2), but are only about 0.004 at L3.
- **Rounding, price grid and fees:** 0 off-grid prices, fees $0.
- **Weighting:** none. Both sides are per window divided by the first-fill quantity.

## 4. Audit: -0.006 vs -0.011
Both come from the same 67 fills and the same -$0.0183. They use different denominators:
- -0.0057 is the mean of (value - px) per fill.
- -0.0034 is the share-weighted mean (-$0.0183 / 5.45 shares).
- -0.0106 is the mean over 36 windows of window P&L / first-fill qty.

The quantity is constant within every window, so -0.0106 = -0.0057 x 67/36. That makes it a per-window sum over
1.86 fills, not a per-share price. Rounding, sample and fees play no part (0 off-grid prices, fees $0).

## 5. Decision (pre-registered): parity NOT reached at L3, so strategy ranking is STOPPED
Order-level and live-order replay parity are reached under the venue-time print rule. Controller-level parity is not:
no replay reproduces the frozen controller's opening (0/36). Opening fills are where the adverse-fill evidence sits.
Queue selection is evidence that fills are adverse; it does not show that queue position causes it. Comparing a
queue-aware maker, a selective taker or same-side accumulation needs replayed openings. So no strategy comparison
was run.

### Missing evidence
1. A faithful offline driver for the frozen controller (7c53618e/c4565cbc), run on tape B. It must reproduce the
   lane's opening side, price and step times; target at least 30/36 openings. This is a replay-harness gap. It is
   not a recorder gap.
2. Queue-aware counterfactual fills. A print at our price fills the live order, but a hypothetical order behind
   225-500 displayed shares may not fill. Exchange queue data is not available. The ladder size at our price is
   receipt-timed and capped, so any queue model is an estimate.
3. Venue timestamps on ladder states. Ladder `t` is receipt time only, and 2 of the TOUCH false fills are ladder
   crossings that never traded.
4. The 3/67 own prints lost to the 200 trade cap, and about 16 s per window of ladder history lost to the 40 cap.

### Recorder correction (for owner approval; nothing deployed)
- Use the reviewed 8e34412e caps (`PMUS_WS_LADDER_LOG_CAP=80`, `PMUS_WS_TRADES_LOG=500`,
  `PMUS_WS_TRADES_LOG_MARKETS_PER_DOC=2`); the Sports package on dev/l5-recorder-book-cap is not edited here.
- **Sizing check (measured on tape B, btc-updown-5m):** new trade rows per market per emission are p50 50, p90 112 and
  p99 200 (at cap); 80 of 2,220 emissions are capped. From the capped emissions' retained-row rate, a full 5.13 s
  interval holds about 213 rows at p50 and 319 at max. 500 is enough, at 1.6x the worst observed burst, and stays at
  or below the 500 per-market buffer. Ladder states implied per emission are p50 42, p99 51 and max 63, so 80 covers
  every capped BTC5m emission.
- **One small completeness addition (not in 8e34412e):** add `trade_time`-ordered emission plus a `dropped_rows`
  counter per market. The cap would then be audited from the doc itself instead of inferred. Ladder rows should
  also carry the venue book timestamp, if the feed provides one.
- **Replay fixes in this branch:** time prints by venue `trade_time`, not receipt. Do not use receipt-timed ladder
  crossings as fill evidence.
