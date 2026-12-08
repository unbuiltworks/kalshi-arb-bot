# BTC5m: why the controller stopped after the first pair (window 1410z, 2026-12-08)

**Status: offline analysis of ONE live window. Nothing here is a proven
accumulation rule.** Root `CLAUDE.md` says there is no proven accumulation
rule and that offline replay failed parity with live execution; this
document does not change that. No fill, P&L or profit figure below is
realized: counts of "opportunities" are inferences from best-bid/ask
snapshots with no trade prints.

**Follow-up (same day): `MARGINAL_ECONOMICS.md`** evaluates the flag on 421
actual lock-breaking fills in 154 live windows. Its verdict is that a live
comparison is not justified; it also found that the reach gate is only a
spread test and fixed a defect in section 5, point 5 (a lock larger than one
leg's cost allowed a second leg).

- Release analysed: `5f547e46792ec7dcd156fd565f95512301be954e` (line numbers
  below are at that commit).
- Window: `cpc-btc-updown-5m-2026-12-08-1410z`, live campaign, unchanged.
- Branch with the proposal: `dev/l5-btc5m-accumulate-pairs` (default OFF,
  not deployed, not armed, no owner approval sought or implied).
- Reproduce the counts: `python3 analysis/l5/btc5m/accumulation_20261208/count_pairs.py`
  (reads the two CSVs beside it: best UP bid/ask only, no order ids, no
  balances).

## 0. What happened in the window (verified from the lane's logs)

| t (s) | event |
|---|---|
| 8.8 | 2 maker orders placed: UP 0.09 @0.53, DOWN 0.09 @0.42 (book 0.54/0.56, model p_up 0.555) |
| 15.6 / 20.8 | UP filled, then DOWN filled: pair cost 0.95, both outcomes +$0.0045 |
| 20.8 - 202.5 | 35 consecutive `L5_BTC5M_STEP` = `HOLD_OR_SKIP / PAYOFF_NO_QUANTITY`, both sides `HOLD:negative_edge_not_a_hedge` + `TRAJECTORY_NO_ROOM_ABOVE_FLOOR` |
| 207 - 300 | **no decisions at all**: `L5_BTC5M_BLOCKED ACCOUNT_RISK:VENUE_AUTHORITATIVE:CASH_STALE` (the unrelated publisher gate) |

So the controller held for 3 m 02 s of decisions (35 steps), not 4 m 39 s:
the last 93 s were the publisher gate, which logs no book. The UP bid
ranged 0.25 - 0.65 while the lane was deciding (0.27 - 0.98 over the whole
window on the public recorder; the last quote, t = 288 s, was 0.98/0.99).

The 0.95 pair cost of the opening pair was produced by the Win-Win step,
not by the core: the core quotes each leg at its own best bid (0.54 + 0.44
= 0.98) and `l5_winwin_decide.decide` then lowered each leg until its
conservative EV against `p_up +/- 0.02` was positive (0.53 and 0.42).

## 1. Was it the payoff-floor rule? Yes. Exact code

For a new BUY the core sizes through `payoff_quantity`
(`src/l5_btc5m_controller.py:1821`), three tests in order:

1. **WIN_WIN** - `win_win_quantity` (`:1536`). A quantity is accepted only if
   the worst outcome after it is `> 0` **and not below the current locked
   floor** (`:1576`, `if w <= ZERO or w < floor: continue`, with
   `floor = w0 if w0 > 0`). From a balanced lock, buying `x` of either side
   at price `k` lowers the other outcome by `k*x`, so no quantity passes.
2. **TRAJECTORY** - `trajectory_quantity` (`:1754`), the bisect at `:1807`
   (`if worst(step * mid) >= floor`) returning
   `TRAJECTORY_NO_ROOM_ABOVE_FLOOR` at `:1812`. The floor comes from
   `trajectory_floor` (`:1728`): with lock preserve on and inventory held at
   worst >= 0 it is **the lock itself** (`:1750`, `return w`); otherwise
   `w - dip` (`:1751`).
3. **Mid-edge fallback** - `edge = mid - price - straddle_payoff_as` (`:1869`,
   `as` = 0.05) passed to `pmus_l5_payoff.buy_plan`; a negative-edge buy is
   only allowed on the SHORT side (`src/pmus_l5_payoff.py:205-211`), and a
   balanced lock has no short side -> `negative_edge_not_a_hedge` (`:210`).
   A bid is at most half a spread below mid, so this edge is always about
   -0.04 at the bid: this fallback can never admit a maker add.

The step's `PAYOFF_NO_QUANTITY` is the call site (`:3136`). The same floor
is enforced again on the orders themselves by `_lock_protect` (`:1586`,
called at `:3672`).

**Precise rule that was binding:** *while inventory is held with worst
settlement outcome >= 0, no order may be sized whose fill, at any fill
state, takes the worst outcome below that lock.* Since every single buy
from a balanced lock lowers one outcome, the first pair is the last.

Reproduced offline: feeding the 35 logged books and the lock inventory to
`decide()` on a production-shaped profile with lock preserve on gives 35/35
`PAYOFF_NO_QUANTITY` with exactly the logged per-side strings.

*Inferred, not read:* I did not read the service's variables. The logged
`trajectory_why` proves the trajectory dip is > 0; `NO_ROOM` at all 35
steps (including UP @0.25) is consistent only with lock preserve being on
for this window, or with a dip below about $0.002. Lock preserve = `YES`
is the likely setting.

### This has been here before (important context)

- 2026-12-03 (`tests/test_l5_btc5m_trajectory_accumulation.py`): the same
  "lock is terminal" defect was found and `straddle_trajectory_dip_usd` was
  built to allow a bounded dip below the lock - i.e. the owner's
  prospective-pair idea.
- 2026-12-05 (`tests/test_l5_btc5m_trajectory_lock_preserve.py`): an audit of
  93 live windows found that 74 reached a lock, in 65 a later fill took it
  below zero, and 204 of the 245 lock-reducing fills were `TRAJECTORY_ADD`.
  Dropping those fills cut losing windows 52 -> 15; the net P&L change was
  not distinguishable from zero. Lock preserve was added as the opt-in
  that makes the lock the floor again.

So "the floor rule blocks accumulation" is true, and it is the deliberate
result of the previous attempt at accumulation breaking locks. Any new
version has to differ from that attempt in a way that matters.

## 2. Prospective pairs or individual purchases?

Both exist, in different layers:

- `trajectory_quantity` **is** a prospective-pair evaluator: it prices the
  leg together with the partner's planned maker price
  (`min(0.96 - leg, partner bid)`), requires that pair <= the trajectory
  pair cap (0.96) and that the partner still has cap room, and reports
  `if_paired`. But it only sizes down to `trajectory_floor`, and that floor
  was the lock. It never assumes the partner fills.
- `win_win_quantity`, the mid-edge fallback and `_lock_protect` judge the
  **single purchase** against the current payoff vector.
- The Win-Win step (`winwin_apply`, `:2527`; `L5_BTC5M_WINWIN_DECIDE=ON`)
  also judges **single purchases**: from balanced inventory a new leg has
  role `extend` (`:2551`) and is kept only if its own conservative EV vs
  `p_up +/- 0.02` is positive (`src/l5_winwin_decide.py:154`), else lowered
  up to 2 ticks, else dropped. A completing leg passes through (`:120`).

## 3. Which limit would have bound first, had the floor allowed an add?

For one more clip (0.09 contracts at the bid; notional $0.02 - $0.07):

| bound | value | one extra leg | binds when |
|---|---|---|---|
| lock floor (above) | lock +$0.0045 | **binds immediately** | every step |
| Win-Win fair band | p_up +/- 0.02 | passes on UP in 13, DOWN in 19 of 35 steps (one side in 32, both in 3, modelled) | when the book is on the wrong side of the model for that leg |
| max unmatched | $0.10 | $0.02 - $0.07, passes | a **second** unmatched clip on the same side before completion (2 x 0.09 x p > 0.10 for p > 0.56) |
| window loss | $0.20 | worst case <= $0.062, passes | not before the unmatched cap |
| max side | $0.30 | $0.048 / $0.038 used, passes | after about 5 more pairs on a side |
| exposure room (`entry.room_usd`, from `binding_exposure_usd`) | $0.26 (later $0.31) | passes | after about 3 more complete pairs (each about $0.086) |
| pair ceiling 0.99 | both bids sum to 1 - spread = 0.98/0.99 | passes at 1-2 tick spreads | spread of 0 only |
| completed pair cost 0.96 | completion capped at 0.96 - heavy side avg | rests 2-3 ticks behind the partner bid | prices the completion, does not block the first leg |

So: **the floor rule was the only core bound stopping a first additional
clip.** None of the dollar limits was restricting replenishment. Had the
floor allowed it, the next to bind would have been the Win-Win fair band
(per leg), then - for cumulative accumulation - the exposure room at
about 3 more pairs, before the $0.30 side cap at about 5. The $0.10
unmatched cap allows exactly one unmatched clip at a time at these prices,
which is the intended shape. (Verified in the branch's end-to-end test: with
the flag on and every order filling, accumulation runs until the side cap
stops it.)

## 4. How many opportunities after the first pair?

Two series: the lane's own steps (about 5 s apart, 35 after the lock) and
the public recorder (`l5-btc5m-public-recorder`, about 2 s apart, 90
snapshots in the same span, 129 to the end of the window). Both carry best
UP bid/ask only. DOWN bid = 1 - UP ask and DOWN ask = 1 - UP bid: this is
how the code derives it (`_book_rung`, "UP's bid is the book's bid, DOWN's
is one minus the book's offer"), i.e. one book, two views.

**(a) Taker pairs below 1: zero, structurally.** UP ask + DOWN ask =
1 + spread >= 1.01 at every snapshot; with the taker fee as the code
computes it (0.095 x p x (1-p) per leg) the minimum was 1.046 while the
lane was deciding. There is no taker arbitrage in a single complementary
book.

**(b) Maker pairs.** Candidate = (snapshot, side): a first leg resting at
that side's best bid, never requoted; once it fills, the completing bid
rests at min(cap - first price, partner's bid). Fill assumption: a bid at
p is filled only if a LATER snapshot shows that side's ask <= p
("at or through"); strict variant: ask <= p - 0.01.

| series (lock -> t = 207 s) | fill rule | first legs | filled | completed <= 0.96 | completed <= 0.99 | stranded (0.96) |
|---|---|---|---|---|---|---|
| lane steps, 5 s | at or through | 70 | 55 | 30 | 34 | 25 |
| lane steps, 5 s | through 1 tick | 70 | 54 | 28 | 29 | 26 |
| recorder, 2 s | at or through | 180 | 161 | 104 | 126 | 57 |
| recorder, 2 s | through 1 tick | 180 | 158 | 97 | 110 | 61 |

These candidates overlap heavily, so they are not independent trades.
Counting pairs that could have been done **one at a time**:

| series | cap | with hindsight (best non-overlapping set) | causal (requote both bids each snapshot, never abandon a leg) |
|---|---|---|---|
| lane steps | 0.96 | 5 pairs, lock +$0.018 | **1 pair (+$0.0036), then a stranded UP leg @0.65 at t = 46 s, floor -$0.050** |
| lane steps | 0.99 | 7 pairs, +$0.0063 | 1 pair, then the same stranded leg |
| recorder | 0.96 | 12 pairs, +$0.044 (9 strict) | 4 pairs, +$0.0144, none stranded by t = 207 |
| recorder | 0.99 | 19 pairs, +$0.017 (12 strict) | 6 pairs then a stranded leg (5, none stranded, strict) |

The same policy on the same 3 minutes gives "1 pair then stranded" on one
sampling and "4 pairs, clean" on the other. That is the honest size of the
uncertainty.

**(c) Interim floor after only the first leg, at 0.09 contracts.**
Floor = +0.0045 - 0.09 x first price: between -$0.018 and -$0.062 while the
lane was deciding (to -$0.084 late in the window when one side traded at
0.98). Every candidate stays inside the $0.10 unmatched limit (unmatched
notional <= $0.068, <= $0.088 late) and the $0.20 window loss. No limit
would have needed to be raised.

**Economics, stated plainly.** A completed pair at 0.96 adds $0.0036 to
both outcomes at this clip; a stranded first leg leaves a worst case of
about -$0.02 to -$0.06. Between a third and a half of filled first legs
did not complete at <= 0.96 before the lane was blocked (25/55, 57/161).
A stranded leg is not a sure loss - it is a directional position bought at
the bid - but on a worst-case basis one stranded leg outweighs roughly 5
to 17 completed pairs. This is the same asymmetry the 2026-12-05 audit
measured.

**Why fill inference is weak.** 5-second (and 2-second) top-of-book
snapshots: no trade prints, no queue position, no size at our price, and
the path between snapshots is unobserved (the lane series has a 13 s gap
at t = 169 - 182). "Ask at or through our bid at a later snapshot" can both
miss fills and invent them. The two series disagree on the bid at the same
second in 29 of 38 lane steps (mean 1.3 ticks, max 5).

**What the recorder has.** `l5-btc5m-public-recorder` logs `BTC5M_QUOTE`
(slug, t, bid, ask, to_beat, closed) about every 2 s for the whole window,
139 lines, including the 93 s the lane was blocked. No trades, no depth.
The `l5-recorder` service's logs in this window were unrelated (sports
slices). The lane's own steps carry depth at the touch but no trades.
Nothing with trade prints for this window was accessible from here.

## 5. Smallest change: `L5_BTC5M_ACCUMULATE_PAIRS` (default OFF)

Implemented on `dev/l5-btc5m-accumulate-pairs`, in the existing
prospective-pair evaluator rather than as a new path.

`Params.straddle_accumulate_pairs_dip_usd` (0 = off) and
`straddle_accumulate_pairs_reach_ticks` (default 3). Env:
`L5_BTC5M_ACCUMULATE_PAIRS=ON` (exact) + `L5_BTC5M_ACCUMULATE_PAIRS_DIP_USD`
in (0, 0.10] + optional `L5_BTC5M_ACCUMULATE_PAIRS_REACH_TICKS` (0..5);
requires unified sizing, like the trajectory dip.

When on, and only while inventory is held with worst outcome >= 0:

1. `trajectory_floor` returns `lock - allowance` even under lock preserve,
   so ONE maker leg of a prospective pair can be sized.
2. The allowance is clamped to `min(allowance, max unmatched, max window
   loss)` and is off unless both caps are set. No limit is raised.
3. The leg is never larger than the base clip (`clip_usd` on the dearer
   leg). The old trajectory dip sized by the allowance alone.
4. The completing leg at <= the trajectory pair cap (0.96) must be within
   `reach_ticks` of the partner's live bid, else
   `ACCUMULATE_COMPLETION_NOT_REACHABLE`; an unpriced partner is refused.
5. One dip per cycle: once the leg fills, worst < 0 and the floor is the
   current worst, so only completion is sized. By this path the worst
   outcome is never below -allowance.
6. Everything downstream is untouched: side cap, unmatched cap, window
   loss, exposure room, pair ceiling, completion cap, `_lock_protect`
   (which reads the same floor), no-averaging-down, and the Win-Win step,
   which still requires the first leg to have positive conservative EV on
   its own. Taker sizing never uses the allowance.

Modelled on the 35 logged books with the inventory frozen at the first
lock (production-shaped profile, allowance $0.06): flag off -> 35/35 hold;
flag on, Win-Win on -> a proposal at 35/35 steps: one leg (the side the
model favours) in 32, both legs at pair cost 0.95 in 3; quantities
0.07 - 0.09. Proposals, not fills.

### What this does NOT do / known limits

- It does not make the completion happen. The owner's own example says the
  third fill is not guaranteed; the unit test pins exactly that state
  (12/10 at -0.004 scaled) and that nothing further is sized there.
- With Win-Win ON the usual first leg is a single side chosen by the model
  against the book, i.e. a fade. In this window the model sat near 0.55
  while the book went to 0.25 and later 0.98.
- With Win-Win OFF both legs are quoted at their own bids and a pair costs
  1 - spread (0.98/0.99), not 0.96: about +$0.0009 a pair at this clip.
- The existing completion cap is on the heavy side's AVERAGE cost, so a
  marginal pair can cost more than 0.96 when earlier inventory was cheap.
- `reach_ticks = 3` admits every 1-tick-spread book (the capped completion
  is then exactly 3 ticks behind the partner bid). At 2 it would have
  refused most of this window. Whether 3 ticks is "reachable" is exactly
  what section 4 could not establish.
- It is close to the trajectory dip that lock preserve was introduced to
  stop. What is new: the clip bound, the reach test, the clamp to existing
  caps and an explicit separate switch. Whether those differences change
  the outcome the 93-window audit measured is unknown. Under the handoff
  rule "do not repeat an experiment without materially new evidence or a
  new hypothesis", the owner should decide whether they do.

### What would count as evidence

Not this window and not replay. A disarmed/shadow run of the flag that
logs each proposed first leg and whether the lane's own later fills or
trade prints would have completed it, then - only with the owner's
explicit approval for an exact SHA - a bounded live A/B by window parity
(as the lock-and-grow experiment did), scored on settled matched and
residual P&L per window.

## Verified / inferred / not established

- **Verified (logs + code):** the order of events; 35 holds with the stated
  reasons; the lane was blocked from t = 207 s; the code path and lines;
  no taker pair < 1; no dollar limit was binding; the flag-off digests.
- **Inferred:** lock preserve on (or dip < $0.002) in the live config; the
  production-shaped profile used for modelling; every fill in section 4;
  the window's settlement side (last public quote 0.98/0.99 for UP - not a
  settlement record).
- **Not established:** whether any additional pair would actually have
  filled; the settled result of any of it; whether the reach / clip bounds
  fix what the earlier trajectory dip got wrong; the live values of the
  trajectory variables (not read, by instruction).
