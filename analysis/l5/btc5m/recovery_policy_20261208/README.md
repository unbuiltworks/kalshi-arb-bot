# BTC5m inventory recovery policy: evaluation and default-off mechanism (2026-12-08)

Offline, read-only. Nothing here is deployed, armed or enabled, and enabling it needs separate
authorization. Base commit `c4565cbc`. No raw logs, order ids or balances are kept here.

**Labels.** Fills and settlements are venue-confirmed. Book prices are the lane's own STEP
observations (the points at which the lane can act). Every action that was not sent is a
counterfactual priced at the book of that step; no later print is treated as executable. Nothing
here is a proven rule.

## 1. Result in one paragraph

No recovery action shows a credible benefit over HOLD. Completing at a small controlled loss
(all-in pair cost up to 1.00 to 1.05) is **negative on both days**: it fires almost only on legs
that later paired as maker (24 of 28 fires, pooled), and it never fires on the legs that were truly
stranded, because by the time a leg is recognisably stranded the other side costs 1.17 to 1.30
all-in. Selling the leg is not a separate action on this venue (section 3). An unbounded stop
(act once the leg is 15 or more ticks under water, or after 30 s unmatched at any price) is
positive in sign on both days, but the amount is what a handful of binary settlements produce by
chance (z about +0.6 against a calibrated market), and a replay of the mechanism as implemented,
with its existing guards, gives about zero. The mechanism in section 5 is delivered default OFF
because it is sound and bounded, not because the evidence asks for it.

## 2. Data and method

| Day | Windows with our fills | Never paired | Book observations |
|---|---|---|---|
| 2026-12-04 (`btc5m-campaign-20261204-1505z`) | 24 | 5 (one won) | lane STEP books, 5 to 7 s apart; some windows sparse (3 to 15 steps) |
| 2026-12-08 (14:10Z campaign, 2 windows; `btc5m-ww-20261208-1630z`, 12 windows) | 14 | 2 (none won) | lane STEP books about 5 s apart, plus the recorder trade tape (venue trade time) |

* **Lot ledger.** Every fill first matches the oldest open lots on the other side (FIFO); the rest
  opens a lot. A lot's HOLD value is what actually happened to it: matched pieces at
  `1 - p - p_other`, the remainder at settlement. The ledger reproduces the venue-settled result
  of all 24 windows of 2026-12-04 exactly (+0.0312) and gives -0.0088 for the 14 windows of
  2026-12-08 (twelve pairs +0.0453, two stranded legs -0.0541).
* **Policy.** A trigger is tested at each step on each lot's still-unmatched remainder and fires
  once per lot, at the first step where it holds, if the displayed size covers the quantity.
  Value of acting: `qty * (1 - p - ask_other - fee)`, fee `0.095 * p * (1 - p)` per share. The
  result is compared with the HOLD value of the same remainder.
* **Limits.** (a) 5 to 7 s resolution; an action between steps is not modelled. (b) On 2026-12-04
  the controller quoted both sides and accumulated (up to 25 fills a window), so removing a lot's
  later matches is an approximation there; on 2026-12-08 (one pair a window, completion sized to
  the deficit) it is exact. (c) 38 windows, 7 never-paired legs. (d) The venue charged a fee of
  0.0000 on all 19 taker fills of 2026-12-04 (quantities up to 0.09), so the modelled fee may
  overstate the cost at this size; every table was also run with fee 0 and no conclusion changes.
  That observation is not a fee schedule and must not be relied on without the venue's own.

## 3. HOLD, COMPLETE and SELL are two actions here, not three

