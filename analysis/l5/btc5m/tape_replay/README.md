# Unchanged controller on the recorded tape: recovery alone vs combined, 239 windows

OFFLINE, MODELED. Sources at 757ab0d33, no change. Tape: public top-of-book rows from the verified 12 Dec
19:00Z - 13 Dec 15:00Z calibration export (see `../public_add_complete/SHA256SUMS`), scored at each window's
recorded settlement. Script `tests/research_tape_replay.py`; rows built by `mkrows.py`; summary by `tr_sum.py`.
All 239 windows kept, one-sided ones included; 0 replay errors.

**Fill model and its limit.** The harness fills a resting order only when the recorded top-of-book moves
THROUGH its price. No public trades, no queue. This selects fills that happen as the price moves against the
order, and it has not shown parity with live execution (no live campaign ran in this period). Absolute
results below are therefore NOT evidence about profitability; only the difference between the two arms on
identical inputs is meaningful, and it is small. Not fill evidence, not realized profit. Taker fee
ceil_cent(0.11 q p (1-p)); maker 0; no rebate or reward. Lot 0.50.

| opening | arm | settled sum | positive / negative / flat | two-sided (n, sum) | one-sided (n, sum) | crossed | fees |
|---|---|---|---|---|---|---|---|
| default | recovery | -10.52 | 71 / 159 / 9 | 192, -3.91 | 38, -6.61 | 147 | 2.71 |
| default | combined | -10.21 | 80 / 150 / 9 | 192, -3.14 | 38, -7.07 | 146 | 2.68 |
| at bid | recovery | -7.85 | 86 / 145 / 8 | 198, -2.31 | 34, -5.54 | 139 | 2.55 |
| at bid | combined | -7.94 | 86 / 145 / 8 | 197, -1.72 | 35, -6.22 | 139 | 2.54 |

Combined minus recovery:

| opening | windows where inventory differs | better / worse / same | sum of gains | sum of losses | net | extra outlay |
|---|---|---|---|---|---|---|
| default | 57 | 34 / 18 / 5 | +0.917 | -0.611 | +0.307 | +2.11 |
| at bid | 59 | 34 / 22 / 3 | +0.649 | -0.741 | -0.092 | +2.97 |

- Combined mode changes about a quarter of windows. It helps two-sided windows (+0.77 default, +0.59 at bid)
  and hurts one-sided ones (-0.46, -0.68). The net is +0.31 and -0.09: no demonstrated difference.
- Worst window is slightly worse with adds (-0.329 vs -0.290 default; -0.334 vs -0.310 at bid).
- One-sided windows are 14-16% of windows and carry 63-78% of the modeled loss in each arm.
- Reasons are recorded per window as the set of plan refusals at admitted steps (`reasons`); a window usually
  mixes several, so the per-reason split in the summary JSON is by combination, not by single reason.

What would make this usable: a parity check. Replaying 14 Dec (Campaign 8) and 20 Dec (Campaigns E/F) against
our actual fills needs the public tape for those days, which is not in the bucket.

## Superseded 2026-12-21

`tape_replay_239.json` and `tape_replay_239_summary.json` moved the first quote of every window to t=0.
Corrected outputs: `tape_replay_239_receipt.json`, `tape_replay_239_receipt_summary.json`. See `TRACE.md`.
