# BTC5m completion forensic, campaign `btc5m-ww-20261208-1630z` (commit 5f547e46)

Offline, read-only. Sources: the lane's `L5_BTC5M_STEP` / `SESSION_REPORT` / settlement lines and the
recorder's authenticated trade tape (`PMUS_TRADE_ROWS`, venue trade timestamps, every print of the
5-minute market). No raw logs, order ids or balances are kept here.

**Labels.** Fills, settlements and book/tape observations are venue-confirmed or measured. Every
statement about an order that was *not* sent is a counterfactual and is labelled as one; no hindsight
fill is treated as executable. Nothing here is a proven rule.

## 1. What happened in the two stranded windows

| | 1640z | 1700z |
|---|---|---|
| Opening (maker, filled) | UP 0.35 | DOWN 0.37 |
| Rested before fill | 0.04 s | 1.52 s |
| Fill to detection / completion order | 5.45 s | 3.96 s |
| Maker completion sent | DOWN 0.61 (pair 0.96) | UP 0.59 (pair 0.96) |
| Tape after the fill, filled side | never traded above 0.36 | UP never traded below 0.63 |
| Best pair cost any resting completion could have been traded through at (strict trade-through, from fill + 0.1 s) | 1.00 | 1.01 |
| Best taker completion, all-in at fee 0.095*p*(1-p) | above 1.00 on every observation (1.02 on the tape) | 1.02 |
| Settled | -0.0245 | -0.0296 |

In the ten paired windows the same measure (best strictly traded-through pair cost after the opening
fill) was 0.37 to 0.92. The two stranded windows are the two in which the market never came back to
the fill price at all.

* **No fee-adjusted positive-floor completion existed after either fill**, at any pair cap up to 1.00,
  maker or taker, at the tape's millisecond resolution.
* **Cadence did not miss one.** A completion order resting 0.1 s after the fill instead of 4 to 5.5 s
  would not have been traded through either.
* **The selective taker path was reached and refused correctly.** `_completion_cross` runs every step
  with inventory unmatched; its ceiling is `completion_pair_cost - held_avg` (0.90 - 0.35 = 0.55,
  0.90 - 0.37 = 0.53) and the offer was 0.63 or dearer, so `OFFER_ABOVE_CEILING`. The STEP log's
  `hedge` block belongs to the disabled hedge path and is null by construction; the completion's own
  verdict was never logged (fixed, see section 3).
* `HEAVY_SIDE_BELOW_COST` is the refusal of further buys on the *held* side (its bid is below our
  average cost). It says nothing about the completion.

Cause: the opening leg. Both were bids joined on the side the market was moving through.

## 2. Opening hypotheses tested

Outcome label: NEVER_PAIRED (no matched quantity by the end of the window). 38 actual opening fills:
24 on 2026-12-04 (`friday_reference`), 2 + 12 on 2026-12-08.

| Hypothesis | Result |
|---|---|
| Model fair value far above the bid (p_side - price) | No separation. Stranded 0.09 and 0.09 to 0.16; paired openings range 0.02 to 0.22. |
| Own-side mid fell >= 5 ticks since the previous step | Fails. On 2026-12-08 it flags 1640z and two paired windows, and misses 1700z. |
| Faster completion (event-driven fill detection) | Fails for these two windows: nothing to complete against (section 1). |
| Wider completion cap (up to pair ceiling 0.99) | Fails: best traded-through pair cost was 1.00 / 1.01. |
| **Re-opening the same side lower after a post-only REJECT** | Formed on 1640z (UP 0.42 rejected, UP 0.35 sent 5.6 s later). Out of sample on 2026-12-04 it flags 4 of 24 openings: 2 never paired, 1 paired loss, 1 paired win; of the 20 not flagged, 3 never paired. All 38: 3 of 5 flagged never paired against 4 of 33 (one-sided Fisher p = 0.035; 2026-12-04 alone p = 0.18). |

The venue rejects a post-only bid when the offer has fallen to it by the time it arrives. It is the one
pre-fill signal in this data that the previous study (`friday_reference/OPENING_SELECTION.md`, step
records only) could not see.

Settled net of the flagged openings' windows: -0.0682 (2026-12-04, 4 windows) and -0.0245
(2026-12-08, 1 window); of the windows not flagged: +0.0994 and +0.0082 (+0.0075 more on the two
14:10Z windows). **This is not the benefit of the guard.** With the guard on, the flagged opening is
not sent and the window stays flat; what the lane would then have done is unknown, and it may open
later. Five flagged openings cannot carry a threshold, and any guard length from 13 s to 60 s flags
the same five.

## 3. What changed in code (both default OFF)

* `L5_BTC5M_OPEN_AFTER_REJECT_GUARD_S=<seconds, max 60>`: in a window flat on both sides, do not send a
  post-only opening leg on a side where one of our bids was REJECTED unfilled within that many seconds
  at a strictly higher price. Refusal reason `OPEN_AFTER_REJECT_GUARD`. It only drops a PLACE; with
  inventory on either side it does nothing, so it cannot delay a completion.
* `L5_BTC5M_STEP_LOG_COMPLETION=YES`: the completion's own verdict (`cross_why`, offer, limit, fee,
  saving, and how the maker completion was priced) in the STEP log under `sizing.completion`.

## 4. Economics of the pair margin against stranded legs

Ten pairs locked +0.0378 (+0.0038 each); two stranded legs settled -0.0541 (-0.027 each). With the
seven never-paired windows of both days (-0.169, one of them won) a stranded leg costs about 0.024,
so the pair margin pays for a stranded rate of about 12 to 14%. Observed: 2 of 14 on 2026-12-08, 5 of
24 on 2026-12-04. That is at break-even and not distinguishable from it in either direction.