The venue has one instrument per window and two order intents (buy long, buy short). Buying DOWN
at its offer is the same wire order as selling UP at its bid: one price (`bid_up = 1 - ask_down`),
one fee (`p(1-p)` is symmetric), one fill. `src/l5_defensive_completion.py` documents the venue
cashflow that shows it. So "complete at a controlled loss" and "sell the leg" have identical
economics by construction, and the executor has no sell path (`ONLY_MAKER_BUY_SENT`). The maker
variant of a sale (post-only at the leg's own ask) is likewise a post-only bid for the other side
at its own bid. The comparison is therefore HOLD against COMPLETE, taker or maker.

## 4. Evaluation

### 4a. How many states, and what happened to them

Lots still partly unmatched at least N seconds after their fill (first step at that age):

| N (s) | 12-04 lots / windows | of which never matched afterwards | 12-08 lots / windows | never matched afterwards |
|---|---|---|---|---|
| 5 | 64 / 23 | 18 | 10 / 10 | 2 |
| 10 | 50 / 22 | 16 | 6 / 6 | 2 |
| 20 | 30 / 20 | 15 | 4 / 4 | 2 |
| 30 | 22 / 17 | 12 | 4 / 4 | 2 |
| 60 | 13 / 13 | 9 | 3 / 3 | 2 |
| 120 | 9 / 9 | 5 | 2 / 2 | 2 |

### 4b. Is the leg's own price a fair probability? (so the comparison is not hindsight on losers)

A lone leg bought at `p` and held has expected value `mid - p` per share if the market's mid is
the settlement probability. Both days pooled, quantity-weighted, at the first step of each age:

| N (s) | lots / windows | average cost | own-side mid then | share that settled as winner | HOLD as it happened | acting at that step |
|---|---|---|---|---|---|---|
| 5 | 74 / 33 | 0.413 | 0.404 | 0.324 | -0.0478 | -0.1275 |
| 20 | 34 / 24 | 0.399 | 0.294 | 0.180 | -0.2542 | -0.2187 |
| 30 | 26 / 21 | 0.404 | 0.284 | 0.187 | -0.2456 | -0.1982 |
| 60 | 16 / 16 | 0.468 | 0.213 | 0.110 | -0.2579 | -0.2262 |
| 120 | 11 / 11 | 0.462 | 0.131 | 0.143 | -0.2109 | -0.2183 |

Legs that stay unmatched have already lost 10 to 25 ticks by the time they are 20 to 60 s old, and
they then settled as winners somewhat less often than their mid said (0.18 against 0.29 at 20 s).
That gap is the whole case for a stop; it rests on 24 windows whose outcomes are binary, and it is
gone at 120 s. Never-paired legs alone: 1 of 5 won on 2026-12-04, 0 of 2 on 2026-12-08, at fill
prices of 0.35 to 0.64.

### 4c. Triggers (fee 0.095; change against HOLD in USD; windows fired / helped / hurt)

| Trigger | 12-04 (24 windows) | change | 12-08 (14 windows) | change | both |
|---|---|---|---|---|---|
| unmatched >= 5 s, all-in pair <= 0.99 (a positive floor) | 13 / 2 / 11 | -0.0280 | 1 / 0 / 1 | -0.0039 | -0.0319 |
| unmatched >= 5 s, pair <= 1.00 | 14 / 2 / 12 | -0.0313 | 1 / 0 / 1 | -0.0039 | -0.0353 |
| unmatched >= 10 s, pair <= 1.02 | 11 / 2 / 9 | -0.0203 | 0 | 0 | -0.0203 |
| unmatched >= 30 s, pair <= 1.05 | 7 / 1 / 6 | -0.0322 | 0 | 0 | -0.0322 |
| unmatched >= 60 s, pair <= 1.05 | 2 / 0 / 2 | -0.0081 | 0 | 0 | -0.0081 |
| unmatched >= 20 s, pair <= 1.10 | 13 / 4 / 9 | -0.0194 | 4 / 2 / 2 | +0.0281 | +0.0088 |
| unmatched >= 30 s, any price | 17 / 9 / 8 | +0.0269 | 4 / 2 / 2 | +0.0205 | +0.0474 |
| unmatched >= 60 s, any price | 13 / 9 / 4 | +0.0304 | 3 / 2 / 1 | +0.0013 | +0.0317 |
| leg mid >= 15 ticks below cost, any price | 15 / 10 / 5 | +0.0389 | 3 / 2 / 1 | +0.0086 | +0.0475 |
| <= 60 s left in the window, any price | 12 / 8 / 4 | -0.0494 | 1 / 1 / 0 | +0.0015 | -0.0479 |
| model p(side) <= 0.20 | 15 / 13 / 2 | +0.0282 | 2 / 2 / 0 | +0.0189 | +0.0471 |
| model p(side) <= cost - 0.10 | 15 / 10 / 5 | +0.0498 | 3 / 2 / 1 | +0.0078 | +0.0576 |

The full grid (time 0/5/10/20/30/60/120 s by pair cap 1.00 to 1.10 and none; adverse move 2 to 20
ticks; 60 to 150 s remaining; model p) has the same shape. With fee 0 the bounded-loss rows stay
negative (pair <= 1.00 after 5 s: -0.0600 pooled) and the unbounded rows gain 0.01 to 0.02.

**What a bounded-loss rule costs the paired windows.** "Unmatched >= 10 s and pair <= 1.05" fires
on 30 lots, 26 of which later matched in fact; it gives up -0.0594 of maker pair profit and
recovers nothing, because none of the seven never-paired legs ever offered a pair cost that low
after 10 s. On 2026-12-08 it converts two maker pairs (+0.0028 and +0.0040) into -0.0027 and
-0.0044.

**The two stranded legs of 2026-12-08, per action** (15-tick trigger):

| Window | Leg | HOLD (settled) | COMPLETE, taker | COMPLETE, maker (non-certain) |
|---|---|---|---|---|
| 1640z | UP 0.07 @ 0.35 | -0.0245 | -0.0122 at 48 s (bid 0.19) | -0.0105, traded through 2.5 s later |
| 1700z | DOWN 0.08 @ 0.37 | -0.0296 | -0.0193 at 67 s (bid 0.14) | -0.0176, traded through 137 s later |
| 1435z (paired at 74 s) | UP 0.06 @ 0.71 | +0.0030 | -0.0110 at 47 s | -0.0090 |

The same trigger saves 0.0226 on the two stranded legs and costs 0.0140 on a leg that paired 27 s
later: +0.0086 over 14 windows.

### 4d. Out of sample

| Formed on | Rule chosen there | Result there | Result on the other day |
|---|---|---|---|
| 12-04 | model p(side) <= cost - 0.10 | +0.0498 | +0.0078 (3 fires) |
| 12-04 | leg mid >= 15 ticks below cost | +0.0389 | +0.0086 (3 fires) |
| 12-08 | unmatched >= 20 s, pair <= 1.10 | +0.0281 | -0.0194 |
| 12-08 | unmatched >= 30 s, any price | +0.0205 | +0.0269 |

The deep-stop family keeps its sign in both directions. Against the null that the mid is the
settlement probability (under which every fire costs half the spread plus the fee), the 15-tick
rule is +0.0475 realized on 20 fires in 18 windows against -0.0235 expected, standard deviation
0.109: z = +0.65. For 12-08 alone z = +0.26. The largest z in the grid is +0.78. **The evidence is
insufficient**: the sign is consistent, the size is not distinguishable from chance, and the best
rule was picked from a grid of about ninety.

Per 12 windows the 15-tick rule realized +0.015 pooled (+0.019 on 12-04, +0.007 on 12-08) against
-0.007 expected under a calibrated market. Confidence that the true value is positive: low.

### 4e. The mechanism as implemented, replayed

The policy of section 5 at the bounds suggested there (maker first at the other side's bid for
30 s, then one cross if the existing 10% cost-ratio guard and the loss bounds admit it):
2026-12-04, 9 windows act, change 0.0000 with maker fills unknown (no tape) and every cross
refused by the cost-ratio guard or the trigger having lapsed; 2026-12-08, 3 windows act, -0.0034
(1640z +0.0140 on a maker fill, 1435z -0.0174 on a maker fill, 1700z no fill and the cross
refused). The existing guard refuses a cross whose expected cost at mid exceeds 10% of the
worst-case improvement, which is the case whenever the held leg's bid is below about 0.24: exactly
the deep cases. So at conservative bounds the policy is mostly a 30 s maker attempt.

## 5. What changed in code (default OFF)

The controller already had an opt-in whole-position recovery (`recovery_plan`, reason
`STRADDLE_RECOVERY`; `L5_BTC5M_STRADDLE_RECOVERY_MODE`, `L5_BTC5M_RECOVERY_TAKER`,
`L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT`; frozen hypothesis in
`reports/l5_btc5m_recovery_preregistration_20261204.md`). `L5_BTC5M_RECOVERY_TAKER=0` in production
is its cross switch, off (anything but `YES`). With the pair-cap exemption unset that path cannot
lock a loss at all, and with it set it has no bound on the loss it locks or on how long the leg has
been unmatched. The change parameterizes that path; it does not add a second one.

`L5_BTC5M_RECOVERY_POLICY=COMPLETE` turns on the same recovery with four **required** bounds. With
the switch unset, or any bound missing or out of range, nothing changes and the legacy switches
keep their exact meaning (`SELL` is refused by name: section 3).

| Variable | Range | Meaning |
|---|---|---|
| `L5_BTC5M_RECOVERY_MIN_UNMATCHED_S` | 1 to 300 | the inventory must have been continuously unmatched, as the process observed it, this long |
| `L5_BTC5M_RECOVERY_MIN_REMAINING_S` | 30 to 300 | no new recovery order with less than this left in the window |
| `L5_BTC5M_RECOVERY_MAX_LOSS_PER_SHARE` | above 0, at most 0.30 | held average + price + fee - 1 may not exceed it |
| `L5_BTC5M_RECOVERY_MAX_LOSS_WINDOW_USD` | above 0, at most 0.05 | loss locked by recovery fills of the window, earlier ones included |
| `L5_BTC5M_RECOVERY_TAKER_SLIPPAGE_TICKS` | 0 to 2, default 0 | ticks above the offer the cross may be limited at; fee costed at its worst point |
| `L5_BTC5M_RECOVERY_TAKER=YES` | existing | without it the policy is maker-only |

Under the policy the recovery:

* acts only on existing unmatched inventory, on the lighter side, never beyond the deficit net of
  everything working there; it cannot open or accumulate;
* **stands down when a positive-floor completion is executable at the offer**
  (`POSITIVE_FLOOR_COMPLETION_AVAILABLE`) or when its own order would lock a profit
  (`POSITIVE_FLOOR_IS_COMPLETION`), and when a completion is being placed that step
  (`COMPLETION_IN_FLIGHT`): the completion logic and its pair cap own those;
* keeps every existing limit: the frozen trigger (whole-position mark at mid <= -0.01, t < 270 s),
  one maker and at most one cross per window, the $0.10 recovery notional, side cap, exposure cap,
  unmatched and window-loss ceilings, the depth haircut, the 10% cost-ratio guard, the campaign
  locked-loss and expected-cost guards, and in the executor the taker switch, the envelope's
  `taker_allowed`, the room-bound ceiling, account caps, arming and the loss halt;
* replaces the 0.96 pair cap for its own orders with the explicit per-share loss bound (a
  bounded-loss order cannot satisfy a profit cap; this is the one thing it relaxes, and only for
  orders reasoned `STRADDLE_RECOVERY`);
* reports its verdict every step in `recovery_eval`, now also written to the STEP log as
  `recovery` whenever a recovery mode is on: the candidates (HOLD worst case and mark;
  COMPLETE as maker and as taker with price, fee, pair cost and locked result per share; SELL as
  the same wire order), the chosen action, `locked_loss_per_share`, `locked_loss_window_usd`,
  `expected_locked_result_usd`, the binding bounds and the refusal reason.

The boot line `L5_BTC5M_EFFECTIVE_CONFIG` carries `recovery_policy` (on, or why not) when the
switch is set.

Values the evaluation would point to **if** a bounded probe were authorized (not a
recommendation to enable): `MIN_UNMATCHED_S=20`, `MIN_REMAINING_S=60`, `MAX_LOSS_PER_SHARE=0.25`,
`MAX_LOSS_WINDOW_USD=0.03`, slippage 0, taker switch left off (maker-only).

Tests: `tests/test_l5_btc5m_recovery_policy.py` (switch parsing and ranges, each bound's refusal,
the positive-floor stand-down, slippage, existing caps, end-to-end through the executor, the
unmatched clock). Parity with `c4565cbc`: nine end-to-end scenarios (recovery off, legacy maker,
legacy maker-then-taker; falling, swinging and rising books) produce byte-identical step reports,
venue sends and ledgers on both trees.

## 6. What failed, and the next correction

* **Failed:** "a stranded leg can be closed at a small controlled loss". It cannot; the small loss
  is only on offer while the leg is still likely to pair, and taking it then costs more maker
  pairs than it saves.
* **Not shown:** "a deep stop beats holding". Consistent in sign, about +0.015 per 12 windows
  realized, statistically nothing, and a calibrated market says it costs about 0.007.
* **Where the money is.** A stranded leg costs about its full price whatever is done afterwards;
  recovery can at best halve it at the price of sometimes halving a pair. The stranded rate (14%
  and 21% against a break-even of 12 to 14%) is set at the opening. The next actionable step is on
  that side: measure the default-off opening guard of `c4565cbc` and the opening's price against
  the model, and keep logging so the one quantity that would justify a stop (stuck legs settling
  below their mid, 0.18 against 0.29 at 20 s on 24 windows) can be confirmed or dismissed on new
  windows before anything is enabled.
