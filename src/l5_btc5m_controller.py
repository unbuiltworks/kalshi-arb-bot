"""Inventory-aware decision controller for PMUS BTC 5-minute up/down. PURE.

One function, `decide`, maps (YES book, time in window, inventory, resting
orders, optional probability) to ONE action plus the orders that implement
it. It does no I/O, reads no clock, holds no state and never mutates its
inputs; the only environment it reads is the on/off switch in `enabled()`.
It places nothing itself: a caller must act on the returned orders.

MARKET. Binary; UP (YES) wins when the BTC index at window end is at or
above the index at window start. 300 s window, tick 0.01, minimum quantity
0.01. Taker fee 0.095 * p * (1-p) per share, maker fee 0, NO rebate assumed.

OWN-PRICE CONVENTION. Every price here is the price of the side being
bought: UP price = YES price, DOWN price = 1 - YES price. So a DOWN bid is
1 - YES ask and a DOWN ask is 1 - YES bid.

WHY IT MOSTLY HOLDS. A passive buy below the bid has measured as adversely
selected (about 6 cents a share on a proxy). The value of a maker buy at x
on side s is therefore p_s - x - adverse_selection_per_share, and an entry
needs that to clear min_edge_per_share. With the book mid as the only
probability, the estimate is not independent of the price being paid
(`independent_estimate: False`) and a normal tight book fails the test.

FAIL CLOSED. Any unreadable input returns HOLD_OR_SKIP with a named reason
and cancels every resting order, as does an unusable or stale book: nothing
is left working that this decision could not re-justify.

Every PLACE is a post-only maker BUY unless `Params.taker_allowed` is True
(default False), which is the only way EXIT_OR_FLIP can be emitted.

TWO ENTRY RULES, selected by `Params.entry_mode` and described there.
"EDGE_GATED" is the original and the default. "ACCUMULATE" is favorite
accumulation: repeated small maker buys of the current favorite at an
eligible paid price, for the whole window, while the cap has room, with no
edge gate and no pair formation. Nothing about the caps, the halts, the
post-only rule or the authorization path differs between them.
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, replace as _dc_replace
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from typing import Any, Dict, List, Optional

D = Decimal

CONTROLLER_ENV = "L5_BTC5M_CONTROLLER"

DISABLED = "DISABLED"
OPEN_FAVORITE = "OPEN_FAVORITE"
ADD_FAVORITE = "ADD_FAVORITE"
HEDGE_UNDERDOG = "HEDGE_UNDERDOG"
REPRICE = "REPRICE"
EXIT_OR_FLIP = "EXIT_OR_FLIP"
HOLD_OR_SKIP = "HOLD_OR_SKIP"

UP = "UP"
DOWN = "DOWN"
SIDES = (UP, DOWN)

#: the two entry rules. See `Params.entry_mode`.
EDGE_GATED = "EDGE_GATED"
ACCUMULATE = "ACCUMULATE"
#: "STRADDLE" rests a FIXED limit on BOTH sides for the whole window and
#: never requotes. It has no favorite, no band and no edge gate, because it
#: is not a view on which side wins -- it is a bet that the window reverses
#: hard enough to fill both legs cheaply. See `Params.straddle_price`.
STRADDLE = "STRADDLE"
ENTRY_MODES = (EDGE_GATED, ACCUMULATE, STRADDLE)

from src import l5_late_favorite as LF          # noqa: E402  (pure, stdlib)
from src import l5_strategy_arbiter as AR       # noqa: E402  (pure, stdlib)
from src import l5_straddle_ev as SEV
from src import pmus_l5_payoff as PO             # noqa: E402  (pure, stdlib)
from src import l5_action_value as AV           # noqa: E402  (pure, stdlib)
from src import l5_venue_constraints as VC     # noqa: E402  (pure, stdlib)

ZERO = D("0")
ONE = D("1")
HALF = D("0.5")
CENT = D("0.01")
PRICE_MIN = D("0.01")
PRICE_MAX = D("0.99")


def enabled() -> bool:
    """True only when the switch is exactly "ON". Anything else is off."""
    return os.environ.get(CONTROLLER_ENV) == "ON"


@dataclass(frozen=True)
class Params:
    band_lo: Decimal = D("0.51")              # favorite bid band, inclusive
    band_hi: Decimal = D("0.90")
    depth_ticks: int = 2                      # entry rests this far below the bid
    tick: Decimal = D("0.01")
    min_qty: Decimal = D("0.01")
    clip_usd: Decimal = D("0.10")             # dollars per entry
    #: SHARES per entry, when the owner means a share count rather than a
    #: dollar amount. None (the default) sizes by `clip_usd`. The owner's
    #: manual orders were 0.10 SHARES (about $0.06-$0.09 each); the pilot
    #: brief says about $0.10 per order. They are different sizes and the
    #: choice has to be stated, so both exist and neither is inferred.
    clip_shares: Optional[Decimal] = None
    max_exposure_usd: Decimal = D("5.00")     # filled cost + resting notional
    hedge_reserve_usd: Decimal = D("1.50")    # part of the cap entries may not use
    min_edge_per_share: Decimal = D("0.01")
    adverse_selection_per_share: Decimal = D("0.06")
    hedge_target_pair: Decimal = D("0.98")
    hard_pair_ceiling: Decimal = D("1.00")
    quote_ttl_s: float = 20.0
    stale_book_s: float = 3.0
    no_new_entry_after_s: float = 270.0
    #: MINIMUM EXECUTABLE DEPTH ON THE COMPLEMENT SIDE BEFORE A FIRST LEG.
    #: Zero is OFF and is the shipped default.
    #:
    #: THE EVIDENCE, from the 290 recorded ladders of 2026-10-25 bucketed
    #: by seconds remaining (analysis/l5/btc5m/):
    #:
    #:   tau 600-900  100% two-sided   bid 1133 / ask  972   50 ask levels
    #:   tau 420-600  100% two-sided   bid  675 / ask  401   48
    #:   tau 300-420  100% two-sided   bid  533 / ask  308   32
    #:   tau 180-300  100% two-sided   bid  619 / ask  834   12
    #:   tau 120-180  100% two-sided   bid  801 / ask  771    8
    #:   tau  60-120   56% two-sided   bid 2102 / ask  768    1
    #:   tau   0- 60    0% two-sided   NO ASK AT ALL          0
    #:
    #: The spread is 1.00c throughout and depth at the touch is 300-1100
    #: contracts against clips of 0.17-2, so depth never binds EARLY. What
    #: happens late is that one side disappears: ask levels fall 50 -> 0
    #: while bid levels climb 40 -> 92. A pair cannot be completed against
    #: a side that has no orders.
    #:
    #: AND THE ENGINE OPENS INTO EXACTLY THAT. `no_new_entry_after_s` is
    #: 270 of a 300-second window, i.e. first legs are admitted down to
    #: tau=30, where two-sided liquidity was observed 0% of the time. The
    #: 0130z window is the recorded case: the first leg filled, the
    #: complement had NO ASK in all eight late frames, the pair never
    #: completed and it settled -$1.1594.
    #:
    #: WHAT THIS IS NOT. It is NOT the price test I proposed and then
    #: withdrew -- requiring the complement to be CHEAP at entry would
    #: have refused 7 of 7 recorded episodes, 6 of which completed below
    #: par at 0.72-0.96, because the complement gets cheaper later. This
    #: requires only that the complement EXISTS with depth. Those are
    #: different claims and the evidence separates them.
    #:
    #: It can only ever REFUSE an opening, never admit one.
    min_complement_shares: Decimal = D("0")
    #: LATE-FAVOURITE KNOBS. Every default is the value that REFUSES, so
    #: the second strategy cannot act until each is set deliberately:
    #: a zero clip buys nothing, a zero edge margin returns
    #: NO_EDGE_MARGIN_SET, and an unset continuation estimate returns
    #: NO_CONTINUATION_ESTIMATE rather than making a handoff look free.
    #: STRADDLE ENTRY-EV GATE. Every rate defaults to None, which
    #: REFUSES: the gate exists so a rung is bought because it is worth
    #: buying, and a guessed rate would manufacture the edge it tests
    #: for. Measured over 503 shadow windows, for the owner to set
    #: deliberately: p_pair_natural 0.070, p_complete 0.131,
    #: p_lone_win 0.0981 -- which price a 0.08/0.08 rung at +9.55c a
    #: share against a 0.83 completion target.
    straddle_p_pair_natural: Optional[Decimal] = None
    straddle_p_complete: Optional[Decimal] = None
    straddle_p_lone_win: Optional[Decimal] = None
    straddle_fee_per_share: Decimal = D("0")
    straddle_min_ev_per_share: Decimal = D("0")
    #: HOW LATE the favourite may be bought, in seconds before close.
    #: 0 -- the default -- cannot fire and refuses, deliberately. The
    #: module's own default of 30 is WORSE than refusing: the session
    #: steps only while `t < window_s - CANCEL_LEAD_S` (270 of 300), and
    #: a 30-second window fires from t=270, so the two never overlap. It
    #: refused TOO_EARLY on every step of every window and looked like a
    #: quiet market. Measured: zero steps at t>=270 across 20 windows.
    late_favorite_window_s: Decimal = D("0")
    late_favorite_clip_usd: Decimal = D("0")
    late_favorite_fee_per_share: Decimal = D("0")
    late_favorite_min_edge_per_share: Decimal = D("0")
    late_favorite_continuation_usd: Optional[Decimal] = None
    late_favorite_handoff_margin_usd: Optional[Decimal] = None
    window_s: float = 300.0
    taker_allowed: bool = False
    #: COMPLETION-ONLY CROSSING GRANT. Never set by an env reader: the
    #: executor attaches it for one step only when the behaviour-probe
    #: verdict is ok with completion PAYOFF_AWARE_BOUNDED, the standing
    #: envelope grants taker_allowed, and L5_BTC5M_TAKER_COMPLETION=YES.
    #: It admits a non-post-only order ONLY when it is a STRADDLE_COMPLETION
    #: BUY; every other crossing order (entry, extend, exit, late
    #: favourite) stays refused. `taker_allowed` itself stays False.
    taker_completion_only: bool = False
    taker_fee_coef: Decimal = D("0.095")
    flip_margin: Decimal = D("0.05")
    #: How entries keep room for the completing (opposite-side) order.
    #: "FIXED": entries may not use the last `hedge_reserve_usd` of the cap
    #: (the original rule; meaningless when the cap is below the reserve).
    #: "COMPLETION": an entry is placed only if, after it, the cap still
    #: holds the cost of completing EVERY unmatched share -- held, resting
    #: on the favorite side, and the new entry -- at the target pair price,
    #: plus `completion_fee_per_share`. Shares already resting on the
    #: completing side are counted once, as resting notional, not reserved
    #: again. The executor runs in this mode with its effective ceiling.
    #: "NONE": entries may use the whole cap. Only coherent with
    #: `hedge_enabled` False -- there is no completing order to reserve for.
    reserve_mode: str = "FIXED"
    completion_fee_per_share: Decimal = D("0")

    # ------------------------------------------------- entry mode
    #: WHICH ENTRY RULE APPLIES. Two, and they are different strategies.
    #:
    #: "EDGE_GATED" (the default, unchanged): one entry at a time, resting
    #: `depth_ticks` below the favorite's bid, admitted only when
    #:     p_side - price - adverse_selection_per_share >= min_edge_per_share
    #: On a one-cent book that asks the entry to sit about SEVEN cents under
    #: the bid (0.06 + 0.01), which a 5-minute book does not offer: every
    #: step of the 2026-11-12 06:30z and 08:00z windows refused with
    #: EV_BELOW_MIN while $0.41 of the $0.45 cap sat unused.
    #:
    #: "ACCUMULATE" (favorite accumulation, owner's contract 2026-11-12):
    #: repeated small post-only maker buys of the CURRENT FAVORITE at an
    #: eligible price, throughout the window, while capacity remains. The
    #: edge gate is NOT an entry condition: the eligible price band is. The
    #: band is judged ON THE PRICE THIS ORDER WOULD PAY -- `band_lo` through
    #: `band_hi` inclusive -- not on the touch it is derived from, because
    #: the band is a statement about the price paid. `ev_per_share` is still
    #: computed and reported on every decision, as evidence; it blocks
    #: nothing. Adding to a side STOPS the moment that side is no longer the
    #: favorite, and anything resting on the other side is cancelled.
    entry_mode: str = "EDGE_GATED"
    #: STRADDLE only: the fixed own-price each side rests at, all window.
    #: A matched pair costs exactly 2 x this and pays 1.00, so anything at
    #: or above 0.50 locks a LOSS by construction and is refused as
    #: unreadable rather than treated as a configuration choice. Measured
    #: best on the 189-window tape around 0.05-0.10 (analysis/l5/
    #: btc5m_accumulation/straddle.py); the default is deliberately the
    #: do-nothing value so the mode cannot trade until it is set.
    straddle_price: Decimal = D("0")
    #: STRADDLE only: extra rungs. Empty means the single `straddle_price`.
    #: A LADDER IS LEVERAGE, NOT DIVERSIFICATION -- every rung fills on the
    #: same loser collapse and pays on the same reversal, so they are
    #: perfectly correlated and widening the ladder does NOT improve the
    #: risk-adjusted result. Measured on the 189-window tape: 0.05-0.20
    #: returns 10x the absolute profit of a single rung for 27x the
    #: capital, with t falling 1.67 -> 1.17; 0.05-0.25 and 0.10-0.25 go
    #: NEGATIVE out of sample. Only the narrow cheap end (0.05-0.10) holds
    #: its return on capital. Rungs at or above 0.50 are refused with the
    #: single price, for the same reason.
    straddle_rungs: tuple = ()
    #: =====================================================================
    #: BOUNDED REPEATED ENTRIES, replacing the one-fill-per-side lockout.
    #:
    #: The lockout was `if inv[side][0] > 0: continue` -- "this side is
    #: done". It capped the strategy at two fills a window against the
    #: 106-207 per window measured on the behaviour being replicated, and
    #: it was ALSO the de-facto unmatched-inventory bound: one clip a side
    #: means imbalance can never exceed one clip. So it cannot be removed
    #: on its own, and these three parameters replace both of its jobs.
    #:
    #: DEFAULT IS THE OLD BEHAVIOUR, BYTE FOR BYTE. `False` keeps the
    #: lockout exactly, so no configuration that exists today changes. The
    #: two dollar bounds are REQUIRED when it is enabled and refuse the
    #: whole mode when absent: repeated entry without an unmatched ceiling
    #: is a directional bet wearing a straddle's clothes, which is the one
    #: shape this strategy must never hold.
    straddle_repeat_enabled: bool = False
    #: per SIDE: filled cost + resting notional that side may reach.
    straddle_max_side_usd: Decimal = D("0")
    #: the cost of the UNMATCHED portion of inventory, whichever side is
    #: heavy. This is the real directional exposure and it is bounded in
    #: dollars rather than clips so a repriced rung cannot widen it.
    straddle_max_unmatched_usd: Decimal = D("0")
    #: =====================================================================
    #: ONE-SIDED ACCUMULATION NEEDS ITS OWN REASON.
    #:
    #: OBSERVED LIVE, window 2026-11-20 17:05Z. UP reached its side cap at
    #: t=119 s. From then on only DOWN could be quoted, and it was: eight
    #: more DOWN fills at 0.20 falling to 0.01 while UP ran from 0.84 to
    #: 0.99. Each was a leg whose partner could no longer be bought, so it
    #: was not half of a pair -- it was a directional position on the side
    #: the market was leaving, opened under a pair strategy's permission.
    #: The dollar unmatched ceiling did not see it: cheap contracts are
    #: cheap, so 0.44 unmatched shares cost four cents.
    #:
    #: WHAT IS ASKED OF A LEG. Shares that only bring this side up to what
    #: the other side already HOLDS complete pairs and are not judged here.
    #: Shares beyond that EXTEND the imbalance, and those need one of:
    #:
    #:   - the partner side is still quotable, so this is ordinary
    #:     two-sided quoting and the imbalance is temporary; or
    #:   - the leg stands on its own: an INDEPENDENT, fresh probability
    #:     says  p_side - price - adverse_selection_per_share  clears
    #:     min_edge_per_share, the same test the single-sided path uses.
    #:
    #: Otherwise the leg is refused. It is NOT a ban on imbalance and not a
    #: ban on one-sided buying: it asks that buying alone be justified
    #: alone. It can only add a refusal, and False -- the default -- leaves
    #: every decision byte for byte as it was.
    straddle_one_sided_control: bool = False
    #: =====================================================================
    #: A COMPLETING LEG IS PRICED AGAINST WHAT IS ALREADY HELD.
    #:
    #: The pair ceiling bounds the two prices quoted TOGETHER in one round.
    #: It says nothing about a leg bought now against a leg bought earlier:
    #: UP filled at 0.60 as it fell, then DOWN quoted at its bid of 0.49
    #: after UP reached 0.50, is a matched pair costing 1.09. Replayed over
    #: 187 recorded windows the live configuration's matched pairs averaged
    #: 1.017-1.023, and the matched line LOST money: every such pair was a
    #: completion bought after the market had moved against the first leg.
    #:
    #: With this set, the side that would COMPLETE held inventory is never
    #: quoted above  (this figure - the held side's average cost). Where
    #: the book's bid is higher the quote rests lower instead, at the price
    #: that completes the pair within the figure; where no legal price
    #: does, that side is not quoted (PAIR_COST_ABOVE_CAP) and the held leg
    #: stays unmatched, which the one-sided rule and the unmatched ceiling
    #: then govern. It prices; it adds no order and widens no limit. Zero
    #: -- the default -- changes nothing.
    straddle_max_completed_pair_cost: Decimal = D("0")
    #: PAYOFF ADMISSION (execution-validation candidate, 2026-12-03). When
    #: on, a straddle leg the rest of this block would place is ALSO
    #: required to improve the whole position under
    #: `pmus_l5_payoff.buy_plan` at the full clip, with the conservative
    #: per-share edge  side mid - price - straddle_payoff_as.  It can only
    #: REFUSE a leg (PAYOFF_NO_VALUE); it never prices, sizes or adds one,
    #: and every cap, band and gate above it still applies. Off -- the
    #: default -- changes nothing.
    straddle_payoff_gate: bool = False
    #: BOOK-RELATIVE ONLY: rest this many ticks BELOW our own side's best
    #: bid (0 = join it, the default and unchanged behaviour). Cannot be
    #: combined with `straddle_join_ticks` > 0.
    straddle_below_ticks: int = 0
    straddle_payoff_as: Decimal = D("0.05")
    straddle_payoff_risk: Decimal = D("0.02")
    #: =====================================================================
    #: WHICH SIDE MAY BE BID, BY ITS PRICE. A MECHANISM, NOT A FINDING.
    #:
    #: Portfolio settled net is the sum over fills of
    #: shares x (1 if that side won else 0 - price), so the return of a
    #: fill by the price paid IS the economics; pairs do not enter it.
    #:
    #: WHAT THE EVIDENCE SUPPORTS (analysis/l5/btc5m/ENTRY_RESEARCH_RESULT
    #: .txt, ENTRY_BAND_EVIDENCE_RESULT.txt). ROBUST: a bid on a side
    #: priced 0.15-0.45 loses -- in Bonereaper's real fills on both dates
    #: and under every weighting, and on our venue's quotes. NOT
    #: ESTABLISHED: that any band is positive. The favourite band
    #: 0.55-0.85 is positive in Bonereaper's fills only when windows are
    #: weighted equally; per fill and per dollar it is negative on the
    #: larger date. Replayed through this controller on 187 windows, a
    #: 0.55-0.85 band loses MORE per fill than quoting both sides, because
    #: a favourite that changes sides is bought on both at above 0.55.
    #:
    #: SO THIS STAYS OFF. It exists so a band can be tested without a code
    #: change, not because one has been found.
    #:
    #: With both set, a side is quoted only while its own quote price lies
    #: inside [min, max]. It applies to every two-sided leg, completing or
    #: not: it can only add a refusal (ENTRY_BAND). Both zero -- the
    #: default -- changes nothing. An inverted or out-of-range band refuses
    #: every leg rather than being read as no band.
    straddle_entry_bid_min: Decimal = D("0")
    straddle_entry_bid_max: Decimal = D("0")
    #: =====================================================================
    #: DO NOT REPLENISH THE SIDE THAT IS BOTH HEAVIER AND LOSING.
    #:
    #: Two-sided bidding is filled on whichever side is falling, so the
    #: book ends up long the side the market has turned against, and the
    #: next round bids for more of it. In 1,101 recorded windows of the
    #: trader this strategy is modelled on, 63-91% of new spending went to
    #: his heavier side while it was still the favourite and 25-42% once it
    #: had become the underdog (analysis/l5/bonereaper_recent/
    #: INVENTORY_TRAJECTORY_RESULT.txt). That is behaviour, not a proven
    #: edge; this switch lets the existing controller be replayed with it.
    #:
    #: With this set, in book-relative mode, a side is NOT quoted, and its
    #: resting two-sided legs are cancelled by id, while BOTH hold:
    #:   it holds more shares than the other side, and
    #:   its bid is below the other side's bid by more than the margin.
    #: The other side is untouched, so the pair can still be completed and
    #: simultaneous quoting resumes the moment either condition ends. It
    #: only removes orders (HEAVY_SIDE_IS_UNDERDOG): it places nothing,
    #: widens no limit and sells nothing. False -- the default -- leaves
    #: every decision byte for byte as it was.
    #: =====================================================================
    #: JUDGE EVERY ORDER ON THE WHOLE POSITION, NOT ON THE PAIR.
    #:
    #: The entry gate below prices a leg by the chance it becomes half of a
    #: pair, and charges adverse selection "on the lone branch only: a
    #: filled pair is locked and cannot be adversely selected". The replays
    #: contradict that: with every completing leg quoted inside a 0.99 pair
    #: ceiling, the pairs actually built cost 1.04 on average and are 58%
    #: of the loss (analysis/l5/btc5m/REMAINING_FILLS_ANATOMY_RESULT.txt).
    #: A completing bid is filled when ITS side is falling, exactly like any
    #: other bid.
    #:
    #: Settled P&L is linear in shares: a position holding U and D pays
    #: U - cost if UP wins and D - cost if DOWN wins, so one more share of a
    #: side bought at x adds (value of that share when the bid is filled)
    #: - x, whatever else is held. Pairing changes the SPREAD between the
    #: two outcomes, never the expectation. So with basis "POSITION":
    #:   * a leg's expected worth is `straddle_fill_edge_per_share` (the
    #:     MEASURED value of a filled share minus its price) minus the fee,
    #:     times its quantity -- the same for an opening, extending or
    #:     completing leg; no pair probability enters;
    #:   * that figure must be explicitly set from measurement. Unset, the
    #:     leg is refused (FILL_EDGE_NOT_SET): nothing is assumed;
    #:   * the step report carries, per proposed order, the position's
    #:     settled P&L if UP wins and if DOWN wins, before and after, and
    #:     the worst of the two. Risk stays with the existing side,
    #:     unmatched and window-loss ceilings, which are untouched.
    #: "" -- the default -- leaves the pair-based gate exactly as it was.
    straddle_ev_basis: str = ""
    straddle_fill_edge_per_share: Optional[Decimal] = None
    straddle_stop_adding_heavy_underdog: bool = False
    #: STOP ADDING DETERIORATING INVENTORY (owner's inventory comparison,
    #: 2026-12-03, variant B). Never ADD to the heavier side while its own
    #: bid is below that side's average cost; its resting legs are
    #: cancelled like the heavy-underdog rule's. It never sells, never
    #: forces completion and leaves the lighter (completing) side alone.
    #: Replay, 1,092 unseen windows: +0.12 c/window paired vs hold/add/
    #: complete, 95% CI [+0.005, +0.231] -- fewer adversely selected
    #: contracts, NOT better acquisition. Off -- the default -- changes
    #: nothing.
    straddle_stop_adding_below_cost: bool = False
    #: DYNAMIC WIN-WIN SIZING (owner, 2026-12-03). The opening straddle
    #: keeps its fixed clip; once anything is held, every later leg's
    #: QUANTITY comes from `payoff_quantity`: the win-win range at this
    #: leg's executable price (both settlement outcomes > 0 after cost and
    #: fee) and its max-min point, else payoff-module accumulation that
    #: keeps 100% of any locked profit, else nothing (hold / wait). Every
    #: cap below still applies; the quantity is shrunk to the room left,
    #: never the cap raised. Off -- the default -- changes nothing.
    straddle_payoff_sizing: bool = False
    #: =====================================================================
    #: SPEND THE SIDE CAP ACROSS THE WINDOW, NOT IN ITS FIRST MINUTE.
    #:
    #: At a $0.60 window the caps are a dozen clips. Replayed on 1,091
    #: recorded windows the side cap first refused a quote 55 seconds in
    #: (median) and no order was working for 68% of the window
    #: (analysis/l5/btc5m/SMALL_CAPITAL_CONSTRAINTS_RESULT.txt), so the
    #: controller cannot respond to anything that happens after the first
    #: minute -- which is where the trader it is modelled on does most of
    #: his buying. With this set, the side cap in force at time t is
    #:     max(one clip, side cap x t / no_new_entry_after_s)
    #: reaching the full cap only at the entry cutoff. It can only LOWER
    #: the cap in force (SIDE_CAP_PACED); the configured cap, the unmatched
    #: ceiling and the window-loss ceiling are untouched. False -- the
    #: default -- leaves every decision as it was.
    straddle_pace_side_cap: bool = False
    #: how far below the other side's bid counts as the underdog
    straddle_heavy_underdog_margin: Decimal = D("0")
    #: how old the probability may be and still justify a lone leg
    straddle_one_sided_max_p_age_s: float = 5.0
    #: INVENTORY-AWARE REPRICING. Per clip of net imbalance, the HEAVY
    #: side's rung moves this many ticks DOWN (bidding less aggressively
    #: for more of what we already hold) and the light side's moves UP.
    #: Zero disables it and is the default, so a fixed limit still cannot
    #: drift unless an owner asks for it. Prices stay inside the mode's
    #: existing (0, 0.50) bound and on the tick grid; a shift that would
    #: leave either is clamped, never wrapped.
    straddle_reprice_ticks_per_clip: int = 0
    #: ==================================================================
    #: BOOK-RELATIVE TWO-SIDED QUOTING (k9Q2 / early-0x8dxd placement).
    #:
    #: WHY IT HAD TO BE ADDED RATHER THAN CONFIGURED. Two-sided quoting
    #: lived ONLY in this mode, and this mode priced from a constant by
    #: design. Worse, every rung was bounded to (0, 0.50) EXCLUSIVE --
    #: and since UP + DOWN is about 1.00, one side is ALWAYS at or above
    #: 0.50. So quoting both sides near the market was not merely
    #: unconfigured, it was arithmetically impossible.
    #:
    #: THAT BOUND WAS A GENERALISATION ERROR. Its reasoning -- "a pair
    #: costs twice this and pays 1.00, so 0.50 is a locked loss" -- is
    #: true only for a SYMMETRIC pair. UP 0.30 + DOWN 0.69 = 0.99 is a
    #: perfectly good pair that the per-rung bound forbids. The correct
    #: invariant is on the COMBINED cost, not on each leg, and that is
    #: what `straddle_pair_ceiling` enforces below.
    #:
    #: NECESSARY, NOT SUFFICIENT. A combined quote cost under 1.00 is
    #: required for matched-pair economics before costs. It guarantees
    #: NOTHING about fills or realized P&L. The entry-EV gate still
    #: decides whether a rung is worth buying, and
    #: `straddle_fill_model_measured` below refuses outright while the
    #: fill model for these prices is unmeasured.
    straddle_book_relative: bool = False
    #: Where the quote sits relative to OUR OWN side's bid, in ticks.
    #: 0 joins the bid (queue behind it); 1 improves it by a tick, taking
    #: queue priority at a worse price. Never crosses: the price is built
    #: from the bid, and a value that would reach the offer is refused.
    straddle_join_ticks: int = 0
    #: ==================================================================
    #: REQUOTE: FOLLOW THE BOOK INSTEAD OF STACKING BEHIND IT (issue #247).
    #:
    #: WHAT WAS MISSING. Book-relative mode priced a fresh quote from the
    #: live book every step and NEVER withdrew the previous one. Measured
    #: through the real executor on a book walking 0.50 -> 0.60 -> 0.45:
    #: six orders resting at six stale prices after four moves, every
    #: later quote refused MAX_LIVE_ORDERS, and UP 0.60 resting beside
    #: DOWN 0.53 -- a 1.13 pair under a 0.99 ceiling, because the ceiling
    #: was checked on each step's two quotes and never on what was
    #: actually left working. The trader being replicated holds ONE live
    #: opinion a side and moves it; this is that.
    #:
    #: THE RULE, per side, on STRADDLE_LEG orders only (a completion is
    #: managed by the completion block and is never touched here):
    #:   * resting ABOVE this step's quote  -> cancel. It is bidding more
    #:     than we now would, which is the adversely-selected direction,
    #:     and it is what let a resting pair exceed the ceiling. No
    #:     tolerance: with this, resting <= quote on both sides, so the
    #:     resting pair can never cost more than the quoted pair.
    #:   * resting BELOW it by at least this many ticks -> cancel. It has
    #:     been left behind.
    #:   * resting below it by LESS -> keep. QUEUE-AWARE: a one-tick drift
    #:     is not worth surrendering queue position for.
    #:   * no quote can be made this step (pair above ceiling, not
    #:     makeable) -> cancel: nothing justifies the order any more.
    #:
    #: NEVER CANCEL AND REPLACE IN ONE STEP. A side with a cancel issued
    #: gets no new order until a later step has seen the cancel land, so
    #: the old and the new quote are never both live and a fill that beats
    #: the cancel is booked before anything is re-bought. One order a side
    #: at most: a side that already has a kept quote is not quoted again.
    #:
    #: Zero -- the default -- disables all of it, byte for byte.
    straddle_requote_ticks: int = 0
    #: ADAPTIVE COMPLETION REPRICING (release candidate B; see
    #: src/l5_btc5m_adaptive_completion.py). False -- the default -- leaves
    #: every decision byte-identical. The budget is a floor on the whole
    #: inventory if a repriced completion fills; it sits INSIDE the window
    #: and campaign loss limits, never beside them.
    adaptive_completion: bool = False
    ac_loss_budget_usd: Decimal = D("0.05")
    ac_min_dwell_s: float = 20.0
    ac_ev_margin_usd: Decimal = D("0.002")
    #: FILL-CONDITIONED VALUATION A/B (L5_BTC5M_WINWIN_FCV=ALTERNATE): set
    #: per window by the executor. False -- the default -- is byte-identical.
    winwin_fcv: bool = False
    #: ==================================================================
    #: THE WINDOW'S WORST-CASE SETTLEMENT LOSS, BOUNDED DIRECTLY.
    #:
    #: WHY THE EXISTING BOUNDS DO NOT ADD UP TO ONE. The pair ceiling
    #: bounds the two prices QUOTED TOGETHER in one step. It says nothing
    #: about an UP leg filled at 0.97 at t=20s and a DOWN leg filled at
    #: 0.97 at t=200s after the market reversed: that is a MATCHED pair
    #: costing 1.94 and paying 1.00, the unmatched ceiling does not see it
    #: because nothing is unmatched, and each quote was under the pair
    #: ceiling when it was made. Bounded only by the per-side caps, a
    #: window could lose S * (2 - 1/0.99), about 0.99 of ONE side's cap --
    #: $1.19 at $1.20 a side -- while every existing check passed. An
    #: earlier proposal for this mode stated $0.55 from "unmatched cap
    #: plus a clip". That was wrong for exactly this reason.
    #:
    #: WHAT IS BOUNDED. A window settles UP or DOWN, so what it can lose
    #: is  total cost - min(UP shares, DOWN shares).  Before any leg is
    #: placed, that figure is taken over EVERY subset of the orders that
    #: could still fill -- everything resting, including orders with a
    #: cancel in flight, everything queued this step, and the leg itself
    #: -- and the leg is refused, WINDOW_LOSS_CEILING, if any subset
    #: exceeds this. Cost minus a minimum is convex in the fill
    #: fractions, so the maximum is at full-or-nothing fills and partial
    #: fills cannot exceed it. By induction no reachable inventory does.
    #:
    #: It can only ADD a refusal. Zero -- the default -- disables it and
    #: changes nothing.
    straddle_max_window_loss_usd: Decimal = D("0")
    #: WITHDRAW A LEG THAT HAS RESTED THIS LONG, by exact id, and quote
    #: afresh on a later step. Independent of the requote setting and of
    #: every hold, so no state can keep a leg past it. It exists because the independent
    #: watchdog latches the ACCOUNT-WIDE halt on any order older than
    #: 300s: a quote that sat unmoved on a quiet book from the open would
    #: be about 298s old when the window's end cancels it -- inside the
    #: limit by two seconds, and outside it on one slow step. Zero -- the
    #: default -- disables it.
    straddle_leg_max_age_s: float = 0.0
    #: ==================================================================
    #: THE BEHAVIOUR-PROBE WAIVER. INERT UNLESS IT HOLDS THE EXACT TOKEN.
    #:
    #: Set ONLY by `Btc5mExecutor.step`, per step, when
    #: `l5_behaviour_probe.evaluate` has validated the owner's
    #: one-window document for the market being stepped. It has no env
    #: reader of its own and no default but None.
    #:
    #: WHAT IT DOES. A leg the entry-EV gate refused SOLELY because a rate
    #: is not set (`*_NOT_SET`) is admitted, on the window loss ceiling
    #: instead of on expected value. It cannot turn a NEGATIVE EV into an
    #: admission, cannot admit anything while a rate is set, and is
    #: re-checked HERE against the loss ceiling, book-relative mode and the
    #: requote being in force -- so a waiver that arrived without them, by
    #: whatever route, admits nothing.
    straddle_ev_waiver: Optional[str] = None
    #: THE COMBINED BOUND, replacing the per-leg 0.50. The two quotes
    #: together may not cost more than this; at or above 1.00 a matched
    #: pair cannot profit before costs, so the ceiling must sit below it
    #: with room for fees. Zero disables book-relative quoting, which is
    #: the default.
    straddle_pair_ceiling: Decimal = D("0")
    #: HAS THE FILL MODEL FOR THESE PRICES BEEN MEASURED?
    #:
    #: The entry-EV gate's three rates were measured at 0.08 rungs. They
    #: do not transfer to a quote sitting on the bid: the fill
    #: probability, the natural-pair rate and the lone-leg win rate are
    #: all different there, and feeding 0.08-measured rates into a 0.30
    #: rung would not refuse -- it would return a CONFIDENT WRONG NUMBER.
    #: That is worse than refusing, so this is an explicit, separate
    #: permission. False -- the default -- refuses book-relative quoting
    #: with FILL_MODEL_UNMEASURED.
    #:
    #: It is NOT a bypass of the EV gate. The gate still runs and still
    #: has to admit the rung. This only says whether the rates it is
    #: being given are believed to describe these prices.
    straddle_fill_model_measured: bool = False
    #: RESERVE THE COST OF COMPLETING WHAT WE ARE ABOUT TO BUY.
    #:
    #: Measured 2026-11-17 window 1500z: a 0.08 entry filled twice for
    #: 3.74 shares, and completing it needed about $2.66 of the opposite
    #: side against a $1.60 envelope. Completion cost roughly NINE TIMES
    #: the entry, so entry and completion capital cannot be sized as if
    #: comparable -- the completion was unfundable by construction and
    #: never fired.
    #:
    #: Admitting qty q at price p reserves (ceiling - p) * q on top of
    #: the p * q spent now, i.e. the pair costs at most ceiling * q in
    #: total. The reserve therefore follows the ACTUAL entry price.
    #:
    #: IT GUARANTEES NOTHING. Reserved capital is capital, not a fill:
    #: the completion still has to be available and economic. And it
    #: must not silently stop all accumulation, so when the room is too
    #: small the SIZE IS SHRUNK to what the room can complete, and only a
    #: size below the venue minimum refuses, named COMPLETION_UNFUNDABLE.
    straddle_completion_reserve: bool = False
    #: ==================================================================
    #: ONE DECISION PROCESS OVER EVERY ALTERNATIVE (requirement 5).
    #:
    #: `src/l5_inventory_decision.rank()` already IS this: it prices
    #: HOLD, MAKER_COMPLETE, TAKER_COMPLETE and TAKER_PARTIAL on ONE
    #: arithmetic, ranks them by expected worst-case-after, and chooses
    #: HOLD unless an alternative STRICTLY improves the worse settlement
    #: outcome. It is tested, and the PMUS lane already consults it.
    #:
    #: NO MODULE NAMES FROM THE EXECUTION OR NETWORK LAYERS APPEAR IN
    #: THIS FILE, not even in a comment. An architectural test greps this
    #: source for them, and my first draft of this very comment named one
    #: and tripped it. The grep is crude and it is correct: a pure
    #: decision module should not be reaching into the layer that moves
    #: money. The ranker is pulled in by a LOCAL import inside
    #: `_rank_inventory`, so nothing new is imported at module scope.
    #:
    #: THIS LANE NEVER CALLED IT. It had its own narrower completion
    #: branch, which could only ever rest at the pair-cost ceiling or
    #: cross it -- it could not compare completing against reducing
    #: against holding on one scale. So this is a WIRING change, not a
    #: new strategy and not a second controller.
    #:
    #: IT REPLACES THE CHOICE, NOT THE GUARDS. Everything downstream
    #: still applies in full: the pair-cost target, `_completion_cross`'s
    #: all-in dominance test, the adapter's `completion_taker_fault`
    #: (depth walk with haircut, slippage charged against us, dearest-lot
    #: basis, >=1c locked, notional cap), the envelope's taker_allowed,
    #: post-only enforcement, and every exposure and loss ceiling. A rank
    #: that chooses TAKER_COMPLETE is a REQUEST, and any one of those
    #: refusing keeps the completion resting.
    #:
    #: False -- the default -- keeps the existing branch exactly.
    inventory_ranking_enabled: bool = False
    #: A RANKER THAT COULD PRICE NOTHING HAS EXPRESSED NO PREFERENCE.
    #:
    #: `_rank_inventory` passes `maker_fill_rate=None` on purpose -- the
    #: rate has never been measured at these prices and inventing one is
    #: forbidden -- so MAKER_COMPLETE comes back `available=False`. With
    #: taker completion disabled by policy every taker route is
    #: unavailable too. The ONLY available alternative is then HOLD, in
    #: every book, forever, and the controller reads that as "RANKED_HOLD:
    #: nothing on offer beats waiting" and withdraws the baseline
    #: completion. Enabling the ranker therefore REMOVED the only
    #: risk-reducing completion the controller had. Observed: with
    #: cpc=0.96 and a lopsided UP leg, ranker OFF places DOWN @0.36x0.50
    #: and ranker ON places nothing.
    #:
    #: True distinguishes the two HOLDs. A HOLD taken over at least one
    #: AVAILABLE non-HOLD alternative is a real comparison and still
    #: binds. A HOLD with no available alternative is a vacuous veto, and
    #: the baseline completion proceeds -- through every guard below it,
    #: unchanged: price range, pair target, min qty, already-working,
    #: exposure room, and the side and unmatched caps. It widens no
    #: bound, invents no fill rate and authorizes no taker.
    ranker_vacuous_hold_falls_back: bool = False
    #: THE EXPECTED VALUE WE WILL PAY TO REMOVE A WORST CASE.
    #:
    #: The ranking basis is expected WORST-case, not expected value --
    #: deliberately, because an EV ranking prefers carrying every
    #: unmatched leg (holding has EV zero; completing has EV minus the
    #: fee). So the chosen action can be RISK-REDUCING YET EV-NEGATIVE:
    #: it buys away the bad tail and pays for it.
    #:
    #: That is a real decision and it must be bought deliberately, so it
    #: is bounded in dollars. None -- the default -- means NO budget,
    #: which `rank` treats as refusing any alternative whose EV give-up
    #: cannot be measured, and the step report labels every chosen action
    #: POSITIVE_EV or RISK_REDUCING_EV_NEGATIVE either way.
    max_completion_ev_giveup_usd: Optional[Decimal] = None
    #: ------------------------------------------------------------------
    #: COMPLETION CROSSING. Whether a chosen completion may LIFT the
    #: opposite side's offer instead of resting at the pair-cost ceiling.
    #:
    #: WHY THIS EXISTS. The patient completion below rests at
    #: `straddle_completion_pair_cost - avg_cost_of_the_held_leg` -- a
    #: BUDGET CEILING, not a market price. Nothing ever priced it against
    #: the book, with two consequences:
    #:
    #:   1. When the offer is already BELOW the ceiling the completion
    #:      still rests AT the ceiling, forgoing a strictly cheaper fill
    #:      of the same side in the same size.
    #:   2. A resting BUY only fills when a seller comes DOWN to it, so
    #:      the patient completion fills precisely when that side is
    #:      being marked down -- adverse selection by construction. The
    #:      cheap fills it was supposed to catch are the ones it misses.
    #:
    #: This does not decide WHETHER to complete; the pair-cost gate below
    #: already did that. It decides only HOW the completion it already
    #: chose is executed: rest at the ceiling, or lift a cheaper offer.
    #: That is a DOMINANCE comparison on one side, one size, fees
    #: included -- not a directional bet -- so it needs no settlement
    #: probability and makes none up.
    #:
    #: ZERO/False IS THE DEFAULT AND REFUSES, and crossing needs BOTH
    #: this and the envelope's `taker_allowed`. Two independent switches,
    #: because crossing spends the spread and a single flag flipped by
    #: accident should not be able to do that.
    completion_cross_enabled: bool = False
    #: How far ABOVE the offer the crossing limit may sit, in ticks, so a
    #: book that moves between decision and arrival can still fill. The
    #: limit is capped by the ceiling regardless, so slippage can never
    #: widen the pair beyond its budget. Zero -- the default -- prices the
    #: limit exactly at the offer.
    completion_cross_slippage_ticks: int = 0
    #: The per-share saving, FEES INCLUDED, that crossing must beat the
    #: resting ceiling by before it is worth spending the spread. Zero
    #: permits any strict improvement; it is never permitted to cross for
    #: a worse or equal all-in price than resting.
    completion_cross_min_margin: Decimal = D("0")
    #: STRADDLE only: PATIENT COMPLETION of a lone leg. Zero disables it and
    #: is the default, so the mode's behaviour is byte-for-byte unchanged
    #: until an owner sets it.
    #:
    #: WHAT IT DOES. When one straddle leg has filled and the other has not,
    #: this rests an ADDITIONAL order on the unfilled side at
    #: `straddle_completion_pair_cost - avg_cost_of_the_held_leg`, so the
    #: pair costs exactly this much if it fills. The cheap straddle rung
    #: STAYS where it is -- this is a fallback, never a replacement.
    #:
    #: WHY NOT THE EXISTING HEDGE. `hedge_enabled` does the replacement
    #: version: it cancels anything on the hedge side that is not at the
    #: hedge price, which kills the cheap rung. Measured on 183 windows,
    #: that is WORSE than doing nothing -- -1.33 to -0.35 c/window against
    #: +2.86 today -- because forfeiting fourteen +84c pairs costs more
    #: than rescuing 169 lone legs. Keeping the rung and ADDING the
    #: completion is +4.79 c/window at a 0.96 pair cost, t +2.53.
    #:
    #: WHY IT CANNOT MAKE THINGS WORSE THAN NOT TRYING. A filled completion
    #: returns `1 - pair_cost` and a held losing leg returns `-entry`. At a
    #: 0.96 pair cost that is +4c against -8c. If it never fills we are
    #: exactly where we started, so the arm is weakly dominant in the fill
    #: rate: measured +3.23 c/window even if it fills only 20% of the times
    #: the price reaches it.
    #:
    #: THE COST IT DOES CARRY, stated because it is real: when the held leg
    #: would have WON, completing turns +0.92 into +0.04. Lone legs win
    #: about 3.6% of the time and that loss is already priced into the
    #: figures above.
    straddle_completion_pair_cost: Decimal = D("0")
    #: UNIFIED INVENTORY-AWARE SIZING (requires straddle_payoff_sizing).
    #: One sizing decision per side: maker completion is the light side's
    #: best-bid leg sized by payoff_quantity (no separate maker completion
    #: order, no 0.96 maker repricing); every outstanding order, including
    #: one whose cancel is still pending, counts as a possible fill; once
    #: both outcomes are locked positive, any order whose fill could lower
    #: that floor at ANY fill state is cancelled or withheld. The taker
    #: completion path and its restrictions are unchanged. Default off.
    straddle_unified_sizing: bool = False
    #: TRAJECTORY ACCUMULATION (requires straddle_unified_sizing). 0 = off,
    #: and the locked floor stays terminal exactly as before. Above 0, a
    #: locked win-win position is a starting point: a new maker leg may be
    #: sized past what keeps both outcomes at the current floor, judged
    #: JOINTLY with the partner side's live maker price -- the pair must
    #: cost <= `straddle_trajectory_pair_cost` (fees included), so every
    #: completed pair raises BOTH settlement payoffs -- and judged at EVERY
    #: fill state of every order that can still fill (either leg alone,
    #: partial, neither), the worst of which may fall at most this many
    #: dollars below max(locked floor, 0). It bounds temporary
    #: deterioration only; every side, unmatched, window-loss, exposure
    #: and account limit still applies unchanged.
    straddle_trajectory_dip_usd: Decimal = D("0")
    straddle_trajectory_pair_cost: Decimal = D("0.96")
    #: LOCK PRESERVE (requires a trajectory dip > 0). DEFAULT OFF: False
    #: leaves every decision byte-identical. True: once we HOLD inventory
    #: whose worst settlement outcome is >= 0 (a win-win lock), the
    #: trajectory floor is that lock itself, not lock - dip, so no
    #: trajectory leg can take guaranteed profit away. Legs that keep or
    #: raise the worst outcome (WIN_WIN completion) are unaffected, and so
    #: is the first dip from FLAT (no inventory). Evidence: of 245 live
    #: fills that broke an existing lock, 204 were TRAJECTORY_ADD.
    straddle_trajectory_lock_preserve: bool = False
    #: LOCK AND GROW threshold (only read when lock preserve is on).
    #: Below it, a held lock 0 <= worst < this keeps the ordinary trajectory
    #: dip, so the position can still GROW the guarantee exactly as before.
    #: At or above it, the guarantee earned so far is the floor: no order
    #: (new, resting or pending-cancel, judged at every fill vertex by
    #: `_lock_protect`) may lower it. The worst outcome can then never
    #: fall, so it is the peak guarantee -- no per-window state needed.
    #: 0 (default) = protect every lock (strict lock-preserve).
    straddle_trajectory_lock_min_usd: Decimal = D("0")
    #: NO AVERAGING DOWN INTO A FALLING SIDE (2026-12-05). DEFAULT OFF:
    #: None leaves every decision byte-identical. A Decimal tolerance T
    #: turns it on: no BUY on a side may EXTEND the position (buy beyond
    #: that side's deficit) at a price below OUR LAST FILL on that side
    #: minus T. Completion quantity (up to the deficit) is never touched,
    #: buys at or above the anchor are never touched, and a side we have
    #: not yet bought has no anchor. Resting extending legs priced below
    #: the anchor are cancelled. Evidence (131 live windows, subset
    #: replay, reports/l5_btc5m_residual_paths_20261205.md): extending
    #: buys below the last same-side fill are worth -3.5 c/contract and
    #: are negative in every chronological split; blocking them beats 100%
    #: of equal-volume random-drop controls on the current build.
    straddle_no_avg_down_tol: Optional[Decimal] = None
    #: LATE-EXTENSION CUTOFF (2026-12-05). DEFAULT OFF: None leaves every
    #: decision byte-identical. A number of seconds C turns it on: from
    #: t >= C in the window, every BUY is COMPLETION-ONLY on both sides --
    #: exactly the no-averaging-down rule with both anchors at 1, so it
    #: reuses that rule's accounting (cancels in flight and recovery orders
    #: counted, recovery never touched, resting extensions beyond the
    #: deficit cancelled, completions up to the deficit kept at any price).
    #: Flat at t >= C therefore means no new first leg. Evidence (all 130
    #: live windows, guard + lock-and-grow replay,
    #: reports/l5_btc5m_economic_blocker_20261205.md): extending contracts
    #: bought in minutes 3-4 are worth -7.7 c/contract on the current
    #: build; C = 180 adds +$0.058 over the frozen guard on 97 windows
    #: (residual +$0.092, matched -$0.034) and beats 100% of
    #: price-bucket-matched random extra drops.
    straddle_extend_cutoff_s: Optional[float] = None
    #: COMPLETION DEPTH CAP (default None = off). A non-recovery BUY on the
    #: DEFICIT side priced more than this many ticks below that side's bid
    #: is not placed, and such a resting one is cancelled. A resting buy
    #: that deep fills only when the price runs through it: on the current
    #: build those completion fills settled -20.4 c/contract (36 fills,
    #: window-clustered CI -37.8 to -2.3; scripts/l5_btc5m_eval/dynamic/
    #: completion_depth_grid.py). It ONLY REMOVES buys; it never adds,
    #: enlarges or reprices one. Unreadable or negative -> 0 (strictest).
    straddle_completion_max_depth_ticks: Optional[int] = None
    #: OPENING-LEG OFFSET, A MEASUREMENT PROBE (2026-12-06). DEFAULT 0 =
    #: OFF, which leaves every decision and the report byte-identical.
    #: k in 1..3: while the window holds NO inventory on EITHER side (both
    #: legs are opening legs), each book-relative leg rests k ticks below
    #: that side's own bid instead of at its book rung -- never above the
    #: rung it replaces, so never above the bid, post-only as before, and
    #: sized from the same dollar clip. Once any inventory exists every
    #: leg is an extension or a completion and this does nothing: it never
    #: touches extensions, completions, recovery, the guards, the lock,
    #: any cap or taker permission. Anything outside 0..3 is 0.
    straddle_open_offset_ticks: int = 0
    #: DYNAMIC ACTION EVALUATION, EVALUATION ONLY (2026-12-05). DEFAULT
    #: OFF: False leaves every decision and the report byte-identical. True
    #: adds `evaluation["action_eval"]`: every executable action now (hold,
    #: maker buy at/inside/below the touch over a quantity grid, taker buy,
    #: reduce) valued on the WHOLE position at every fill state of the
    #: working orders, with EV = P(fill) x qty x (fair - price - fee -
    #: adverse selection + calibrated reward), the hard limits deciding
    #: feasibility and the static rules (pair cap, lock-and-grow floor, last
    #: fill guard, extension cutoff, fixed clip) REPORTED as blocking or not.
    #: It never changes `want`. See src/l5_action_value.py.
    action_eval: bool = False
    #: the value model for action_eval (None: AV.DEFAULT_MODEL)
    action_eval_model: Optional[Dict[str, Any]] = None
    #: ACCUMULATE only: ticks below the favorite's bid an entry rests at.
    #: 0 joins the bid, which is where a maker buy has queue priority and
    #: the smallest gap to the price the band speaks about.
    accumulate_depth_ticks: int = 0
    #: ACCUMULATE only: how many of this strategy's own entry orders may
    #: rest on the favorite at once. The executor's `max_live_orders` is a
    #: separate, harder bound and the smaller of the two is what binds.
    #: FOUR, because four $0.10 clips are what a $0.45 ceiling holds, so the
    #: CAP is what stops accumulation rather than a count: measured on the
    #: 142-window tape, a limit of 2 refused 20 entries the cap would have
    #: allowed and a limit of 4 refuses 1. Raising it further changes
    #: nothing at this clip size.
    max_resting_entries: int = 4
    #: Whether an unmatched leg is completed with the opposite side at all.
    #: False is favorite accumulation: a directional inventory with no pair
    #: formation, so no HEDGE_UNDERDOG is ever emitted, nothing is reserved
    #: for a completion, and a resting order on the non-favorite side is
    #: cancelled rather than read as a hedge.
    hedge_enabled: bool = True
    #: ---------------- OPT-IN LOSS RECOVERY (STRADDLE only). DEFAULT OFF.
    #: See `recovery_plan`. "OFF" leaves every decision byte-identical.
    #: "MAKER" rests at most one whole-position-improving buy at the hedge
    #: side's own bid; "MAKER_THEN_TAKER" may, once, after the maker wait,
    #: cross for the same purpose. The trigger, horizon and maker wait are
    #: the values frozen in reports/l5_btc5m_recovery_preregistration_
    #: 20261204.md; changing them is a new hypothesis, not a tuning.
    straddle_recovery_mode: str = "OFF"
    straddle_recovery_mark_trigger: Decimal = D("-0.01")
    straddle_recovery_stop_s: float = 270.0
    straddle_recovery_maker_wait_s: float = 30.0
    #: total recovery notional per window, maker and taker together
    straddle_recovery_max_usd: Decimal = D("0.10")
    #: taker fee is costed at the larger of this and `taker_fee_coef`
    straddle_recovery_fee_coef: Decimal = D("0.11")
    #: a taker recovery may take at most this share of displayed depth
    straddle_recovery_depth_haircut: Decimal = D("0.75")
    #: a taker recovery's expected cost at mid may be at most this share
    #: of the worst-case improvement it buys. A guard against paying a
    #: wide spread for a small improvement; chosen a priori, not fitted
    #: to any outcome.
    straddle_recovery_taker_cost_ratio: Decimal = D("0.10")
    #: whether a recovery buy may price above the live pair cap
    #: (`straddle_max_completed_pair_cost`, else the trajectory pair cost)
    #: less the held side's average. False keeps the 0.96 rule binding on
    #: recovery as on everything else; True needs separate authorization.
    straddle_recovery_pair_cap_exempt: bool = False
    #: CAMPAIGN GUARDS: recovery cannot repeatedly lock in losses. Both
    #: are counted from the executor's own ledger since the campaign's
    #: `started_utc`, so they reset only with a new, separately authorized
    #: campaign. Fixed a priori; neither is fitted to any settlement.
    #:
    #: (1) The recovery orders' own net contribution: each order's
    #: redemption less its cost and fee. A settled market counts at its
    #: result. A market not yet settled counts at the recovery leg's
    #: WORST outcome, i.e. the hedge side losing. Once the net locked
    #: loss reaches this amount, no new recovery order is placed this
    #: campaign. That is one window-loss cap.
    straddle_recovery_campaign_max_locked_loss_usd: Decimal = D("0.20")
    #: (2) The expected trading cost at mid of every filled recovery order
    #: (filled qty x (price + fee - mid at send)). Maker recovery is
    #: required to cost <= 0. Once the sum reaches this amount, no new
    #: taker recovery is placed this campaign.
    straddle_recovery_campaign_max_expected_cost_usd: Decimal = D("0.05")


#: the recovery modes `Params.straddle_recovery_mode` accepts
RECOVERY_OFF, RECOVERY_MAKER, RECOVERY_MAKER_THEN_TAKER = \
    "OFF", "MAKER", "MAKER_THEN_TAKER"
RECOVERY_MODES = (RECOVERY_OFF, RECOVERY_MAKER, RECOVERY_MAKER_THEN_TAKER)
#: the reason every recovery order carries; the executor maps it to STRADDLE
RECOVERY_REASON = "STRADDLE_RECOVERY"
EV_ACCRETIVE = "EV_ACCRETIVE"
LOSS_REDUCTION = "LOSS_REDUCTION"


# --------------------------------------------------------------- readers

def _dec(x: Any) -> Optional[Decimal]:
    """A finite Decimal, or None. bool is not a number here."""
    if x is None or isinstance(x, bool):
        return None
    try:
        d = x if isinstance(x, Decimal) else D(str(x))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _num(x: Any) -> Optional[float]:
    """A finite float, or None."""
    if x is None or isinstance(x, bool):
        return None
    try:
        f = float(x)
    except (ValueError, TypeError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _other(side: str) -> str:
    return DOWN if side == UP else UP


def _floor_to(x: Decimal, step: Decimal) -> Decimal:
    return (x / step).to_integral_value(rounding=ROUND_FLOOR) * step


def _floor_qty(x: Decimal, params: Params) -> Decimal:
    """Down to a multiple of min_qty, then to 0.01. Never negative."""
    if x <= 0:
        return D("0.00")
    return _floor_to(_floor_to(x, params.min_qty), CENT).quantize(CENT)


def _read_inventory(inventory: Any) -> Optional[Dict[str, tuple]]:
    """{side: (qty, cost)}; a missing side is flat; anything odd is None."""
    if not isinstance(inventory, dict):
        return None
    out = {}
    for side in SIDES:
        leg = inventory.get(side)
        if leg is None:
            out[side] = (ZERO, ZERO)
            continue
        if not isinstance(leg, dict):
            return None
        qty, cost = _dec(leg.get("qty")), _dec(leg.get("cost"))
        if qty is None or cost is None or qty < 0 or cost < 0:
            return None
        if qty == 0 and cost > 0:           # cost with nothing held: not ours
            return None
        out[side] = (qty, cost)
    return out


def _read_resting(resting: Any) -> Optional[List[Dict[str, Any]]]:
    """Normalised resting BUY orders, or None when any one is unreadable."""
    if not isinstance(resting, (list, tuple)):
        return None
    out = []
    for o in resting:
        if not isinstance(o, dict) or o.get("id") is None:
            return None
        price, qty, age = _dec(o.get("price")), _dec(o.get("qty")), _num(o.get("age_s"))
        if o.get("side") not in SIDES or price is None or qty is None or age is None:
            return None
        if not (ZERO < price < ONE) or qty <= 0 or age < 0:
            return None
        row = {"id": o["id"], "side": o["side"], "price": price,
               "qty": qty, "age_s": age}
        if o.get("reason") is not None:
            #: optional, and only ever read to tell a straddle leg from a
            #: completion when requoting. Absent means "unknown", and an
            #: unknown order is never requoted.
            row["reason"] = str(o["reason"])
        if o.get("cancel_pending"):
            #: asked to cancel, not yet terminal: it can still fill
            row["cancel_pending"] = True
        out.append(row)
    return out


def _aged_leg_cancels(resting: Any, params: "Params") -> List[Dict[str, Any]]:
    """A CANCEL for every STRADDLE_LEG at or past `straddle_leg_max_age_s`.

    Read from the RAW resting list, before it is validated, so it works on
    the early holds. An order whose age or reason cannot be read is left to
    the paths that handle unreadable orders; this never guesses.
    """
    try:
        limit = float(params.straddle_leg_max_age_s or 0)
    except (TypeError, ValueError):
        return []
    if not (limit > 0) or not isinstance(resting, (list, tuple)):
        return []
    out, seen = [], set()
    for o in resting:
        if not isinstance(o, dict) or o.get("id") is None \
                or o.get("reason") != "STRADDLE_LEG" or o["id"] in seen:
            continue
        age = _num(o.get("age_s"))
        if age is not None and age >= limit:
            seen.add(o["id"])
            out.append({"op": "CANCEL", "id": o["id"]})
    return out


def _cancel_all(resting: Any) -> List[Dict[str, Any]]:
    """A CANCEL for every resting order that has an id, readable or not."""
    out, seen = [], []
    if isinstance(resting, (list, tuple)):
        for o in resting:
            if isinstance(o, dict) and o.get("id") is not None and o["id"] not in seen:
                seen.append(o["id"])
                out.append({"op": "CANCEL", "id": o["id"]})
    return out


# ----------------------------------------------------------- probability

def p_up_from_spot(spot: Any, strike: Any, t_left_s: Any,
                   vol_per_sqrt_s: Any) -> Optional[Decimal]:
    """P(UP) = Phi((spot - strike) / (vol * sqrt(t_left))). None if unreadable.

    `vol_per_sqrt_s` is in index dollars per square-root second. With no
    time left the outcome is decided: 1 when spot >= strike, else 0.
    """
    s, k, t = _num(spot), _num(strike), _num(t_left_s)
    if s is None or k is None or t is None:
        return None
    if t <= 0:
        return ONE if s >= k else ZERO
    v = _num(vol_per_sqrt_s)
    if v is None or v <= 0:
        return None
    z = (s - k) / (v * math.sqrt(t))
    p = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    return D(repr(min(1.0, max(0.0, p)))).quantize(D("0.000001"))


# -------------------------------------------------------------- exposure

def _side_committed_usd(side: str, inv: Dict[str, tuple],
                        rest: List[Dict[str, Any]]) -> Decimal:
    """Filled cost plus resting notional ON ONE SIDE.

    Resting notional counts because an order we have placed is money we
    have already committed: a side cap that ignored resting orders could
    be breached by fills we had already asked for.
    """
    filled = inv[side][1]
    resting = sum((o["price"] * o["qty"] for o in rest
                   if o["side"] == side), ZERO)
    return filled + resting


def _prospective_unmatched_usd(side: str, price: Decimal, qty: Decimal,
                               inv: Dict[str, tuple],
                               rest: Optional[List[Dict[str, Any]]] = None
                               ) -> Decimal:
    """Cost of the unmatched portion if THIS clip filled and the opposite
    side did not move.

    Judged before the order is placed, and judged on the assumption that
    the clip fills and its hedge does not -- which is the case the bound
    exists for. The unmatched quantity is valued at the heavy side's
    average cost, because what an unmatched contract loses is what was
    paid for it, not a dollar.

    EVERY OUTSTANDING ORDER COUNTS, not just the one being placed.
    Reasoning from inventory plus this clip alone left a real hole: once
    repricing moves the quote, two same-side orders can rest at the same
    time, and each was admitted against an inventory that did not include
    the other. The reachable unmatched cost was therefore the ceiling
    PLUS another clip, which is why a 3-window campaign at $0.30 clips
    could not be proved inside a $1.00 ceiling and had to be cut to
    $0.15. Counting the resting book closes that: the bound becomes the
    ceiling itself.
    #
    #: It is DELIBERATELY PESSIMISTIC ON ONE SIDE ONLY -- our own
    #: same-side orders are assumed to fill, while the opposite side's are
    #: not. Crediting the opposite side's resting orders would net away
    #: exactly the exposure this bound exists to measure.
    #
    #: `rest` is optional so the pure arithmetic stays callable without a
    #: book; omitting it reproduces the old, looser answer.
    """
    other = _other(side)
    q_side, c_side = inv[side]
    q_side = q_side + qty
    c_side = c_side + price * qty
    if rest:
        for o in rest:
            if o["side"] == side:
                q_side = q_side + o["qty"]
                c_side = c_side + o["price"] * o["qty"]
    q_other, c_other = inv[other]
    if q_side > q_other:
        heavy_q, heavy_c, unmatched = q_side, c_side, q_side - q_other
    elif q_other > q_side:
        heavy_q, heavy_c, unmatched = q_other, c_other, q_other - q_side
    else:
        return ZERO
    if heavy_q <= 0:
        return ZERO
    return (heavy_c / heavy_q) * unmatched


#: the one value of `Params.straddle_ev_waiver` that means anything. Spelled
#: here and in `l5_behaviour_probe.CLASS`; a test holds them equal.
def one_sided_verdict(*, side: str, price: Decimal, qty: Decimal,
                      inv: Dict[str, tuple],
                      rest: Optional[List[Dict[str, Any]]],
                      partner_open: bool, p_up: Any, p_source: Any,
                      p_age_s: Any, params: "Params") -> Dict[str, Any]:
    """May this leg be placed, given what it does to the imbalance?

    See `Params.straddle_one_sided_control`. Pure: it reads inventory, the
    resting book and the probability it is handed, and decides nothing but
    this one leg.

    `extends` is how many of the leg's shares would sit beyond what the
    OTHER side already holds, counting everything already working on this
    side as if it fills -- the case a bound exists for. `completes` is the
    rest. A leg that only completes is always allowed here; every other
    limit still applies to it afterwards.

    The comparison a completion rests on is reported, not enforced: buying
    the missing side at x turns a position worth p_held into a certain 1,
    so it is worth p_side - x against holding, and `pair_cost` says what
    the pair then cost.
    """
    other = _other(side)
    working = sum((o["qty"] for o in (rest or ()) if o["side"] == side),
                  ZERO)
    after = inv[side][0] + working + qty
    extends = min(qty, max(ZERO, after - inv[other][0]))
    completes = qty - extends
    out: Dict[str, Any] = {"side": side, "price": str(price),
                           "qty": str(qty), "extends": str(extends),
                           "completes": str(completes),
                           "partner_open": bool(partner_open),
                           "p_side": None, "lone_edge": None,
                           "pair_cost": None, "value_vs_holding": None,
                           "allowed": True, "why": None}
    p = _dec(p_up)
    independent = (p is not None and ZERO <= p <= ONE
                   and p_source is not None
                   and str(p_source).upper() != "BOOK")
    age = _num(p_age_s)
    fresh = (independent and age is not None and 0 <= age
             <= float(params.straddle_one_sided_max_p_age_s))
    if independent:
        p_side = p if side == UP else ONE - p
        out["p_side"] = str(p_side)
        out["value_vs_holding"] = str(p_side - price)
    if completes > 0 and inv[other][0] > 0:
        out["pair_cost"] = str(inv[other][1] / inv[other][0] + price)
    if extends <= 0:
        out["why"] = "COMPLETES_PAIR"
        return out
    if partner_open:
        out["why"] = "PARTNER_QUOTABLE"
        return out
    if not fresh:
        out.update(allowed=False, why="ONE_SIDED_P_UNKNOWN")
        return out
    edge = p_side - price - params.adverse_selection_per_share
    out["lone_edge"] = str(edge)
    if edge >= params.min_edge_per_share:
        out["why"] = "LONE_EDGE_OK"
        return out
    out.update(allowed=False, why="ONE_SIDED_NO_EDGE")
    return out


EV_WAIVER_TOKEN = "BEHAVIOUR_PROBE_EV_UNPROVEN"


EV_BASIS_POSITION = "POSITION"


def position_order_economics(*, side: str, price: Decimal, qty: Decimal,
                             inv: Dict[str, tuple], fill_edge: Any,
                             fee_per_share: Any) -> Dict[str, Any]:
    """What one more filled order does to the WHOLE position.

    See `Params.straddle_ev_basis`. Pure arithmetic on what is held and
    what is proposed. `fill_edge` is the measured value of a filled share
    minus its price; None means unmeasured and is refused, never read as
    zero. The verdict has the shape `SEV.admits` returns.
    """
    cost = inv[UP][1] + inv[DOWN][1]
    before = {UP: inv[UP][0] - cost, DOWN: inv[DOWN][0] - cost}
    fee = _dec(fee_per_share)
    fee = ZERO if fee is None else fee
    spend = qty * price + qty * fee
    after = {s_: before[s_] - spend + (qty if s_ == side else ZERO)
             for s_ in SIDES}
    out = {"basis": EV_BASIS_POSITION, "side": side,
           "pnl_if_up_before": str(before[UP]),
           "pnl_if_down_before": str(before[DOWN]),
           "pnl_if_up_after": str(after[UP]),
           "pnl_if_down_after": str(after[DOWN]),
           "worst_before": str(min(before.values())),
           "worst_after": str(min(after.values())),
           "completes_shares": str(max(ZERO, min(
               qty, inv[_other(side)][0] - inv[side][0]))),
           "fill_edge_per_share": None, "expected_change_usd": None}
    edge = _dec(fill_edge) if fill_edge is not None else None
    if edge is None:
        out.update(ok=False, reason="FILL_EDGE_NOT_SET")
        return out
    ev = edge - fee
    out.update(fill_edge_per_share=str(edge), ev_per_share=str(ev),
               expected_change_usd=str(ev * qty))
    if ev <= ZERO:
        out.update(ok=False, reason="EV_NOT_POSITIVE")
    else:
        out.update(ok=True, reason=None)
    return out


def with_ev_waiver(params: "Params") -> "Params":
    """A copy of `params` carrying the behaviour-probe token. The ONLY way
    the token is ever attached, and it is called from exactly one place:
    `Btc5mExecutor.step`, after the injected probe function said yes."""
    return _dc_replace(params, straddle_ev_waiver=EV_WAIVER_TOKEN)


def with_completion_taker(params: "Params") -> "Params":
    """A copy of `params` carrying the completion-only crossing grant.
    Called only from `Btc5mExecutor.step` after `completion_taker_granted`
    said yes; `taker_allowed` is left exactly as it was."""
    return _dc_replace(params, taker_completion_only=True)


def _ev_waived(params: "Params", verdict: Dict[str, Any], bookrel: bool,
               requote: int, loss_cap: Decimal) -> bool:
    """May a leg the EV gate refused be admitted under the behaviour probe?

    ONLY when the refusal is "no rate has been set" and nothing else. Every
    structural condition is re-checked here rather than trusted from the
    caller: the exact token, book-relative quoting, the requote, and above
    all a window loss ceiling in force.
    """
    if params.straddle_ev_waiver != EV_WAIVER_TOKEN:
        return False
    if not str(verdict.get("reason") or "").endswith("_NOT_SET"):
        #: EV_NOT_POSITIVE, EV_BELOW_FLOOR, unreadable inputs: the gate was
        #: able to answer, or something is broken. Neither is waived.
        return False
    if not (bookrel and requote > 0 and loss_cap > ZERO):
        return False
    if (params.straddle_p_pair_natural is not None
            or params.straddle_p_complete is not None
            or params.straddle_p_lone_win is not None):
        return False
    return True


def worst_case_loss_usd(inv: Dict[str, tuple],
                        could_fill: List[tuple]) -> Decimal:
    """The most this window can lose at settlement: cost minus the smaller
    side's shares, maximised over every subset of `could_fill`.

    `inv` is {side: (qty, cost)}; `could_fill` is [(side, price, qty)].
    Exhaustive over subsets -- at most the live-order limit plus what one
    step queues, so a few hundred cases -- because the worst subset is not
    monotone: adding a fill on the LIGHT side can lower the loss.
    """
    best = None
    n = len(could_fill)
    for mask in range(1 << n):
        q = {UP: inv[UP][0], DOWN: inv[DOWN][0]}
        cost = inv[UP][1] + inv[DOWN][1]
        for i in range(n):
            if mask >> i & 1:
                s_, p_, q_ = could_fill[i]
                q[s_] += q_
                cost += p_ * q_
        loss = cost - min(q[UP], q[DOWN])
        if best is None or loss > best:
            best = loss
    return best if best is not None else ZERO


def _repriced_rung(r: Decimal, side: str, inv: Dict[str, tuple],
                   qty: Decimal, params: "Params",
                   hi: Optional[Decimal] = None) -> Optional[Decimal]:
    """The rung, shaded by how lopsided inventory already is.

    The heavy side bids LOWER and the light side HIGHER, by
    `straddle_reprice_ticks_per_clip` ticks for each whole clip of net
    imbalance. Returns None when the shift would leave the mode's
    (0, 0.50) bound -- a clamped-to-the-edge rung would quietly become a
    different trade from the one the owner configured, so it is refused
    instead.
    """
    per = int(params.straddle_reprice_ticks_per_clip or 0)
    if per <= 0 or qty <= 0:
        return r
    other = _other(side)
    skew = (inv[side][0] - inv[other][0]) / qty
    #: whole clips only: a partial fill should not nudge the quote
    clips = int(skew.to_integral_value(rounding=ROUND_FLOOR)) if skew >= 0 \
        else -int((-skew).to_integral_value(rounding=ROUND_FLOOR))
    if clips == 0:
        return r
    tick = _dec(params.tick) or D("0.01")
    #: THE UPPER BOUND IS THE CALLER'S. HALF is the fixed symmetric-pair
    #: rule; a book-relative leg is bounded by the COMBINED pair ceiling
    #: instead, which the caller checks, so it passes ONE here. Keeping
    #: HALF hardcoded would have made every repriced DOWN quote above
    #: 0.50 refuse, i.e. silently disabled repricing in exactly the mode
    #: that needs it.
    top = HALF if hi is None else hi
    out = r - (tick * per * clips)
    if not (ZERO < out < top):
        return None
    #: back onto the grid the venue will accept
    out = (out / tick).to_integral_value(rounding=ROUND_FLOOR) * tick
    if not (ZERO < out < top):
        return None
    return out


def _exposure(inv: Dict[str, tuple], rest: List[Dict[str, Any]]) -> Dict[str, Any]:
    (up_qty, up_cost), (down_qty, down_cost) = inv[UP], inv[DOWN]
    filled = up_cost + down_cost
    resting_notional = sum((o["price"] * o["qty"] for o in rest), ZERO)
    matched = min(up_qty, down_qty)
    if up_qty > down_qty:
        unmatched_side, unmatched = UP, up_qty - down_qty
    elif down_qty > up_qty:
        unmatched_side, unmatched = DOWN, down_qty - up_qty
    else:
        unmatched_side, unmatched = None, ZERO
    pair = None
    if up_qty > 0 and down_qty > 0:
        pair = up_cost / up_qty + down_cost / down_qty
    # Filled inventory only: the losing side pays nothing, the winner $1 each.
    # Negative means the filled book is ahead on either outcome.
    worst_filled = max(filled - up_qty, filled - down_qty)
    return {
        "filled_cost_usd": filled,
        "resting_notional_usd": resting_notional,
        "total_exposure_usd": filled + resting_notional,
        "up_qty": up_qty,
        "down_qty": down_qty,
        "unmatched_side": unmatched_side,
        "unmatched_qty": unmatched,
        "matched_qty": matched,
        "matched_cost_per_pair": pair,
        "worst_case_settlement_loss_usd": worst_filled,
        # Every resting buy fills and then loses: all cost, no payoff. So a
        # resting hedge can only raise this, never lower either figure.
        "worst_case_if_resting_fill_usd": worst_filled + resting_notional,
    }


def exposure(inventory: Any, resting: Any) -> Optional[Dict[str, Any]]:
    """Dollar exposure and worst cases; None when either input is unreadable."""
    inv, rest = _read_inventory(inventory), _read_resting(resting)
    if inv is None or rest is None:
        return None
    return _exposure(inv, rest)


# ------------------------------------------------------ completion reserve

def completion_reserve(inv: Dict[str, tuple], rest: List[Dict[str, Any]],
                       params: "Params", add_side: Optional[str] = None,
                       add_price: Decimal = ZERO, add_qty: Decimal = ZERO
                       ) -> Dict[str, Any]:
    """Dollars the cap must still hold to complete every unmatched share.

    Worst case for the reserve: every resting BUY fills (and the optional
    new order too). The long side is the one with more shares after that;
    each uncovered share needs one share of the other side at a price no
    higher than `hedge_target_pair - avg long cost` -- what an ordinary
    completion may pay -- plus the fee allowance. A flipped-favorite hedge
    may pay up to `hard_pair_ceiling`; for that case the reserve can fall
    short by (ceiling - target) a share and the hedge is sized to the room
    left. Pricing the reserve at the ceiling instead was measured on the 42
    recorded windows (analysis/l5/btc5m_cap_policy_replay.py): it blocked
    entries that later completed cheaply and replayed worse. Shares resting on the short side are
    already in `total_exposure_usd` as resting notional, so they cover their
    part of the gap and are not reserved a second time.
    """
    qty = {s: inv[s][0] for s in SIDES}
    cost = {s: inv[s][1] for s in SIDES}
    for o in rest:
        qty[o["side"]] += o["qty"]
        cost[o["side"]] += o["qty"] * o["price"]
    if add_side in SIDES and add_qty > 0:
        qty[add_side] += add_qty
        cost[add_side] += add_qty * add_price
    if qty[UP] == qty[DOWN]:
        return {"usd": ZERO, "uncovered_qty": ZERO, "long_side": None,
                "price_bound": None}
    long_ = UP if qty[UP] > qty[DOWN] else DOWN
    gap = qty[long_] - qty[_other(long_)]
    avg = cost[long_] / qty[long_]
    bound = max(ZERO, params.hedge_target_pair - avg)
    per = bound + params.completion_fee_per_share
    return {"usd": gap * per, "uncovered_qty": gap, "long_side": long_,
            "price_bound": bound}


# --------------------------------------------------------------- decide

def _result(action, why, orders, evaluation, exp, favorite=None, p_up=None,
            p_source=None) -> Dict[str, Any]:
    return {"action": action, "why": why, "orders": orders,
            "evaluation": evaluation, "exposure": exp, "favorite": favorite,
            "p_up": p_up, "p_source": p_source}


def _place(side, price, qty, reason, *, post_only=True, intent="BUY", slot=0):
    """One order. `slot` is which of the concurrent entries this is: 0
    everywhere except an ACCUMULATE entry beyond the first, where the
    caller needs to tell two identical clips apart without reading either
    as a replay of the other."""
    return {"op": "PLACE", "side": side, "price": price, "qty": qty,
            "post_only": post_only, "intent": intent, "reason": reason,
            "slot": int(slot)}



def payoff_admission(side, price, qty, inv, bid, ask, params):
    """Does buying `qty` of `side` at `price` improve the whole position
    under `pmus_l5_payoff.buy_plan`? Returns {"ok", "why", "edge",
    "plan_qty"}. UP is the payoff module's YES, DOWN its NO. The edge is
    the side's book mid less the price less `straddle_payoff_as`; an
    unreadable input refuses. The plan must want at least the whole clip:
    this gate never resizes an order."""
    try:
        mid_up = (D(str(bid)) + D(str(ask))) / 2
        px, q = D(str(price)), D(str(qty))
        a_s = D(str(params.straddle_payoff_as))
        risk = D(str(params.straddle_payoff_risk))
    except (InvalidOperation, TypeError, ValueError):
        return {"ok": False, "why": "UNREADABLE", "edge": None,
                "plan_qty": None}
    if a_s < ZERO or risk < ZERO or q <= ZERO:
        return {"ok": False, "why": "UNREADABLE", "edge": None,
                "plan_qty": None}
    mid = mid_up if side == UP else ONE - mid_up
    edge = mid - px - a_s
    pos = {"YES": inv[UP][0], "NO": inv[DOWN][0]}
    cost = {"YES": inv[UP][1], "NO": inv[DOWN][1]}
    r = PO.buy_plan(pos, cost, "YES" if side == UP else "NO", px, q, edge,
                    {"risk": risk, "open_risk": ZERO, "keep": D("0.5"),
                     "hedge_max_cost": D("0.02"), "min_gain": ZERO})
    pq = r.get("qty")
    ok = bool(pq is not None and pq >= q and (r.get("dj") or ZERO) > ZERO)
    return {"ok": ok, "why": r.get("why"), "edge": str(edge),
            "plan_qty": None if pq is None else str(pq)}

def win_win_range(inv, side, price, fee_per_ct=ZERO):
    """Buying x of `side` at `price` (+ `fee_per_ct` a contract): the x
    that leave BOTH settlement outcomes > 0, and the max-min point.
    Returns {"xmin","xmax","xstar"} (Decimal) or None when no x works.

    side wins:  q_s - C + x (1 - k)      other wins: q_o - C - x k
    with C total cost held and k = price + fee. The two are equal at
    x = q_o - q_s, which maximises the worse one; it is clamped into the
    feasible range."""
    o = _other(side)
    qs, qo = inv[side][0], inv[o][0]
    c = inv[side][1] + inv[o][1]
    k = price + fee_per_ct
    if not (ZERO < k < ONE):
        return None
    xmin = max(ZERO, (c - qs) / (ONE - k))
    xmax = (qo - c) / k
    if xmax <= ZERO or xmin > xmax:
        return None
    xstar = min(max(qo - qs, xmin), xmax)
    return {"xmin": xmin, "xmax": xmax, "xstar": xstar}


#: the most resting buys the win-win check enumerates (2**8 fill states)
WW_MAX_RESTING = 8


def _ww_outcomes(inv, extra):
    """(UP wins, DOWN wins) P&L of `inv` plus the (side, px, qty) buys."""
    q = {UP: inv[UP][0], DOWN: inv[DOWN][0]}
    c = inv[UP][1] + inv[DOWN][1]
    for s_, px_, q_ in extra:
        q[s_] += q_
        c += px_ * q_
    return q[UP] - c, q[DOWN] - c


def win_win_quantity(inv, side, price, fee_per_ct, resting, max_qty, step):
    """The max-min WIN-WIN quantity of a new BUY of `side` at `price`,
    judged at EVERY fill state of our own resting buys (each filled or not;
    the outcomes are linear in each order's filled fraction, so the worst
    partial fill is one of these vertices). Both outcomes must be > 0 at
    every vertex, and never below what the position already guarantees
    when it is locked. Returns {"qty","worst_before","worst_after",
    "vertices"} or None."""
    rest = [(o["side"], o["price"], o["qty"]) for o in resting
            if o["side"] in SIDES]
    if len(rest) > WW_MAX_RESTING:
        #: FAIL CLOSED: past the supported count the vertex check is not
        #: run, so nothing may be sized at all (see payoff_quantity)
        return {"qty": None, "refused": "RESTING_COUNT_UNSUPPORTED"}
    subsets = [[r for j, r in enumerate(rest) if m >> j & 1]
               for m in range(1 << len(rest))]
    k = price + fee_per_ct

    def worst(x):
        return min(min(_ww_outcomes(inv, sub + [(side, k, x)]))
                   for sub in subsets)

    w0 = worst(ZERO)
    floor = w0 if w0 > ZERO else ZERO
    cands = {max_qty}
    for sub in subsets:
        up, dn = _ww_outcomes(inv, sub)
        mine, oth = (up, dn) if side == UP else (dn, up)
        if ONE - k > ZERO:
            cands.add(-mine / (ONE - k))
        if k > ZERO:
            cands.add(oth / k)
        cands.add((oth - mine))                 # equalisation point
    best = None
    for x0 in cands:
        for x in (x0 - step, x0, x0 + step):
            x = min(_floor_to(x, step), _floor_to(max_qty, step))
            if x <= ZERO:
                continue
            w = worst(x)
            if w <= ZERO or w < floor:
                continue
            if best is None or w > best[1] or (w == best[1] and x < best[0]):
                best = (x, w)
    if best is None:
        return None
    return {"qty": best[0], "worst_before": w0, "worst_after": best[1],
            "vertices": len(subsets)}


def _lock_protect(inv, rest, pend, want, params=None):
    """Once both outcomes are locked positive, keep only orders that cannot
    lower that floor at ANY fill state of everything that can still fill
    (kept orders, this step's places, pending cancels). Greedy: places
    first, then resting by age; an order is kept only if the floor holds
    with it. Returns {"floor","cancelled","withheld","pending_risk","_drop"}."""
    up, dn = _ww_outcomes(inv, [])
    f0 = min(up, dn)
    _tf = trajectory_floor(inv, rest, params) if params is not None else None
    out = {"floor": str(f0), "locked": f0 > ZERO, "cancelled": [],
           "withheld": [], "pending_risk": False, "_drop": []}
    if f0 <= ZERO:
        return out
    if _tf is not None:
        #: TRAJECTORY: the lock is a starting point; orders are held to
        #: the bounded trajectory floor instead of the locked floor
        out["trajectory_floor"] = str(_tf)
        f0 = _tf
    cx = {o["id"] for o in want if o.get("op") == "CANCEL"}
    #: cancels already sent (this step or earlier) can still fill
    must = [(o["side"], o["price"], o["qty"]) for o in pend] + \
        [(o["side"], o["price"], o["qty"]) for o in rest if o["id"] in cx]

    def worst(lst):
        if len(lst) > WW_MAX_RESTING:
            return None
        return min(min(_ww_outcomes(inv, [r for j, r in enumerate(lst)
                                          if m >> j & 1]))
                   for m in range(1 << len(lst)))
    w = worst(must)
    if w is None or w < f0:
        out["pending_risk"] = True
    kept = list(must)
    for o in [o for o in want if o.get("op", "PLACE") == "PLACE"
              and o.get("intent", "BUY") == "BUY"]:
        t = (o["side"], o["price"], o["qty"])
        w = worst(kept + [t])
        if w is not None and w >= f0:
            kept.append(t)
        else:
            out["_drop"].append(o)
            out["withheld"].append(str(o["side"]) + "@" + str(o["price"]))
    for o in sorted([o for o in rest if o["id"] not in cx],
                    key=lambda o: -o["age_s"]):
        t = (o["side"], o["price"], o["qty"])
        w = worst(kept + [t])
        if w is not None and w >= f0:
            kept.append(t)
        else:
            out["cancelled"].append(o["id"])
    return out


def _no_avg_down(inv, rest, pend, want, last_px, tol, step, min_qty):
    """NO AVERAGING DOWN (see `Params.straddle_no_avg_down_tol`).

    For each side with an anchor a (our last fill price on that side), an
    order priced below a - tol may only COMPLETE. The side's deficit (other
    side's qty minus this side's) is the budget, less everything on this
    side that can fill and is not judged here:

    - every order whose cancel is in flight (`pend`, a resting order marked
      `cancel_pending`, or one cancelled by this step's plan): it can still
      fill until the venue confirms, whatever its price;
    - every STRADDLE_RECOVERY order, resting or new: recovery is never
      trimmed, withheld or cancelled here, but what it can buy is counted;
    - every resting or new order priced at/above the threshold.

    Resting below-threshold orders are kept oldest-first while they fit the
    budget and cancelled otherwise -- and a cancelled one still consumes the
    budget this step, because it can fill until the cancel is confirmed;
    new ones are trimmed to the remaining budget on the quantity grid, or
    withheld below `min_qty`. So everything
    below the threshold that can fill, TOGETHER, never exceeds what the
    rest leaves of the deficit.

    FAIL CLOSED ON A MISSING ANCHOR: a side we hold (qty > 0) with no
    readable anchor is treated as anchored at 1, i.e. completion-only,
    never as unguarded. A side we do not hold has nothing to average down.

    Returns the report plus `_drop` (orders to remove) and `_trim`
    ((order, qty) pairs)."""
    out = {"on": True, "tol": str(tol), "anchor": {}, "threshold": {},
           "withheld": [], "trimmed": [], "cancelled": [],
           "_drop": [], "_trim": []}
    if not isinstance(last_px, dict):
        out["on"] = False
        out["why"] = "NO_ANCHORS"
        return out
    cx = {o["id"] for o in want if o.get("op") == "CANCEL"}
    new = [o for o in want if o.get("op", "PLACE") == "PLACE"
           and o.get("intent", "BUY") == "BUY"]

    def _flight(o):
        return o["id"] in cx or bool(o.get("cancel_pending"))

    def _rec(o):
        return o.get("reason") == RECOVERY_REASON

    for s in SIDES:
        a = _dec(last_px.get(s))
        if a is None or not a.is_finite() or a <= ZERO:
            if inv[s][0] <= ZERO:
                continue
            a = ONE
            out.setdefault("anchor_missing", []).append(s)
        thr = a - tol
        out["anchor"][s], out["threshold"][s] = str(a), str(thr)
        budget = inv[_other(s)][0] - inv[s][0]
        budget -= sum((o["qty"] for o in pend if o["side"] == s), ZERO)
        mine = [o for o in rest if o["side"] == s]
        budget -= sum((o["qty"] for o in mine
                       if _flight(o) or _rec(o) or o["price"] >= thr), ZERO)
        budget -= sum((o["qty"] for o in new if o["side"] == s
                       and (_rec(o) or o["price"] >= thr)), ZERO)
        for o in sorted([o for o in mine if not _flight(o) and not _rec(o)
                         and o["price"] < thr], key=lambda o: -o["age_s"]):
            #: a resting order that does not fit is cancelled, but its
            #: cancel is then IN FLIGHT: it can still fill until the venue
            #: confirms, so it consumes the budget this step either way.
            #: (Without this, a step that cancels an old leg and trims a
            #: new one could have both fill and extend.) The new orders
            #: get what is left, usually nothing until the cancel clears.
            if o["qty"] > budget:
                out["cancelled"].append(o["id"])
            budget -= o["qty"]
        for o in [o for o in new if o["side"] == s and not _rec(o)
                  and o["price"] < thr]:
            q = _floor_to(max(budget, ZERO), step)
            if q >= o["qty"]:
                budget -= o["qty"]
            elif q < min_qty:
                out["_drop"].append(o)
                out["withheld"].append("%s@%s" % (s, o["price"]))
            else:
                out["_trim"].append((o, q))
                out["trimmed"].append("%s@%s:%s->%s" % (s, o["price"],
                                                        o["qty"], q))
                budget -= q
    return out


def trajectory_floor(inv, resting, params):
    """The lowest worst-case settlement payoff trajectory sizing may reach,
    or None when trajectory accumulation is off.

    ONE DIP PER CYCLE. From a locked (or flat) inventory, worst >= 0, a new
    leg may take the worst outcome down by at most the configured dip.
    While it is below that, the floor is the CURRENT worst: only legs that
    hold or raise it (completion) are sized, so the allowance can never be
    re-spent to ratchet locked profit away. Hence the worst outcome is
    never below min(current lock, 0) - dip."""
    dip = _dec(getattr(params, "straddle_trajectory_dip_usd", ZERO)) or ZERO
    if dip <= ZERO:
        return None
    up, dn = _ww_outcomes(inv, [])
    w = min(up, dn)
    _m = _dec(getattr(params, "straddle_trajectory_lock_min_usd", ZERO))
    #: unreadable or negative threshold -> 0: protect every lock (the
    #: stricter reading), never "protect nothing"
    _m = _m if (_m is not None and _m.is_finite() and _m > ZERO) else ZERO
    if (w >= _m and getattr(params, "straddle_trajectory_lock_preserve",
                            False) is True
            and (inv[UP][0] > ZERO or inv[DOWN][0] > ZERO)):
        return w
    return w - dip if w >= ZERO else w


def trajectory_quantity(inv, side, price, fee_per_ct, partner_price, resting,
                        max_qty, step, params, partner_room=None,
                        pair_room=None):
    """The largest maker buy of `side` at `price` whose worst outcome at
    every fill state stays >= trajectory_floor, provided its pair with the
    partner side's live price costs <= the trajectory pair cap. Either leg
    may fill alone: the partner is NOT assumed to fill, only priced.
    Returns {"qty", ...} or {"qty": None, "why"}."""
    floor = trajectory_floor(inv, resting, params)
    if floor is None:
        return {"qty": None, "why": "TRAJECTORY_OFF"}
    cap = _dec(getattr(params, "straddle_trajectory_pair_cost", ZERO)) or ZERO
    if not (ZERO < cap < ONE):
        return {"qty": None, "why": "TRAJECTORY_PAIR_CAP_UNREADABLE"}
    k = price + fee_per_ct
    #: THE PARTNER IS PRICED, NEVER ASSUMED. Its planned maker price is
    #: the lower of its live rung and what keeps this pair at the cap; if
    #: that is not a quotable price the pair cannot be completed at all.
    plan = _floor_to(cap - k, D("0.01"))
    if partner_price is not None and partner_price > ZERO:
        plan = min(plan, partner_price)
    if plan < PRICE_MIN:
        return {"qty": None, "why": "TRAJECTORY_PAIR_COST_ABOVE_CAP",
                "pair_cost": str(k + PRICE_MIN)}
    partner_price = plan
    rest = [(o["side"], o["price"], o["qty"]) for o in resting
            if o["side"] in SIDES]
    if len(rest) > WW_MAX_RESTING:
        return {"qty": None, "why": "RESTING_COUNT_UNSUPPORTED"}
    subsets = [[r for j, r in enumerate(rest) if m >> j & 1]
               for m in range(1 << len(rest))]

    def worst(x):
        return min(min(_ww_outcomes(inv, sub + [(side, k, x)]))
                   for sub in subsets)
    if worst(ZERO) < floor:
        return {"qty": None, "why": "TRAJECTORY_FLOOR_ALREADY_SPENT"}
    up0, dn0 = _ww_outcomes(inv, [])
    if floor < min(up0, dn0):
        #: A DIP MUST BE COMPLETABLE. It is sized only as far as the
        #: partner side's own cap, and the room both legs share, can still
        #: pay for the completing leg at its planned price -- otherwise the
        #: caps, not the market, would strand the pair (seen in test:
        #: UP spent its last room while DOWN had $0.0017 left).
        if partner_room is None or pair_room is None:
            return {"qty": None, "why": "TRAJECTORY_PARTNER_ROOM_UNKNOWN"}
        max_qty = min(max_qty, max(partner_room, ZERO) / partner_price,
                      max(pair_room, ZERO) / (k + partner_price))
    #: worst(x) is a min of linear functions, so concave: the feasible
    #: quantities are one interval from 0. Bisect on the step grid.
    lo, hi = 0, int(_floor_to(max_qty, step) / step)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if worst(step * mid) >= floor:
            lo = mid
        else:
            hi = mid - 1
    if lo <= 0:
        return {"qty": None, "why": "TRAJECTORY_NO_ROOM_ABOVE_FLOOR"}
    x = step * lo
    pu, pd = _ww_outcomes(inv, [(side, k, x), (_other(side), partner_price, x)])
    return {"qty": x, "why": "TRAJECTORY_ADD", "floor": str(floor),
            "worst_after": str(worst(x)), "pair_cost": str(k + partner_price),
            "if_paired": [str(pu), str(pd)], "before": [str(up0), str(dn0)],
            "vertices": len(subsets)}


def payoff_quantity(side, price, inv, bid, ask, params, max_qty, taker=False,
                    resting=(), partner_price=None, partner_room=None,
                    pair_room=None):
    """The dynamic quantity of the next leg on `side` at `price`, or None.
    Returns {"qty", "why", ...}: WIN_WIN (both outcomes made > 0, max-min
    quantity), PAYOFF_ADD (payoff-module accumulation, locked profit fully
    protected), or qty None with the reason to hold."""
    step = params.qty_step if hasattr(params, "qty_step") else D("0.01")
    step = _dec(step) or D("0.01")
    mq = _dec(max_qty) or ZERO
    if mq <= ZERO:
        return {"qty": None, "why": "NO_ROOM"}
    fee = (params.taker_fee_coef * price * (ONE - price)) if taker else ZERO

    def fl(x):
        return (x / step).to_integral_value(rounding=ROUND_FLOOR) * step

    ww = win_win_quantity(inv, side, price, fee, resting, mq, step)
    if ww is not None and ww.get("refused"):
        #: no fallback to accumulation: refuse outright
        return {"qty": None, "why": ww["refused"]}
    if ww is not None:
        return {"qty": ww["qty"], "why": "WIN_WIN",
                "worst_before": str(ww["worst_before"]),
                "worst_after": str(ww["worst_after"]),
                "vertices": ww["vertices"], "fee_per_ct": str(fee)}
    _traj_why = None
    if trajectory_floor(inv, resting, params) is not None and not taker:
        #: TRAJECTORY replaces the mid-edge test for paired maker adds:
        #: its economics are the pair cap, not a distance from mid
        tq = trajectory_quantity(inv, side, price, fee, partner_price,
                                 resting, mq, step, params,
                                 partner_room=partner_room,
                                 pair_room=pair_room)
        if tq.get("qty") is not None:
            return dict(tq, qty=tq["qty"])
        if tq.get("why") == "RESTING_COUNT_UNSUPPORTED":
            return {"qty": None, "why": tq["why"]}
        #: OBSERVABILITY ONLY. When trajectory declines, the decision
        #: falls through to the mid-edge test below and only ITS reason
        #: (almost always negative_edge_not_a_hedge) used to be logged, so
        #: 261 live refusals on 2026-12-04 could not be attributed to the
        #: trajectory floor, the pair cap or the partner's room. The
        #: trajectory's own reason now rides along; nothing it returns
        #: changes the quantity or the decision.
        _traj_why = tq.get("why")
    mid_up = (bid + ask) / 2
    mid = mid_up if side == UP else ONE - mid_up
    edge = mid - price - _dec(params.straddle_payoff_as)
    pos = {"YES": inv[UP][0], "NO": inv[DOWN][0]}
    cost = {"YES": inv[UP][1], "NO": inv[DOWN][1]}
    #: SAFETY (#251 19:22Z): only SAME-side resting bids go `ahead`
    #: (charged as concentration). An opposite-side resting bid is never
    #: owned inventory: counting it made a negative-edge add look like a
    #: hedge that "locks both outcomes" (DOWN 0.02 resting -> a full UP
    #: clip). It stays in the worst case via the loss/exposure caps.
    _ahead = [("YES" if o["side"] == UP else "NO", o["price"], o["qty"])
              for o in resting if o["side"] == side]
    r = PO.buy_plan(pos, cost, "YES" if side == UP else "NO", price, mq, edge,
                    {"risk": _dec(params.straddle_payoff_risk), "open_risk": ZERO,
                     "keep": ONE, "hedge_max_cost": D("0.02"), "min_gain": ZERO},
                    step=step, ahead=_ahead)
    q = r.get("qty")
    if q is not None and q > ZERO and (r.get("dj") or ZERO) > ZERO:
        out = {"qty": fl(q), "why": "PAYOFF_ADD", "plan": r.get("why")}
    else:
        out = {"qty": None, "why": "HOLD:%s" % (r.get("why"),)}
    if _traj_why is not None:
        out["trajectory_why"] = _traj_why
    return out


def _book_rung(side, bid, ask, params, tick):
    """This side's book-relative maker price, or None if it cannot be made.

    Built from OUR OWN side's bid so it rests rather than crosses: UP's
    bid is the book's bid, DOWN's is one minus the book's offer. Joining
    means resting AT that bid, behind whatever is already queued there;
    `straddle_join_ticks` improves on it instead, buying queue priority
    at a worse price.

    Returns None when the result is off-grid, outside (0, 1), or would
    reach our own side's offer -- a maker order that would cross is not a
    maker order, and this mode never crosses.
    """
    own_bid = bid if side == UP else ONE - ask
    own_ask = ask if side == UP else ONE - bid
    n = int(params.straddle_join_ticks or 0)
    if n < 0:
        return None
    below = int(getattr(params, "straddle_below_ticks", 0) or 0)
    if below < 0 or (below and n):
        #: improving AND resting below the bid at once is a contradiction
        return None
    px = _floor_to(own_bid + n * tick - below * tick, tick)
    if not (PRICE_MIN <= px <= PRICE_MAX) or px <= ZERO:
        return None
    if px >= own_ask:
        #: it would initiate rather than rest
        return None
    return px


def _open_offset_ticks(params) -> int:
    """`Params.straddle_open_offset_ticks` as 0..3; anything else is 0."""
    k = getattr(params, "straddle_open_offset_ticks", 0)
    if isinstance(k, bool) or not isinstance(k, int) or not 0 <= k <= 3:
        return 0
    return k


def _open_offset_rung(side, rung, bid, ask, k, tick):
    """An OPENING leg's price: k ticks below this side's own bid, and never
    above `rung` (the price it replaces). None stays None: an opening leg
    the book could not make is not made deeper either."""
    if rung is None or k <= 0:
        return rung
    own_bid = bid if side == UP else ONE - ask
    px = _floor_to(own_bid - k * tick, tick)
    if px > rung:
        px = rung
    if not (PRICE_MIN <= px <= PRICE_MAX) or px <= ZERO:
        return None
    return px


def _rank_inventory(*, inv, rest, deficient, deficit, bid, ask, age,
                    ceiling, params, tick, room, t):
    """ONE comparison over every executable alternative, via the existing
    `l5_inventory_decision.rank`.

    Returns `(chosen, record)`. `chosen` is one of HOLD,
    MAKER_COMPLETE, TAKER_COMPLETE, TAKER_PARTIAL -- or HOLD whenever the
    module could not price the question, because "we could not tell" is
    not a reason to act.

    THE RECORD CLASSIFIES THE CHOICE. `rank` ranks on expected WORST-case
    after, so a chosen action can be risk-reducing and still EV-negative:
    it removes the bad tail and pays expected value for the privilege.
    `ev_class` says which it is -- POSITIVE_EV or
    RISK_REDUCING_EV_NEGATIVE -- so a loss-realizing risk reduction can
    never be reported as a profitable completion.
    """
    out = {"on": True, "chosen": None, "ev_class": None,
           "ev_giveup_usd": None, "reason": None, "considered": [],
           "ok": False}
    try:
        from src import l5_inventory_decision as ID
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "HOLD", dict(out, reason="RANKER_UNAVAILABLE")

    def _px(side):
        q, c = inv[side]
        return (c / q) if q > 0 else ZERO

    #: the deficient side's own offer, one level, as a single rung. UP's
    #: offer is the book's; DOWN's is one minus the book's bid.
    own_ask = ask if deficient == UP else ONE - bid
    rungs = ((own_ask, deficit),) if (own_ask is not None
                                      and ZERO < own_ask < ONE) else None
    try:
        rec = ID.rank(
            up_qty=inv[UP][0], dn_qty=inv[DOWN][0],
            up_cost_px=_px(UP), dn_cost_px=_px(DOWN),
            deficient_side=deficient, deficit=deficit,
            min_qty=_dec(params.min_qty), tick=tick,
            taker_rungs=rungs, taker_own_px=ceiling,
            #: THE RESTING COMPLETION, priced at the same budget ceiling
            #: the patient path uses. Its fill rate is NOT supplied,
            #: because it has not been measured at these prices -- `rank`
            #: then reports MAKER_COMPLETE unavailable with
            #: MAKER_FILL_RATE_UNKNOWN rather than inventing one.
            maker_own_px=ceiling, maker_fill_rate=None,
            seconds_to_settlement=(_dec(params.window_s) - _dec(str(t))
                                   if t is not None else None),
            up_mid_wire=((bid + ask) / 2),
            cash_headroom=room,
            worst_case_ceiling=_dec(params.straddle_max_unmatched_usd),
            max_ev_giveup_usd=params.max_completion_ev_giveup_usd,
            book_age_s=age, max_book_age_s=_dec(str(params.stale_book_s)))
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return "HOLD", dict(out, reason="RANKER_RAISED:%s"
                            % type(exc).__name__)

    chosen = str(rec.get("chosen") or "HOLD")
    #: `rank` reports its priced routes under `alternatives`. Reading
    #: `considered` alone returned [] on every call -- the wrapper was
    #: reporting an empty comparison while a real one had happened, and
    #: it nearly cost me the diagnosis above. Prefer the real key and
    #: keep the old one as a fallback.
    _alts = list(rec.get("alternatives") or rec.get("considered") or [])
    #: WAS THERE ANYTHING TO COMPARE AGAINST? Only an AVAILABLE non-HOLD
    #: route makes a HOLD a choice rather than the absence of one.
    _priceable = [a for a in _alts
                  if str(a.get("alternative") or "") != "HOLD"
                  and bool(a.get("available"))]
    out.update(ok=bool(rec.get("ok")), chosen=chosen,
               reason=rec.get("reason"),
               considered=_alts,
               priceable_alternatives=len(_priceable),
               priceable_names=[str(a.get("alternative")) for a in _priceable],
               #: the distinction the controller acts on
               hold_is_vacuous=bool(chosen == "HOLD" and not _priceable),
               book_refused=rec.get("book_refused"),
               why_hold=rec.get("why_hold"))
    for alt in (rec.get("alternatives") or []):
        if alt.get("alternative") == chosen:
            g = alt.get("ev_giveup_usd")
            out["ev_giveup_usd"] = g
            if g is None:
                out["ev_class"] = "EV_UNKNOWN"
            else:
                out["ev_class"] = ("RISK_REDUCING_EV_NEGATIVE"
                                   if _dec(g) is not None and _dec(g) > ZERO
                                   else "POSITIVE_EV")
            break
    return chosen, out


def _crossing_admitted(order, params):
    """May this PLACE leave the controller? A post-only order always may.
    A crossing order needs `taker_allowed`, or -- under the completion-only
    grant -- must be a STRADDLE_COMPLETION BUY, or -- only with recovery
    mode MAKER_THEN_TAKER -- a STRADDLE_RECOVERY BUY. Nothing else
    crosses. (The executor gates a recovery cross again on its own.)"""
    if order.get("post_only") is True:
        return True
    if params.taker_allowed:
        return True
    if (getattr(params, "straddle_recovery_mode", RECOVERY_OFF)
            == RECOVERY_MAKER_THEN_TAKER
            and order.get("reason") == RECOVERY_REASON
            and order.get("intent") == "BUY"):
        return True
    return bool(params.taker_completion_only
                and order.get("reason") == "STRADDLE_COMPLETION"
                and order.get("intent") == "BUY")


def _completion_cross(*, ceiling, ask, held_avg, pair_target, params, tick):
    """Should a chosen completion LIFT the offer instead of resting at the
    pair-cost ceiling?

    One side, one size, fees included: this is a DOMINANCE test, not a
    forecast. Crossing is permitted only when the all-in cost of buying
    the offer outright is STRICTLY cheaper than the ceiling the completion
    would otherwise rest at -- and only when the resulting pair, fees
    included, is still inside its budget. It needs no settlement
    probability and invents none.

    Returns a record whose `cross` is False unless every condition held,
    with `why` naming the condition that refused. `limit_dec` is the
    crossing limit as a Decimal for the caller to price the order at;
    every other number is a string, for the step report.

    THE FEE IS TAKEN AT ITS WORST POINT over the whole range the order
    could fill in, not at the limit. `theta*p*(1-p)` peaks at p=0.50, so
    for a completion priced well above the half the fee RISES as the fill
    price falls, and charging it at the limit alone would understate the
    cost of the cheaper fill this path exists to get.
    """
    out = {"cross": False, "why": "CROSS_DISABLED", "ask": None,
           "limit": None, "limit_dec": None, "fee_per_share": None,
           "saving_per_share": None}
    if not params.completion_cross_enabled:
        return out
    #: BOTH SWITCHES, CHECKED HERE. `done()` refuses any non-post-only
    #: order without `taker_allowed` as a last line of defence, but a
    #: refusal there discards the whole decision; refusing here keeps the
    #: resting completion and says why it was kept.
    if not (params.taker_allowed or params.taker_completion_only):
        out["why"] = "TAKER_NOT_ALLOWED"
        return out
    a = _dec(ask)
    if a is None or a <= ZERO or a >= ONE:
        out["why"] = "NO_OFFER"
        return out
    out["ask"] = str(a)
    ticks = int(params.completion_cross_slippage_ticks or 0)
    if ticks < 0:
        out["why"] = "SLIPPAGE_NEGATIVE"
        return out
    #: THE CEILING CAPS THE LIMIT, so slippage can never widen the pair
    #: past its budget however many ticks were asked for.
    limit = _floor_to(min(ceiling, a + ticks * tick), tick)
    out["limit"] = str(limit)
    if limit < a:
        #: The offer is dearer than the whole completion budget. Resting
        #: at the ceiling is the only thing left, which is what happens.
        out["why"] = "OFFER_ABOVE_CEILING"
        return out
    if not (PRICE_MIN <= limit <= PRICE_MAX) or limit <= ZERO:
        out["why"] = "LIMIT_OUT_OF_RANGE"
        return out
    pts = [a, limit]
    if a <= HALF <= limit:
        pts.append(HALF)
    fee = max(params.taker_fee_coef * q * (ONE - q) for q in pts)
    out["fee_per_share"] = str(fee)
    allin = limit + fee
    saving = ceiling - allin
    out["saving_per_share"] = str(saving)
    margin = _dec(params.completion_cross_min_margin) or ZERO
    if saving <= ZERO or saving < margin:
        #: Paying the spread buys nothing here: resting at the ceiling is
        #: at least as cheap all-in, so the patient order keeps its place.
        out["why"] = "NO_MARGIN_OVER_RESTING"
        return out
    if held_avg + allin > pair_target:
        #: The pair-cost gate above priced the RESTING completion. The
        #: crossing one is re-checked on its own all-in cost so a fee can
        #: never carry the pair past the target it was admitted under.
        out["why"] = "PAIR_ABOVE_TARGET_ALL_IN"
        return out
    out.update(cross=True, why=None, limit_dec=limit)
    return out


# ------------------------------------------------------- loss recovery

def _read_recovery_history(history: Any) -> Optional[Dict[str, Any]]:
    """This window's recovery orders so far, from the executor's ledger.
    None when absent or unreadable: then no recovery is attempted."""
    if not isinstance(history, dict):
        return None
    try:
        out = {"maker_sent": int(history.get("maker_sent", 0)),
               "taker_sent": int(history.get("taker_sent", 0)),
               "filled_qty": _dec(history.get("filled_qty", "0")),
               "filled_usd": _dec(history.get("filled_usd", "0")),
               "first_age_s": _num(history.get("first_age_s"))}
    except (TypeError, ValueError):
        return None
    if out["maker_sent"] < 0 or out["taker_sent"] < 0 \
            or out["filled_qty"] is None or out["filled_usd"] is None \
            or out["filled_qty"] < 0 or out["filled_usd"] < 0:
        return None
    if (out["maker_sent"] or out["taker_sent"]) \
            and out["first_age_s"] is None:
        return None
    #: the campaign's recovery record. Required: without it neither
    #: campaign guard can be judged, so nothing new is attempted.
    camp = history.get("campaign")
    if not isinstance(camp, dict):
        return None
    try:
        c = {"episodes": int(camp.get("episodes", 0)),
             "locked_loss_usd": _dec(camp.get("locked_loss_usd")),
             "expected_cost_usd": _dec(camp.get("expected_cost_usd"))}
    except (TypeError, ValueError):
        return None
    if c["episodes"] < 0 or c["locked_loss_usd"] is None \
            or c["expected_cost_usd"] is None:
        return None
    out["campaign"] = c
    return out


def recovery_side_cap(params, t) -> Decimal:
    """The straddle side cap in force at `t`, paced exactly as the
    straddle branch paces it. Zero means no side cap is configured."""
    cap = _dec(params.straddle_max_side_usd) or ZERO
    if params.straddle_pace_side_cap and cap > ZERO:
        try:
            hz = float(params.no_new_entry_after_s)
            fr = min(1.0, max(float(t), 0.0) / hz) if hz > 0 else 1.0
        except (TypeError, ValueError):
            fr = 0.0
        paced = cap * D(str(round(fr, 6)))
        cap = min(cap, max(paced, _dec(params.clip_usd) or ZERO))
    return cap


def _recovery_pair_cap(params) -> Decimal:
    """The pair cap a non-exempt recovery buy is held to: the completion
    pair cap when set, else the trajectory pair cost (0.96 live)."""
    for v in (params.straddle_max_completed_pair_cost,
              params.straddle_trajectory_pair_cost):
        c = _dec(v) or ZERO
        if ZERO < c < ONE:
            return c
    return ZERO


def recovery_plan(*, inv, resting, want, bid, ask, book, t, params,
                  history, caps):
    """ONE BOUNDED WHOLE-POSITION RECOVERY per window, or nothing.

    Pure: reads the step's inventory (fees in cost), EVERY order that can
    still fill (`resting` includes cancel-pending and UNCERTAIN orders;
    `want` is this step's other orders), the book, the clock, this
    window's recovery history and the live caps. Returns
    {"action", "why", "orders", "drop_side", ...}; the caller appends
    `orders` and removes this step's other PLACEs on `drop_side`.

    TRIGGER (frozen): t < stop, inventory held, and the whole-position
    mark at mid -- mid*payoff_up + (1-mid)*payoff_down -- <= trigger.

    SIDE: the side whose settlement outcome is LOWER, i.e. the light side.
    Never the favourite as such and never the side already held, so it
    cannot chase or average down.

    QUANTITY: the buy that maximises the worst settlement outcome across
    every fill state of every other order that can still fill (outcomes
    are linear in each fill fraction, so the vertices suffice), given
    that the recovery itself fills. Bounded by: the per-window recovery
    budget less what earlier recovery orders filled; the unmatched
    deficit net of everything working on that side (so it never
    equalises past flat or double-counts a resting hedge); the paced side
    cap; the exposure cap; and, for a cross, the depth haircut. It must
    strictly raise that worst case, or nothing is sent.

    EXECUTION: maker at the side's own bid first (fee 0, EV-accretive at
    mid). Only in MAKER_THEN_TAKER, only after the maker has had its
    wait, only with recovery budget left over from what the maker filled,
    only while the trigger still holds, and only once per window, may it
    cross -- classified
    LOSS_REDUCTION when its expected value at mid is negative, and
    refused when that expected cost exceeds `taker_cost_ratio` of the
    worst-case improvement.

    ONE EPISODE: at most one maker and one taker recovery order per
    window. Nothing here relaxes a cap; the pair cap still binds unless
    `straddle_recovery_pair_cap_exempt` is set."""
    mode = params.straddle_recovery_mode
    out = {"mode": mode, "action": "NONE", "why": None, "orders": [],
           "drop_side": None, "class": None}

    def done(why, **kw):
        out.update(kw, why=why)
        return out

    h = _read_recovery_history(history)
    if h is None:
        return done("HISTORY_UNREADABLE")
    out["history"] = {k: (str(v) if isinstance(v, Decimal) else
                          {kk: (str(vv) if isinstance(vv, Decimal) else vv)
                           for kk, vv in v.items()} if isinstance(v, dict)
                          else v)
                      for k, v in h.items()}
    mid = (bid + ask) / 2
    pu, pdn = _ww_outcomes(inv, [])
    mark = mid * pu + (ONE - mid) * pdn
    trig = _dec(params.straddle_recovery_mark_trigger)
    stop = float(params.straddle_recovery_stop_s)
    wait = float(params.straddle_recovery_maker_wait_s)
    held = inv[UP][0] + inv[DOWN][0] > ZERO
    triggered = bool(held and t < stop and mark <= trig)
    hs = None if pu == pdn else (UP if pu < pdn else DOWN)
    out.update(mark=str(mark), mid=str(mid), outcomes=[str(pu), str(pdn)],
               triggered=triggered, hedge_side=hs, t=t)

    mine = [o for o in resting if o.get("reason") == RECOVERY_REASON]
    others = [o for o in resting if o.get("reason") != RECOVERY_REASON]
    places = [o for o in want if o.get("op") == "PLACE"]
    cancelled = {o.get("id") for o in want if o.get("op") == "CANCEL"}

    def could(excl_side=None):
        """(side, price, qty) of every OTHER order that can still fill:
        resting (cancel-pending and uncertain included -- a cancel in
        flight can still fill) and this step's places off `excl_side`."""
        c = [(o["side"], o["price"], o["qty"]) for o in others
             if o["side"] in SIDES]
        c += [(o["side"], o["price"], o["qty"]) for o in places
              if o["side"] in SIDES and o["side"] != excl_side]
        return c

    def worst_fn(cf):
        subs = [[r for j, r in enumerate(cf) if m >> j & 1]
                for m in range(1 << len(cf))]

        def w(extra):
            return min(min(_ww_outcomes(inv, s + extra)) for s in subs)
        return w

    # ---- a recovery order already working or being cancelled
    if [o for o in mine if o.get("cancel_pending")]:
        return done("RECOVERY_CANCEL_PENDING", action="WAIT",
                    drop_side=mine[0]["side"])
    if mine:
        if len(mine) > 1:
            return done("MULTIPLE_RECOVERY_ORDERS", action="CANCEL",
                        orders=[{"op": "CANCEL", "id": o["id"]}
                                for o in mine if o["id"] not in cancelled],
                        drop_side=mine[0]["side"])
        o = mine[0]
        cf = could(excl_side=o["side"])
        if len(cf) > WW_MAX_RESTING:
            return done("RESTING_COUNT_UNSUPPORTED", action="CANCEL",
                        orders=[{"op": "CANCEL", "id": o["id"]}],
                        drop_side=o["side"])
        w = worst_fn(cf)
        keep_why = None
        if t >= stop:
            keep_why = "RECOVERY_HORIZON_PASSED"
        elif float(o.get("age_s") or 0) >= wait:
            keep_why = "RECOVERY_WAIT_EXPIRED"
        elif o["side"] != hs or not (
                w([(o["side"], o["price"], o["qty"])]) > w([])):
            keep_why = "NO_LONGER_IMPROVES"
        if keep_why and o["id"] not in cancelled:
            return done(keep_why, action="CANCEL",
                        orders=[{"op": "CANCEL", "id": o["id"]}],
                        drop_side=o["side"])
        return done("RECOVERY_WORKING", action="WORKING",
                    drop_side=o["side"])

    # ---- episode bookkeeping: one maker, then at most one taker
    if mode not in (RECOVERY_MAKER, RECOVERY_MAKER_THEN_TAKER):
        return done("MODE_UNREADABLE")
    #: CAMPAIGN GUARD (1): no new recovery once its net locked loss in
    #: this campaign reaches the limit. Working orders above are still
    #: managed (withdrawn) normally; nothing new is added.
    camp = h["campaign"]
    if camp["locked_loss_usd"] >= (
            _dec(params.straddle_recovery_campaign_max_locked_loss_usd)
            or ZERO):
        return done("CAMPAIGN_LOCKED_LOSS_LIMIT")
    if h["taker_sent"] > 0:
        return done("EPISODE_DONE")
    if h["maker_sent"] > 0:
        if mode != RECOVERY_MAKER_THEN_TAKER:
            return done("EPISODE_DONE")
        if h["first_age_s"] < wait:
            return done("MAKER_WAIT")
        #: CAMPAIGN GUARD (2): no new taker once the campaign's expected
        #: recovery trading cost reaches the limit
        if camp["expected_cost_usd"] >= (
                _dec(params.straddle_recovery_campaign_max_expected_cost_usd)
                or ZERO):
            return done("CAMPAIGN_EXPECTED_COST_LIMIT")
        kind = "TAKER"
    else:
        kind = "MAKER"
    if not triggered:
        return done("NOT_TRIGGERED" if held else "NO_INVENTORY")
    if hs is None:
        return done("BALANCED")
    if any(o.get("reason") == "STRADDLE_COMPLETION" for o in places):
        #: a pair completion in flight is cheaper than any recovery
        return done("COMPLETION_IN_FLIGHT")
    out["kind"] = kind

    # ---- price
    if kind == "MAKER":
        px = bid if hs == UP else ONE - ask
        fee = ZERO
    else:
        px = ask if hs == UP else ONE - bid
        coef = max(_dec(params.straddle_recovery_fee_coef) or ZERO,
                   _dec(params.taker_fee_coef) or ZERO)
        fee = coef * px * (ONE - px)
    if not (PRICE_MIN <= px <= PRICE_MAX):
        return done("PRICE_OFF_GRID")
    k = px + fee
    hv = _other(hs)
    out.update(price=str(px), fee_per_share=str(fee))
    if not params.straddle_recovery_pair_cap_exempt:
        pc = _recovery_pair_cap(params)
        if pc > ZERO and inv[hv][0] > ZERO:
            limit = pc - inv[hv][1] / inv[hv][0]
            out["pair_cap_price"] = str(limit)
            if k > limit:
                return done("PAIR_CAP")

    #: a cancel in flight: the executor sends no PLACE until it clears.
    #: Judged LAST (below): the side is held only when a recovery order
    #: would actually follow, so a recovery that cannot proceed never
    #: holds back the core's own orders.
    in_flight = any(o.get("cancel_pending") for o in others)
    #: a CHEAPER order resting on the hedge side is superseded by the
    #: recovery: it is sized as if withdrawn and, only if a recovery order
    #: results, withdrawn this step and replaced next step. Otherwise it
    #: stays and is counted like every other order that can fill. An
    #: order whose cancel is already in flight is never treated as
    #: withdrawn: it can still fill, so it stays counted.
    stale = [o for o in others if o["side"] == hs
             and o["id"] not in cancelled and o["price"] < px
             and not o.get("cancel_pending")]
    stale_ids = {o["id"] for o in stale}
    others = [o for o in others if o["id"] not in stale_ids]
    cf = could(excl_side=hs)
    if len(cf) > WW_MAX_RESTING:
        return done("RESTING_COUNT_UNSUPPORTED")
    w = worst_fn(cf)
    w0 = w([])

    # ---- the bounds; each is recorded so the binding one is visible
    step = D("0.01")
    min_qty = _dec(params.min_qty) or step
    working_hs = sum((q for s_, _, q in cf if s_ == hs), ZERO)
    bounds = {"deficit": inv[hv][0] - inv[hs][0] - working_hs}
    budget = (_dec(params.straddle_recovery_max_usd) or ZERO) - h["filled_usd"]
    bounds["budget"] = budget / px
    side_cap = caps.get("side_cap") or ZERO
    if side_cap > ZERO:
        bounds["side_cap"] = (side_cap - _side_committed_usd(
            hs, inv, [o for o in others if o["side"] in SIDES])
            - sum((o["price"] * o["qty"] for o in places
                   if o["side"] == hs), ZERO)) / px
    exp_now = (inv[UP][1] + inv[DOWN][1]
               + sum((o["price"] * o["qty"] for o in others), ZERO)
               + sum((o["price"] * o["qty"] for o in places
                      if o["side"] != hs), ZERO))
    bounds["exposure_cap"] = ((caps.get("cap") or ZERO) - exp_now) / px
    if kind == "TAKER":
        shares = _dec((book or {}).get("ask_shares" if hs == UP
                                       else "bid_shares"))
        if shares is None or shares <= ZERO:
            return done("DEPTH_UNREADABLE")
        bounds["depth"] = shares * (
            _dec(params.straddle_recovery_depth_haircut) or ZERO)
    qmax = _floor_to(min(bounds.values()), step)
    out["bounds"] = {kk: str(v) for kk, v in bounds.items()}
    if qmax < min_qty:
        return done("NO_ROOM:%s" % min(bounds, key=lambda kk: bounds[kk]))

    # ---- max-min quantity: worst(x) is concave, so stop once it falls
    best, x = None, min_qty
    while x <= qmax:
        v = w([(hs, k, x)])
        if best is None or v > best[1]:
            best = (x, v)
        elif v < best[1]:
            break
        x += step
    if best is None or not (best[1] > w0):
        return done("NO_IMPROVEMENT", worst_before=str(w0))
    q, w1 = best
    #: the existing limits, re-checked at the chosen size
    unm_cap, wl_cap = caps.get("unm_cap") or ZERO, caps.get("wl_cap") or ZERO
    oth = [o for o in others if o["side"] in SIDES]
    u0 = _prospective_unmatched_usd(hs, px, ZERO, inv, oth)
    u1 = _prospective_unmatched_usd(hs, px, q, inv, oth)
    if unm_cap > ZERO and u1 > max(unm_cap, u0):
        return done("UNMATCHED_CEILING")
    l0 = worst_case_loss_usd(inv, cf)
    l1 = worst_case_loss_usd(inv, cf + [(hs, k, q)])
    if wl_cap > ZERO and l1 > max(wl_cap, l0):
        return done("WINDOW_LOSS_CEILING")
    mid_hs = mid if hs == UP else ONE - mid
    d_ev = q * (mid_hs - k)
    d_worst = w1 - w0
    cls = EV_ACCRETIVE if d_ev >= ZERO else LOSS_REDUCTION
    out.update(qty=str(q), worst_before=str(w0), worst_after=str(w1),
               d_worst=str(d_worst), d_ev_mid=str(d_ev), **{"class": cls})
    if kind == "MAKER" and cls != EV_ACCRETIVE:
        return done("MAKER_NOT_EV_ACCRETIVE")
    if kind == "TAKER":
        ratio = _dec(params.straddle_recovery_taker_cost_ratio) or ZERO
        if -d_ev > ratio * d_worst:
            return done("TAKER_COST_RATIO")
    if in_flight:
        return done("CANCEL_IN_FLIGHT", action="WAIT", drop_side=hs)
    if stale:
        return done("SUPERSEDING_HEDGE_SIDE_ORDERS", action="CANCEL",
                    orders=[{"op": "CANCEL", "id": o["id"]} for o in stale],
                    drop_side=hs)
    order = _place(hs, px, q, RECOVERY_REASON, post_only=(kind == "MAKER"))
    #: PER-ORDER ATTRIBUTION, carried onto the durable ledger row so that
    #: maker and taker recovery are accounted separately at settlement,
    #: with expected cost (d_ev_mid) recorded independently of worst-case
    #: improvement (d_worst).
    order["recovery"] = {
        "kind": kind, "class": cls, "mid": str(mid_hs), "price": str(px),
        "fee_per_share": str(fee), "qty": str(q),
        "d_ev_mid": str(d_ev), "d_worst": str(d_worst),
        "worst_before": str(w0), "worst_after": str(w1)}
    return done("RECOVERY_" + kind, action="PLACE_" + kind, orders=[order],
                drop_side=hs)


WINWIN_ENV = "L5_BTC5M_WINWIN_DECIDE"
WINWIN_SELECTIVE_COMPLETION_ENV = "L5_BTC5M_WINWIN_SELECTIVE_COMPLETION"
WINWIN_FAIR_BAND_ENV = "L5_BTC5M_WINWIN_FAIR_BAND"
#: PROPOSER, REPORT ONLY (owner #251 7496344743; default off, needs
#: L5_BTC5M_WINWIN_DECIDE=ON). The controller has no stand-alone per-order
#: gate that could re-admit a RAISED price, so the proposal is recorded in
#: evaluation["winwin_propose"] and never changes an order.
WINWIN_PROPOSE_ENV = "L5_BTC5M_WINWIN_PROPOSE"


def winwin_on() -> bool:
    """WIN-WIN DECISION STEP (owner #251, 2026-12-07). True only for the
    exact spelling "ON"; unset (default) leaves every decision unchanged."""
    return os.environ.get(WINWIN_ENV) == "ON"


def decide(*, book, t_in_window_s, inventory, resting, params=Params(),
           p_up=None, p_source=None, p_age_s=None,
           loss_room_usd=None, recovery_history=None,
           last_fill_px=None, accumulation=None) -> Dict[str, Any]:
    """`_decide_sized`, then -- only with L5_BTC5M_HYBRID_EXEC=A|B|C -- the
    hybrid execution layer (src/l5_btc5m_hybrid_exec.py). Flag off:
    byte-identical to before."""
    res = _decide_sized(book=book, t_in_window_s=t_in_window_s,
                        inventory=inventory, resting=resting, params=params,
                        p_up=p_up, p_source=p_source, p_age_s=p_age_s,
                        loss_room_usd=loss_room_usd,
                        recovery_history=recovery_history,
                        last_fill_px=last_fill_px, accumulation=accumulation)
    from src import l5_btc5m_hybrid_exec as HX
    if HX.mode() == "OFF" or res.get("action") == DISABLED:
        pass
    else:
        try:
            from src import l5_btc5m_dynamic_sizing as DS
            res = HX.apply(res, book=book, inventory=inventory,
                           resting=resting, p_up=p_up,
                           loss_room_usd=loss_room_usd, params=params,
                           taker_cfg=DS.taker_config(params))
        except Exception as exc:                               # noqa: BLE001
            res = HX._fail(res, "HYBRID_ERROR:%s" % type(exc).__name__)  # noqa: SLF001
    if not getattr(params, "adaptive_completion", False) \
            or res.get("action") == DISABLED:
        return res
    from src import l5_btc5m_adaptive_completion as AC
    try:
        return AC.apply(res, book=book, t_in_window_s=t_in_window_s,
                        inventory=inventory, resting=resting, p_up=p_up,
                        loss_room_usd=loss_room_usd, params=params)
    except Exception as exc:                                   # noqa: BLE001
        #: fail to arm A: the core decision, unchanged, plus the error
        out = dict(res)
        out["adaptive_completion"] = {"on": True, "action": "NONE",
                                      "why": "AC_ERROR:%s"
                                      % type(exc).__name__}
        return out


def _decide_sized(*, book, t_in_window_s, inventory, resting, params=Params(),
                  p_up=None, p_source=None, p_age_s=None,
                  loss_room_usd=None, recovery_history=None,
                  last_fill_px=None, accumulation=None) -> Dict[str, Any]:
    """`_decide_fixed`, then -- only with L5_BTC5M_DYNAMIC_SIZING=ON -- the
    bidirectional dynamic sizing layer (src/l5_btc5m_dynamic_sizing.py) over
    every PLACE it constructed. Flag off: byte-identical to before."""
    res = _decide_fixed(book=book, t_in_window_s=t_in_window_s,
                        inventory=inventory, resting=resting, params=params,
                        p_up=p_up, p_source=p_source, p_age_s=p_age_s,
                        loss_room_usd=loss_room_usd,
                        recovery_history=recovery_history,
                        last_fill_px=last_fill_px, accumulation=accumulation)
    from src import l5_btc5m_dynamic_sizing as DS
    m = DS.mode()
    if m == "OFF" or res.get("action") == DISABLED:
        return res
    if m == "INVALID":
        return DS.fail_closed(res, "FLAG_INVALID")
    #: CORRECTED SIZER (offline candidate): only with a second explicit
    #: switch; unset keeps `DS.apply` exactly as before.
    sm = DS.model()
    if sm == "INVALID":
        return DS.fail_closed(res, "SIZING_MODEL_INVALID")
    if sm == "CORRECTED":
        try:
            return DS.apply_corrected(
                res, book=book, t_in_window_s=t_in_window_s,
                inventory=inventory, resting=resting, p_up=p_up,
                p_age_s=p_age_s, loss_room_usd=loss_room_usd,
                min_qty=params.min_qty)
        except Exception as exc:                               # noqa: BLE001
            return DS.fail_closed(res, "SIZING_ERROR:%s" % type(exc).__name__)
    try:
        return DS.apply(res, book=book, t_in_window_s=t_in_window_s,
                        inventory=inventory, resting=resting, p_up=p_up,
                        p_age_s=p_age_s, loss_room_usd=loss_room_usd,
                        min_qty=params.min_qty,
                        taker_completion=bool(params.taker_completion_only),
                        taker=DS.taker_config(params))
    except Exception as exc:                                   # noqa: BLE001
        return DS.fail_closed(res, "SIZING_ERROR:%s" % type(exc).__name__)


def _decide_fixed(*, book, t_in_window_s, inventory, resting, params=Params(),
                  p_up=None, p_source=None, p_age_s=None,
                  loss_room_usd=None, recovery_history=None,
                  last_fill_px=None, accumulation=None) -> Dict[str, Any]:
    """One decision: `_decide_core` (every existing gate, unchanged), then,
    only with L5_BTC5M_WINWIN_DECIDE=ON, the shared Win-Win step, which can
    only drop, shrink or lower the price of the PLACE orders it admitted.

    `accumulation` (default None) is the executor's per-window arm. Only a
    mapping with `on` True runs `accumulate` after everything above; None,
    or an arm that is off (BASELINE), returns exactly what it did before."""
    if isinstance(accumulation, dict) and accumulation.get("on") is True:
        base = _decide_fixed(book=book, t_in_window_s=t_in_window_s,
                      inventory=inventory, resting=resting, params=params,
                      p_up=p_up, p_source=p_source, p_age_s=p_age_s,
                      loss_room_usd=loss_room_usd,
                      recovery_history=recovery_history,
                      last_fill_px=last_fill_px)
        if base.get("action") == DISABLED:
            return base
        blocked = accumulation_blocked(base, t_in_window_s=t_in_window_s,
                                       resting=resting, params=params)
        if blocked is not None:
            return accumulation_withdraw(base, resting=resting, why=blocked)
        from src import l5_btc5m_dynamic_accum as DA
        if DA.mode() == "OFF":
            out = accumulate(base, book=book, t_in_window_s=t_in_window_s,
                             inventory=inventory, resting=resting,
                             params=params, p_up=p_up, p_age_s=p_age_s,
                             loss_room_usd=loss_room_usd)
        else:
            #: L5_BTC5M_DYNAMIC_ACCUM (default off): portfolio marginal-EV
            #: accumulation; INVALID fails closed inside (withdraw, no add)
            out = DA.accumulate(base, book=book, t_in_window_s=t_in_window_s,
                                inventory=inventory, resting=resting,
                                params=params, p_up=p_up, p_age_s=p_age_s,
                                loss_room_usd=loss_room_usd,
                                accumulation=accumulation)
        if winwin_on():
            out = _winwin_narrow_accumulation(out, inventory=inventory,
                                              resting=resting, params=params,
                                              p_up=p_up, book=book,
                                              t_in_window_s=t_in_window_s)
        return out
    res = _decide_core(book=book, t_in_window_s=t_in_window_s,
                       inventory=inventory, resting=resting, params=params,
                       p_up=p_up, p_source=p_source, p_age_s=p_age_s,
                       loss_room_usd=loss_room_usd,
                       recovery_history=recovery_history,
                       last_fill_px=last_fill_px)
    if not winwin_on():
        return res
    return winwin_apply(res, inventory=inventory, resting=resting,
                        params=params, p_up=p_up, book=book)


def winwin_apply(res, *, inventory, resting, params, p_up, book=None,
                 fcv_ctx=None):
    """Narrow `res["orders"]` with src/l5_winwin_decide.py. Inventory and
    EVERY resting order (uncertain and cancel-pending included) may fill.
    Fair band = p_up +/- L5_BTC5M_WINWIN_FAIR_BAND (default 0.02); no p_up
    -> no new exposure. Completions (the lighter side) pass unchanged unless
    L5_BTC5M_WINWIN_SELECTIVE_COMPLETION=ON. A non-post-only order is never
    evaluated as an add (taker stays as gated before). Any error drops
    every add and keeps cancels and completions (fail closed)."""
    from src import l5_winwin_decide as WW
    orders = list(res.get("orders") or [])
    places = [o for o in orders if o.get("op") == "PLACE"]
    if not places:
        return res
    inv = _read_inventory(inventory)
    rest = _read_resting(resting)
    trace: Dict[str, Any] = {"label": "MODELED decision step; not a fill"}
    side_map = {UP: "YES", DOWN: "NO"}
    try:
        if inv is None or rest is None:
            raise ValueError("unreadable")
        cands = []
        for i, o in enumerate(places):
            sd = o["side"]
            ot = _other(sd)
            role = "complete" if inv[ot][0] > inv[sd][0] else (
                "open" if inv[sd][0] == 0 else "extend")
            cands.append({"side": side_map[sd], "px": _dec(o["price"]),
                          "qty": _dec(o["qty"]), "role": role, "_i": i,
                          "_taker": not o.get("post_only", True)})
        band = _dec(os.environ.get(WINWIN_FAIR_BAND_ENV) or "0.02")
        p = _dec(p_up)
        lo = hi = None
        if p is not None and band is not None and band >= 0:
            lo, hi = max(CENT, p - band), min(ONE - CENT, p + band)
        fkw = {}
        if fcv_ctx is not None:
            #: L5_BTC5M_WINWIN_FCV=ON (accumulation adds only; default off):
            #: fill-conditioned per-side fair replaces the p_up band.
            from src import l5_btc5m_fcv as FCV
            bk = book if isinstance(book, dict) else {}
            fkw["fair_fn"] = FCV.fair_fn(
                p_up=p_up, bid=bk.get("bid"), ask=bk.get("ask"),
                t_left_s=fcv_ctx.get("t_left_s"), cfg=fcv_ctx.get("cfg"))
        r = WW.decide(
            semantics="binary",
            inventory={side_map[s]: inv[s] for s in SIDES},
            outstanding=[{"side": side_map[x["side"]], "px": x["price"],
                          "qty": x["qty"]} for x in rest],
            candidates=[c for c in cands
                        if not (c["_taker"] and c["role"] != "complete")],
            fair_yes_lo=lo, fair_yes_hi=hi, tick=params.tick,
            min_qty=params.min_qty, qty_step=params.min_qty,
            px_min=PRICE_MIN, maker_fee_rate="0", credited_reward_usd=None,
            cfg={"selective_completion": os.environ.get(
                WINWIN_SELECTIVE_COMPLETION_ENV) == "ON"}, **fkw)
        kept = {c["_i"]: c for c in r["kept"]}
        trace.update(decisions=r["decisions"], vector_now=r.get("vector_now"),
                     secured_floor=r.get("secured_floor"))
    except Exception as exc:                              # noqa: BLE001
        kept = {}
        trace["error"] = type(exc).__name__
    new, n_place = [], 0
    for o in orders:
        if o.get("op") != "PLACE":
            new.append(o)
            continue
        i = n_place
        n_place += 1
        k = kept.get(i)
        if k is None:
            continue
        new.append(dict(o, price=k["px"], qty=k["qty"]))
    out = dict(res, orders=new)
    ev = dict(out.get("evaluation") or {})
    ev["winwin"] = trace
    out["evaluation"] = ev
    if os.environ.get(WINWIN_PROPOSE_ENV) == "ON":
        ev["winwin_propose"] = _winwin_propose_report(
            new, inv, book, params, p_up, WW)
    if not any(o.get("op") == "PLACE" for o in new):
        out["action"] = HOLD_OR_SKIP
        out["why"] = "WINWIN_NO_ADMITTED_ACTION:%s" % res.get("why")
    return out


def _winwin_propose_report(orders, inv, book, params, p_up, WW):
    """REPORT ONLY: the proposer's price for each kept PLACE (see
    WINWIN_PROPOSE_ENV). Never returned as an order."""
    try:
        bid, ask = _dec((book or {}).get("bid")), _dec((book or {}).get("ask"))
        band = _dec(os.environ.get(WINWIN_FAIR_BAND_ENV) or "0.02")
        p = _dec(p_up)
        if bid is None or ask is None or inv is None:
            return {"why": "unreadable"}
        lo = hi = None
        if p is not None and band is not None and band >= 0:
            lo, hi = max(CENT, p - band), min(ONE - CENT, p + band)
        side_map = {UP: "YES", DOWN: "NO"}
        adm = []
        for o in orders:
            if o.get("op") != "PLACE":
                continue
            sd = o["side"]
            role = "complete" if inv[_other(sd)][0] > inv[sd][0] else "open"
            adm.append({"side": side_map[sd], "px": o["price"],
                        "qty": o["qty"], "role": role})
        props = WW.propose(
            semantics="binary",
            inventory={side_map[s]: inv[s] for s in SIDES}, outstanding=[],
            admitted=adm, touch={"YES": bid, "NO": ONE - ask},
            fair_yes_lo=lo, fair_yes_hi=hi, tick=params.tick,
            min_qty=params.min_qty, px_min=PRICE_MIN, maker_fee_rate="0")
        return {"label": "REPORT ONLY; not an order",
                "proposals": [{"side": x["side"], "px": str(x.get("px")),
                               "from": str(x.get("proposed_from")),
                               "why": x.get("why")} for x in props]}
    except Exception as exc:                              # noqa: BLE001
        return {"error": type(exc).__name__}


def _decide_core(*, book, t_in_window_s, inventory, resting, params=Params(),
                 p_up=None, p_source=None, p_age_s=None,
                 loss_room_usd=None, recovery_history=None,
                 last_fill_px=None) -> Dict[str, Any]:
    """One decision. See the module docstring; the steps are numbered below."""
    # 0. Off unless explicitly switched on.
    if not enabled():
        return _result(DISABLED, "CONTROLLER_OFF", [], {}, exposure(inventory, resting))

    exp = exposure(inventory, resting)
    cancel_all = _cancel_all(resting)

    #: THE LEG AGE LIMIT HOLDS THROUGH A NON-CANCELLING HOLD. Two holds
    #: below deliberately leave orders resting (the venue's grid could not
    #: be verified this step). Left at that, a leg could sit through such a
    #: hold past the age the limit exists to enforce. Empty unless
    #: `straddle_leg_max_age_s` is set, so nothing changes by default.
    _aged = _aged_leg_cancels(resting, params)

    def hold(why, *, cancel=False, evaluation=None):
        return _result(HOLD_OR_SKIP, why,
                       list(cancel_all) if cancel else list(_aged),
                       evaluation or {}, exp)

    tick, min_qty = _dec(params.tick), _dec(params.min_qty)
    if tick is None or tick <= 0 or min_qty is None or min_qty <= 0:
        return hold("PARAMS_UNREADABLE", cancel=True)
    #: THE VENUE'S OWN GRID, when we are required to have verified it.
    #:
    #: `params.tick` and `params.min_qty` are DEFAULTS and nothing checked
    #: them against the venue, while `l5_btc5m_runner.book()` was already
    #: fetching the market object that carries `orderPriceMinTickSize` and
    #: `minimumTradeQty` and discarding both. Verified live 2026-11-19: tick
    #: 0.01, minimumTradeQty 0.01, feeCoefficient 0.095 -- so the defaults
    #: are currently right, which is why a silent change to either would
    #: otherwise be invisible.
    #:
    #: OFF unless the environment says REQUIRE, so an unset variable leaves
    #: every existing decision byte-identical. When required, an unverified
    #: or implausible constraint HOLDS rather than falling back to the
    #: default, because a default standing in for the venue is the defect.
    _vspec = None
    if VC.required():
        _vspec = VC.from_book(book)
        if not _vspec["ok"]:
            return hold(_vspec["reason"], cancel=False)
        if _vspec["tick"] != tick or _vspec["min_qty"] != min_qty:
            return hold("VENUE_CONSTRAINTS_DISAGREE:tick=%s/%s,minq=%s/%s"
                        % (_vspec["tick"], tick,
                           _vspec["min_qty"], min_qty), cancel=False)
    if params.reserve_mode not in ("FIXED", "COMPLETION", "NONE"):
        return hold("PARAMS_UNREADABLE", cancel=True)
    if params.entry_mode not in ENTRY_MODES:
        return hold("PARAMS_UNREADABLE", cancel=True)
    if params.straddle_recovery_mode not in RECOVERY_MODES:
        return hold("PARAMS_UNREADABLE", cancel=True)
    straddle = params.entry_mode == STRADDLE
    _sx = _dec(params.straddle_price)
    if straddle and (_sx is None or not (ZERO < _sx < HALF)):
        # at or above 0.50 the pair costs >= 1.00 and cannot profit, so it
        # is a contradiction rather than an aggressive setting.
        return hold("PARAMS_UNREADABLE", cancel=True)
    _cpc = _dec(params.straddle_completion_pair_cost)
    if straddle and _cpc is not None and _cpc != ZERO and not (HALF < _cpc <= ONE):
        # a completion is only meaningful between 0.50 and 1.00: at or below
        # 0.50 the cheap rung already covers it, above 1.00 the pair is a
        # guaranteed loss. Out of range is a contradiction, not a setting.
        return hold("PARAMS_UNREADABLE", cancel=True)
    #: BOOK-RELATIVE CONFIGURATION, validated before anything is priced.
    #: Every contradiction refuses the mode rather than being clamped.
    _bookrel = bool(straddle and params.straddle_book_relative)
    _unified = bool(_bookrel and params.straddle_unified_sizing
                    and params.straddle_payoff_sizing)
    _pceil = _dec(params.straddle_pair_ceiling)
    if _bookrel:
        if _pceil is None or not (ZERO < _pceil < ONE):
            #: at or above 1.00 a matched pair cannot profit before
            #: costs; zero means the mode was switched on without a
            #: budget. Both are contradictions, not settings.
            return hold("PARAMS_UNREADABLE", cancel=True)
        if int(params.straddle_join_ticks or 0) < 0:
            return hold("PARAMS_UNREADABLE", cancel=True)
    _rungs = ()
    if straddle:
        raw = params.straddle_rungs or (params.straddle_price,)
        try:
            _rungs = tuple(sorted({_dec(r) for r in raw}))
        except TypeError:
            return hold("PARAMS_UNREADABLE", cancel=True)
        #: THE PER-LEG 0.50 BOUND IS A FIXED-MODE RULE ONLY. It is the
        #: symmetric-pair bound and it is correct there: with both legs
        #: at the same price, 0.50 each is a guaranteed loss. Applied to
        #: independently priced legs it forbids valid pairs, so
        #: book-relative mode is bounded on the COMBINED cost instead,
        #: checked against `_pceil` once both prices are known.
        if not _rungs or any(r is None for r in _rungs):
            return hold("PARAMS_UNREADABLE", cancel=True)
        if not _bookrel and any(not (ZERO < r < HALF) for r in _rungs):
            return hold("PARAMS_UNREADABLE", cancel=True)
    # "NONE" says nothing is kept back for a completing order, which is only
    # true when no completing order is ever placed. Asking for one without
    # the other is a contradiction, not a default.
    if (params.reserve_mode == "NONE") != (not params.hedge_enabled):
        return hold("PARAMS_UNREADABLE", cancel=True)
    accumulate = params.entry_mode == ACCUMULATE
    if accumulate and int(params.max_resting_entries) < 1:
        return hold("PARAMS_UNREADABLE", cancel=True)
    _cap, _fee = _dec(params.max_exposure_usd), _dec(params.completion_fee_per_share)
    if _cap is None or _cap < 0 or _fee is None or _fee < 0:
        return hold("PARAMS_UNREADABLE", cancel=True)

    # 1. The book. Without a fresh two-sided YES quote nothing may rest.
    if not isinstance(book, dict):
        return hold("BOOK_UNUSABLE", cancel=True)
    bid, ask, age = _dec(book.get("bid")), _dec(book.get("ask")), _num(book.get("age_s"))
    if bid is None or ask is None or age is None or age < 0:
        return hold("BOOK_UNUSABLE", cancel=True)
    if age > params.stale_book_s:
        return hold("BOOK_STALE", cancel=True)
    if bid <= 0 or ask <= bid or ask >= 1:
        return hold("BOOK_UNUSABLE", cancel=True)

    t = _num(t_in_window_s)
    if t is None or t < 0:
        return hold("TIME_UNREADABLE", cancel=True)
    if t >= params.window_s:
        return hold("WINDOW_OVER", cancel=True)

    inv, rest = _read_inventory(inventory), _read_resting(resting)
    if inv is None:
        return hold("INVENTORY_UNREADABLE", cancel=True)
    if rest is None:
        return hold("RESTING_UNREADABLE", cancel=True)
    #: UNIFIED: an order whose cancel is pending is not working for us
    #: (never requoted, never re-cancelled) but CAN still fill, so it is
    #: kept aside and counted in every fill-state check below.
    _pend = []
    if _unified:
        _pend = [o for o in rest if o.get("cancel_pending")]
        rest = [o for o in rest if not o.get("cancel_pending")]

    # 1b. STRADDLE. Handled in full here, before any favorite, band or
    #     edge machinery is touched, so the two older modes cannot be
    #     perturbed by it: nothing below this block runs in this mode.
    #
    #     The rule is deliberately dumb. Leave ONE resting buy per side at
    #     `straddle_price` and never move it. A fixed limit cannot drift,
    #     so if both fill the pair cost is exactly 2x that price -- no
    #     adverse selection on the PRICE at all, only on which legs fill.
    #     A side that already holds inventory is finished: the straddle
    #     wants one fill a side, not accumulation.
    if straddle:
        exp_s = _exposure(inv, rest)
        room = _cap - exp_s["total_exposure_usd"]
        #: SIZED SO ONE SIDE'S WHOLE LADDER COSTS `clip_usd`, which keeps
        #: the single-rung case identical (sum == the one price) and makes
        #: the worst case exactly 2 x clip whatever the ladder's width.
        #: ---------------- BOOK-RELATIVE PRICING, ONCE PER STEP, AND
        #: BEFORE SIZING, because the clip is sized from the prices we
        #: will actually quote. Sizing from the fixed ladder while
        #: quoting from the book produced a 25-share clip at 0.30 -- a
        #: $7.50 order from a $2.00 clip -- which the side cap then
        #: refused, so the mode looked configured and quoted nothing.
        #:
        #: Both legs are priced before either is considered, because the
        #: bound that matters is on the two of them TOGETHER: one leg at
        #: a time cannot see a pair that costs 1.02.
        #: WHY EACH SIDE DID NOT GET AN ORDER, kept per side.
        #:
        #: `why_s` is one string and the loop overwrites it, so the LAST
        #: side evaluated wins. Live window 1930z: the UP leg -- the
        #: risk-reducing one that would have completed the pair -- was
        #: refused COMPLETE_BUDGET_EXHAUSTED, while the reported why was
        #: the DOWN side's UNMATCHED_CEILING. The decisive refusal sat
        #: only in `refused`, and diagnosing it took far longer than it
        #: should have.
        #:
        #: BOUND HERE, not inside the loop's branch. The refusal branches
        #: (CLIP_TOO_SMALL, ENTRY_WINDOW_CLOSED, REPEAT_WITHOUT_BOUNDS,
        #: FILL_MODEL_UNMEASURED) skip that branch and still build the
        #: step report, so a definition in there is a NameError on every
        #: one of those paths -- the identical mistake I made with `_bk`
        #: a few lines below, in this same function.
        _side_why: Dict[str, Any] = {s_: None for s_ in SIDES}
        _sizing: Dict[str, Any] = {}
        _one_sided: Dict[str, Any] = {s_: None for s_ in SIDES}
        _position: Dict[str, Any] = {s_: None for s_ in SIDES}
        _pacing: Dict[str, Any] = {"on": False}
        _pair_block: Dict[str, bool] = {s_: False for s_ in SIDES}
        _pair_plan: Dict[str, Any] = {"action": None}
        _bk, _bk_why = {}, None
        _oo_k = _open_offset_ticks(params)
        _oo_rep: Dict[str, Any] = {"ticks": _oo_k, "flat": False,
                                   "applied": False, "ticks_applied": 0}
        if _bookrel:
            if not params.straddle_fill_model_measured:
                #: THE HONEST REFUSAL. The gate's three rates were
                #: measured at 0.08 rungs. Fed a 0.30 rung they do not
                #: refuse -- they return a confident WRONG number, which
                #: is worse than refusing. So this stops here until the
                #: fill model for these prices is measured and that is
                #: stated explicitly. The EV gate still runs below.
                _bk_why = "FILL_MODEL_UNMEASURED"
            else:
                for s_ in SIDES:
                    _bk[s_] = _book_rung(s_, bid, ask, params, tick)
                if _oo_k and inv[UP][0] == ZERO and inv[DOWN][0] == ZERO:
                    _oo_rep.update(flat=True, touch={
                        s_: (None if _bk[s_] is None else str(_bk[s_]))
                        for s_ in SIDES})
                    for s_ in SIDES:
                        _bk[s_] = _open_offset_rung(s_, _bk[s_], bid, ask,
                                                    _oo_k, tick)
                    _oo_rep.update(applied=True, ticks_applied=_oo_k,
                                   rung={s_: (None if _bk[s_] is None
                                              else str(_bk[s_]))
                                         for s_ in SIDES})
                _pc_cap = _dec(params.straddle_max_completed_pair_cost) \
                    or ZERO
                if _pc_cap > ZERO and inv[UP][0] != inv[DOWN][0] \
                        and (not _unified or trajectory_floor(
                            inv, rest, params) is not None) \
                        and all(v is not None for v in _bk.values()):
                    _hv = UP if inv[UP][0] > inv[DOWN][0] else DOWN
                    _lt = _other(_hv)
                    _havg = inv[_hv][1] / inv[_hv][0]
                    _cpx = _floor_to(_pc_cap - _havg, tick)
                    _ub = None
                    if unmatched_basis_on():
                        #: ACCOUNTING FIX (opt-in): price the completion
                        #: against the cost of the held side's UNMATCHED
                        #: contracts only (FIFO lots), not the blended
                        #: average that includes already-matched ones.
                        _ub = unmatched_held_basis(inventory, inv, _hv)
                        if _ub["basis"] is not None:
                            _cpx = _floor_to(_pc_cap - _ub["basis"], tick)
                        else:
                            #: lots unreadable: fail closed to the tighter
                            #: of the blended and whole-inventory prices
                            _cpx = min(_cpx, inventory_pair_cap_price(
                                inv, _hv, _pc_cap, tick))
                    if pair_cap_basis() == "INVENTORY":
                        #: the cap on the WHOLE inventory's pair cost, so
                        #: a cheap matched pair cannot subsidise a dear
                        #: add (meas12 2345z: UP 0.74 add + DOWN 0.28 =
                        #: 1.02, window pair 0.97 > 0.96). Only lowers.
                        _cpx = min(_cpx, inventory_pair_cap_price(
                            inv, _hv, _pc_cap, tick))
                    if _ub is not None:
                        _pair_plan.update(
                            unmatched_basis=(None if _ub["basis"] is None
                                             else str(_ub["basis"])),
                            unmatched_basis_why=_ub["why"])
                    _pair_plan.update(
                        held_side=_hv, completing_side=_lt,
                        held_avg=str(_havg), book_bid=str(_bk[_lt]),
                        cap=str(_pc_cap), cap_price=str(_cpx),
                        action="AT_BOOK")
                    if _cpx < PRICE_MIN:
                        _pair_block[_lt] = True
                        _pair_plan["action"] = "NOT_QUOTED"
                    elif _cpx < _bk[_lt]:
                        _bk[_lt] = _cpx
                        _pair_plan["action"] = "RESTS_AT_CAP"
                if any(v is None for v in _bk.values()):
                    _bk_why = "QUOTE_NOT_MAKEABLE"
                elif sum(_bk.values()) > _pceil:
                    #: NECESSARY CONDITION ON THE PAIR. Under 1.00 is
                    #: required for matched-pair economics before costs;
                    #: it promises nothing about fills, which is what the
                    #: EV gate and the fill model are for.
                    _bk_why = "PAIR_ABOVE_CEILING"
        #: SIZED ON THE DEARER LEG so neither side's notional exceeds the
        #: clip, and ONE quantity for both so a filled pair matches
        #: exactly 1:1 -- unequal legs would manufacture residual on
        #: purpose.
        if _bookrel and not _bk_why:
            ladder = max(_bk.values())
        else:
            ladder = sum(_rungs, ZERO)
        qty = _floor_qty(_dec(params.clip_usd) / ladder, params)
        #: ---------------- RESERVE WHAT COMPLETING THIS WOULD COST.
        #:
        #: MEASURED, window 1500z, 2026-11-17: a 0.08 entry filled twice
        #: for 3.74 shares and completing it needed about $2.66 of the
        #: opposite side against a $1.60 envelope. Completion cost about
        #: NINE TIMES the entry, the reserve did not exist, and the
        #: completion was unfundable by construction -- it never fired.
        #:
        #: Buying q at p now and completing at up to (ceiling - p) later
        #: costs at most `ceiling * q` in total, whatever p is. So the
        #: room required follows the ACTUAL entry price without having to
        #: guess the completion price.
        #:
        #: IT SHRINKS, IT DOES NOT BLOCK. Refusing outright whenever the
        #: full clip cannot be completed would stop all accumulation on a
        #: small envelope, which is the opposite of the intent. Only a
        #: size below the venue minimum refuses, and it says so.
        #:
        #: IT GUARANTEES NOTHING. Reserved capital is capital, not a
        #: fill: the completion still has to exist on the book and still
        #: has to be economic when it is considered.
        _reserve = {"applied": False, "ceiling": None, "clip_qty": str(qty),
                    "qty_after": None, "why": None}
        if _bookrel and params.straddle_completion_reserve and _pceil > ZERO:
            _reserve.update(applied=True, ceiling=str(_pceil))
            _afford = _floor_qty(room / _pceil, params)
            if _afford < qty:
                qty = _afford
            _reserve["qty_after"] = str(qty)
            if qty < min_qty:
                _reserve["why"] = "COMPLETION_UNFUNDABLE"
        #: ---------------- HEAVY AND LOSING: which side, if any.
        _hu = {s_: False for s_ in SIDES}
        if params.straddle_stop_adding_heavy_underdog and _bookrel \
                and bid is not None and ask is not None:
            _sb = {UP: bid, DOWN: ONE - ask}
            _hm = _dec(params.straddle_heavy_underdog_margin) or ZERO
            for s_ in SIDES:
                _o_ = _other(s_)
                _hu[s_] = bool(inv[s_][0] > inv[_o_][0]
                               and _sb[s_] < _sb[_o_] - _hm)
        _bc = {s_: False for s_ in SIDES}
        if params.straddle_stop_adding_below_cost and _bookrel \
                and bid is not None and ask is not None:
            _sb = {UP: bid, DOWN: ONE - ask}
            for s_ in SIDES:
                _o_ = _other(s_)
                if inv[s_][0] > inv[_o_][0] and inv[s_][0] > ZERO:
                    _bc[s_] = _sb[s_] < inv[s_][1] / inv[s_][0]
                    _hu[s_] = _hu[s_] or _bc[s_]
        want = []
        ev_rungs = []
        #: ---------------- REQUOTE, decided before anything is placed.
        _rq = int(params.straddle_requote_ticks or 0) if _bookrel else 0
        try:
            _max_age = float(params.straddle_leg_max_age_s or 0)
        except (TypeError, ValueError):
            _max_age = 0.0
        _rq_cancel = {s: [] for s in SIDES}
        _rq_kept = {s: False for s in SIDES}
        #: the price rule needs a requote setting and a state in which a
        #: target exists or is known not to; the AGE rule needs neither and
        #: applies in every state, so no hold can keep a leg past its limit.
        _rq_live = _rq > 0 and _bk_why in (None, "PAIR_ABOVE_CEILING",
                                            "QUOTE_NOT_MAKEABLE")
        if _rq_live or _max_age > 0:
            for s_ in SIDES:
                _tgt = None
                if _rq_live and _bk_why is None:
                    _tgt = _repriced_rung(_bk[s_], s_, inv, qty, params,
                                          hi=ONE)
                for o in rest:
                    if o["side"] != s_ \
                            or o.get("reason") != "STRADDLE_LEG":
                        continue
                    _old = _max_age > 0 and o["age_s"] >= _max_age
                    _moved = _rq_live and (
                        _tgt is None or o["price"] > _tgt
                        or _tgt - o["price"] >= _rq * tick)
                    if _old or _moved:
                        _rq_cancel[s_].append(o)
                    elif _rq_live:
                        _rq_kept[s_] = True
        #: PAYOFF RETENTION. With the gate on, a resting leg stays -- and
        #: keeps its queue place -- only while the payoff module still
        #: values it at its OWN price and remaining size; otherwise it is
        #: cancelled. A book move alone never cancels it here (the
        #: requote rule above still applies when configured).
        if params.straddle_payoff_gate:
            for s_ in SIDES:
                _have = {o["id"] for o in _rq_cancel[s_]}
                for o in rest:
                    if o["side"] != s_ or o.get("reason") != "STRADDLE_LEG" \
                            or o["id"] in _have:
                        continue
                    if not payoff_admission(s_, o["price"], o["qty"], inv,
                                            bid, ask, params)["ok"]:
                        _rq_cancel[s_].append(o)
                        _rq_kept[s_] = False
        for s_ in SIDES:
            if not _hu[s_]:
                continue
            _have = {o["id"] for o in _rq_cancel[s_]}
            for o in rest:
                if o["side"] == s_ and o.get("reason") == "STRADDLE_LEG" \
                        and o["id"] not in _have:
                    _rq_cancel[s_].append(o)
        for s_ in SIDES:
            for o in _rq_cancel[s_]:
                want.append({"op": "CANCEL", "id": o["id"]})
        why_s = "STRADDLE_RESTING"
        if _reserve.get("why"):
            why_s = _reserve["why"]
        elif qty <= 0:
            why_s = "CLIP_TOO_SMALL"
        elif t >= params.no_new_entry_after_s:
            why_s = "ENTRY_WINDOW_CLOSED"
        elif (params.straddle_repeat_enabled
              and not ((_dec(params.straddle_max_side_usd) or ZERO) > ZERO
                       and (_dec(params.straddle_max_unmatched_usd)
                            or ZERO) > ZERO)):
            #: repeated entry without an unmatched ceiling is a
            #: directional bet wearing a straddle's clothes. Refuse the
            #: mode rather than inventing a bound.
            why_s = "REPEAT_WITHOUT_BOUNDS"
        else:
            #: RUNGS OUTER, SIDES INNER -- so that any truncation falls
            #: EVENLY on both sides. Draining one side first (the original
            #: order) meant an external cap left the ladder lopsided: with
            #: 12 rungs wanted and 10 orders allowed, UP took all 6 and
            #: DOWN got 4, which is a directional bet wearing a straddle's
            #: clothes. Observed live 2026-11-12 23:12Z as MAX_LIVE_ORDERS
            #: refusing ten placements after UP had been filled first.
            #: A half-built ladder is the one shape this strategy must
            #: never hold.
            live = {s: {o["price"] for o in rest if o["side"] == s}
                    for s in SIDES}
            _repeat = bool(params.straddle_repeat_enabled)
            if _bk_why is not None:
                why_s = _bk_why
                _rungs = ()
            _side_cap = _dec(params.straddle_max_side_usd) or ZERO
            _side_cap_full = _side_cap
            if params.straddle_pace_side_cap and _side_cap > ZERO:
                try:
                    _hz = float(params.no_new_entry_after_s)
                    _fr = min(1.0, max(float(t), 0.0) / _hz) if _hz > 0 \
                        else 1.0
                except (TypeError, ValueError):
                    _fr = 0.0        # unreadable clock: the smallest cap
                _paced = _side_cap * D(str(round(_fr, 6)))
                _floor = _dec(params.clip_usd) or ZERO
                _side_cap = min(_side_cap, max(_paced, _floor))
            _pacing.update(on=bool(params.straddle_pace_side_cap),
                           side_cap_now=str(_side_cap),
                           side_cap_full=str(_side_cap_full))
            _wl_cap = _dec(params.straddle_max_window_loss_usd) or ZERO
            _unm_cap = _dec(params.straddle_max_unmatched_usd) or ZERO
            _committed = {s: _side_committed_usd(s, inv, rest)
                          for s in SIDES}
            #: ---------------- BOOK-RELATIVE PRICING, ONCE PER STEP.
            #:
            #: Both legs are priced from the live book BEFORE either is
            #: considered, because the bound that matters is on the two
            #: of them TOGETHER. Checking one leg at a time cannot see a
            #: pair that costs 1.02.
            #: LIGHT SIDE FIRST. The executor's live-order limit refuses
            #: whatever is asked for LAST, and repricing never cancels the
            #: light side's older rungs, so they hold the slots. In fixed
            #: UP-then-DOWN order an UP-heavy book therefore had its
            #: balancing DOWN order refused step after step while the UP
            #: order that deepens the imbalance was placed (UP 0.14 against
            #: DOWN 0 in the test that found this); a DOWN-heavy book
            #: stopped correctly, by accident of the order. Equal inventory
            #: keeps the original order, so a balanced book is unchanged.
            _order = tuple(sorted(SIDES, key=lambda s: inv[s][0]))
            _base_qty = qty
            for i, r in enumerate(_rungs):
                for side in _order:
                    if _hu[side]:
                        why_s = ("HEAVY_SIDE_BELOW_COST" if _bc[side]
                                 else "HEAVY_SIDE_IS_UNDERDOG")
                        _side_why[side] = why_s
                        continue
                    if _rq_cancel[side] or _rq_kept[side]:
                        #: a cancel is in flight, or a quote within
                        #: tolerance already works this side
                        if _rq_cancel[side]:
                            _side_why[side] = "REQUOTE_CANCEL_PENDING"
                        continue
                    #: REPRICING. Shades the rung by existing imbalance;
                    #: returns the rung unchanged when disabled. In
                    #: book-relative mode the BASE is this side's live
                    #: quote rather than a constant, and the leg is
                    #: bounded by the pair ceiling rather than by 0.50.
                    if _bookrel:
                        r_side = _repriced_rung(_bk[side], side, inv, qty,
                                                params, hi=ONE)
                    else:
                        r_side = _repriced_rung(r, side, inv, qty, params)
                    if r_side is None:
                        why_s = "REPRICE_OUT_OF_BAND"
                        _side_why[side] = "REPRICE_OUT_OF_BAND"
                        continue
                    _eb_lo = _dec(params.straddle_entry_bid_min) or ZERO
                    _eb_hi = _dec(params.straddle_entry_bid_max) or ZERO
                    if _eb_lo != ZERO or _eb_hi != ZERO:
                        if not (ZERO < _eb_lo <= _eb_hi < ONE):
                            why_s = "ENTRY_BAND_UNREADABLE"
                            _side_why[side] = "ENTRY_BAND_UNREADABLE"
                            continue
                        if not (_eb_lo <= r_side <= _eb_hi):
                            why_s = "ENTRY_BAND"
                            _side_why[side] = "ENTRY_BAND"
                            continue
                    qty = _base_qty
                    if params.straddle_payoff_sizing and _bookrel and (
                            inv[UP][0] > 0 or inv[DOWN][0] > 0):
                        #: DYNAMIC QUANTITY, shrunk to the room the side
                        #: cap and the exposure ceiling still leave.
                        _sroom = (_side_cap - _committed[side]) if _side_cap > 0 \
                            else room
                        _mq = min(_sroom, room) / r_side if r_side > 0 else ZERO
                        _cx_ids = {c_["id"] for c_ in want
                                   if c_.get("op") == "CANCEL"}
                        _pq = payoff_quantity(
                            side, r_side, inv, bid, ask, params, _mq,
                            partner_price=_bk.get(_other(side)),
                            partner_room=((_side_cap
                                           - _committed[_other(side)])
                                          if _side_cap > 0 else room),
                            pair_room=room,
                            #: UNIFIED: a cancel sent this step (or still
                            #: pending) can fill before it lands, so it
                            #: stays in the fill states.
                            resting=(list(rest) + list(_pend) if _unified
                                     else [o for o in rest
                                           if o["id"] not in _cx_ids])
                            + [{"side": o["side"], "price": o["price"],
                                "qty": o["qty"]} for o in want
                               if o.get("op", "PLACE") == "PLACE"])
                        _sizing[side] = {k: str(v) for k, v in _pq.items()}
                        if _pq["qty"] is None or _pq["qty"] < min_qty:
                            why_s = "PAYOFF_NO_QUANTITY"
                            _side_why[side] = "PAYOFF_NO_QUANTITY:%s" % (
                                _pq["why"],)
                            continue
                        qty = _pq["qty"]
                    if not _repeat:
                        if inv[side][0] > 0:
                            continue              # this side is done
                    else:
                        #: BOUNDED REPETITION. Two dollar bounds replace
                        #: the lockout's two jobs: how much one side may
                        #: hold, and how lopsided the book may get.
                        if _committed[side] + r_side * qty > _side_cap:
                            _sc = ("SIDE_CAP_PACED"
                                   if _committed[side] + r_side * qty
                                   <= _side_cap_full else "SIDE_CAP_REACHED")
                            why_s = _sc
                            _side_why[side] = _sc
                            continue
                        if _prospective_unmatched_usd(
                                side, r_side, qty, inv, rest) > _unm_cap:
                            why_s = "UNMATCHED_CEILING"
                            _side_why[side] = "UNMATCHED_CEILING"
                            continue
                    if _pair_block[side]:
                        why_s = "PAIR_COST_ABOVE_CAP"
                        _side_why[side] = "PAIR_COST_ABOVE_CAP"
                        continue
                    if params.straddle_one_sided_control:
                        #: IS THE PARTNER STILL BUYABLE? A partner quote
                        #: already working counts. Otherwise the partner
                        #: must be priceable now and inside the same side
                        #: and unmatched bounds its own leg would face.
                        _o = _other(side)
                        _p_open = any(x["side"] == _o for x in rest)
                        if not _p_open and _bk_why is None \
                                and not _pair_block[_o]:
                            _r_o = (_repriced_rung(_bk[_o], _o, inv, qty,
                                                   params, hi=ONE)
                                    if _bookrel else
                                    _repriced_rung(r, _o, inv, qty, params))
                            if _r_o is None:
                                _p_open = False
                            elif not _repeat:
                                _p_open = inv[_o][0] <= 0
                            else:
                                _p_open = (
                                    _committed[_o] + _r_o * qty <= _side_cap
                                    and _prospective_unmatched_usd(
                                        _o, _r_o, qty, inv, rest)
                                    <= _unm_cap)
                        _osv = one_sided_verdict(
                            side=side, price=r_side, qty=qty, inv=inv,
                            rest=rest, partner_open=_p_open, p_up=p_up,
                            p_source=p_source, p_age_s=p_age_s,
                            params=params)
                        _one_sided[side] = _osv
                        if not _osv["allowed"]:
                            why_s = _osv["why"]
                            _side_why[side] = _osv["why"]
                            continue
                    if r_side in live[side]:
                        continue                  # that rung already rests
                    if _wl_cap > ZERO:
                        _could = ([(o["side"], o["price"], o["qty"])
                                   for o in rest]
                                  + [(o["side"], o["price"], o["qty"])
                                     for o in want if o.get("op") == "PLACE"]
                                  + [(side, r_side, qty)])
                        #: bounded so a pathological resting book cannot
                        #: turn this into 2**n work; over the bound it
                        #: refuses rather than guesses.
                        if len(_could) > 12 or worst_case_loss_usd(
                                inv, _could) > _wl_cap:
                            why_s = "WINDOW_LOSS_CEILING"
                            _side_why[side] = "WINDOW_LOSS_CEILING"
                            continue
                    if r_side * qty > room:
                        why_s = "NO_EXPOSURE_ROOM"
                        _side_why[side] = "NO_EXPOSURE_ROOM"
                        continue
                    #: IS THIS RUNG WORTH BUYING? Priced before any room
                    #: is committed. "The cap allows it" is not a reason
                    #: to buy something -- the reflex that opened a rung
                    #: whenever the clock and the cap permitted produced
                    #: 15 consecutive lone legs live, each settling
                    #: -0.16. A nonpositive OR UNKNOWN value refuses:
                    #: "we could not tell" is not a reason either.
                    #: the opposite side's rung as it would actually be
                    #: priced, so an asymmetric pair is not valued as a
                    #: symmetric one. NB `_other` is a module-level
                    #: function here; shadowing it with a local broke 44
                    #: tests on the first attempt.
                    #: THE OPPOSITE LEG AS IT WOULD ACTUALLY BE
                    #: PRICED. In book-relative mode that is the other
                    #: side's BOOK quote, not the fixed ladder's rung.
                    #:
                    #: Taking it from the fixed rung priced the pair at
                    #: 0.30 + 0.08 = 0.38 while the real quoted pair was
                    #: 0.99, which inflated EV from +0.0007 to +0.0434 a
                    #: share -- about sixty times -- and admitted rungs
                    #: on a pair that did not exist. Exactly the
                    #: "confident wrong number" this gate is supposed to
                    #: prevent, arriving through the gate itself.
                    if params.straddle_payoff_gate:
                        _pv = payoff_admission(side, r_side, qty, inv,
                                               bid, ask, params)
                        if not _pv["ok"]:
                            why_s = "PAYOFF_NO_VALUE"
                            _side_why[side] = "PAYOFF_NO_VALUE:%s" % (
                                _pv["why"],)
                            continue
                    _pos_basis = (params.straddle_ev_basis
                                  == EV_BASIS_POSITION)
                    if _bookrel:
                        _r_other = _repriced_rung(_bk[_other(side)],
                                                  _other(side), inv, qty,
                                                  params, hi=ONE)
                    else:
                        _r_other = _repriced_rung(r, _other(side), inv, qty,
                                                  params)
                    _ev = SEV.entry_ev(
                        price=r_side,
                        other_price=(r_side if _r_other is None
                                     else _r_other),
                        pair_target=params.straddle_completion_pair_cost,
                        p_pair_natural=params.straddle_p_pair_natural,
                        #: ZERO WHEN COMPLETION IS OFF. A completion
                        #: probability beside a disabled completion is a
                        #: contradiction, and crediting one would price
                        #: a payoff this configuration cannot collect.
                        #: With it off the rung is worth its natural
                        #: pair plus its lone leg, and nothing else.
                        p_complete=(params.straddle_p_complete
                                    if (_cpc is not None and _cpc > ZERO)
                                    else ZERO),
                        #: THE LONE LEG'S WIN RATE IS THE PRICE, in
                        #: book-relative mode.
                        #:
                        #: WHY THE CONSTANT WAS WRONG. 0.0981 was
                        #: measured at 0.08 rungs. A leg bought at 0.69
                        #: does not win 9.8% of the time -- it wins about
                        #: 69%, because in a prediction market THE PRICE
                        #: IS THE IMPLIED PROBABILITY. Feeding the 0.08
                        #: constant to a 0.69 rung priced it at
                        #: -0.534367 a share and the gate refused every
                        #: book-relative quote, which is why the
                        #: authorized 1910z campaign would have submitted
                        #: nothing. That was a wrong input, not a missing
                        #: permission.
                        #:
                        #: NOTHING IS INVENTED: this is the venue's own
                        #: price. And it is the CONSERVATIVE reading of
                        #: it -- `lone_pay` is
                        #: pw*(1-px) - (1-pw)*px, which at pw == px is
                        #: exactly ZERO. So the lone leg contributes
                        #: nothing either way: we neither credit
                        #: ourselves the half-spread we actually buy at
                        #: the bid, nor charge ourselves a loss the
                        #: market does not imply. The decision is then
                        #: carried entirely by the PAIR economics, which
                        #: is the strategy, with `p_pair_natural` left as
                        #: the genuinely unmeasured input the discovery
                        #: campaign exists to measure.
                        p_lone_win=(r_side if _bookrel
                                    else params.straddle_p_lone_win),
                        fee_per_share=params.straddle_fee_per_share,
                        #: THE COST THIS GATE WAS MISSING. This module's own
                        #: header states a passive maker buy at x is worth
                        #: `p_s - x - adverse_selection_per_share`, and
                        #: `ev_at` charges exactly that on the EDGE_GATED
                        #: path. The straddle path did not, and with the
                        #: venue's maker fee at 0 and `p_lone_win` pinned to
                        #: the price in book-relative mode -- which makes the
                        #: lone leg a FAIR BET, worth exactly zero -- EV
                        #: collapsed to `p_pair_natural * (1 - pair_cost)`.
                        #: That is positive for any p_pair_natural above
                        #: zero: MEASURED on a 0.52/0.46 quote, 0.001
                        #: admitted two legs.
                        #:
                        #: But a resting buy is filled PRECISELY when the
                        #: price moves against it, so an unmatched leg is not
                        #: a fair bet, and the unmatched leg is the owner's
                        #: whole stated failure mode. Charged on the lone
                        #: branch only: a filled pair is locked and cannot be
                        #: adversely selected.
                        adverse_per_share=params.adverse_selection_per_share)
                    _ok = SEV.admits(
                        _ev,
                        min_ev_per_share=params.straddle_min_ev_per_share)
                    if _pos_basis:
                        #: the pair-based figure above is computed and
                        #: DISCARDED: under this basis no pair probability
                        #: may admit a leg.
                        _poe = position_order_economics(
                            side=side, price=r_side, qty=qty, inv=inv,
                            fill_edge=params.straddle_fill_edge_per_share,
                            fee_per_share=params.straddle_fee_per_share)
                        _position[side] = _poe
                        _ev = {"ok": _poe["ok"],
                               "ev_per_share": _poe.get("ev_per_share")}
                        _ok = {"ok": _poe["ok"], "reason": _poe["reason"]}
                    ev_rungs.append({"price": str(r_side),
                                     "ev_per_share": (
                                         None if _ev.get("ev_per_share") is None
                                         else str(_ev["ev_per_share"])),
                                     "admitted": bool(_ok["ok"]),
                                     "reason": _ok.get("reason")})
                    if not _ok["ok"] and _ev_waived(params, _ok, _bookrel,
                                                    _rq, _wl_cap):
                        #: admitted on the loss ceiling, which has
                        #: ALREADY refused this leg above if it did not
                        #: fit. Said out loud in the evaluation.
                        ev_rungs[-1].update(
                            admitted=True, reason=EV_WAIVER_TOKEN,
                            gate_said=_ok.get("reason"))
                    elif not _ok["ok"]:
                        why_s = "ENTRY_EV_%s" % _ok["reason"]
                        continue
                    room -= r_side * qty
                    _committed[side] += r_side * qty
                    want.append(_place(side, r_side, qty, "STRADDLE_LEG",
                                       slot=i))
            qty = _base_qty
        #: PATIENT COMPLETION, AND WHY IT IS NOT ADDITIVE.
        #:
        #: It was written as additive -- "no cancel is issued here and the
        #: cheap rung above is untouched, so this can only ever add a
        #: second way for the window to end matched". That reasoning is
        #: wrong, and it cost money on its first live day.
        #:
        #: MEASURED 2026-11-15, window cpc-btc-updown-5m-2026-11-15-1925z.
        #: UP filled at 0.08 (t=234s). The completion bought DOWN at 0.88.
        #: The cheap DOWN rung was still resting, and it filled too. The
        #: window ended holding 2 UP @0.08, 2 DOWN @0.08 and 2 DOWN @0.88:
        #:   the cheap pair alone would have paid  +1.68
        #:   the extra 0.88 leg settled worthless  -1.76
        #:   realised                              -0.08
        #: Completing destroyed 1.76 in one window. The two routes are not
        #: independent chances at a pair; they are two purchases of the
        #: SAME side, and when both fill the expensive one is pure loss.
        #:
        #: So they are now mutually exclusive: completing CANCELS the cheap
        #: opposite rung in the same decision. Exactly one way to end
        #: matched, never two.
        #:
        #: WHICH OF THE TWO IS BETTER is close to a coin flip and is NOT
        #: what this fixes. Over 257 shadow windows the opposite side
        #: reached 0.08 after the first fill in 19 of 245 (q = 7.76%), and
        #: waiting beats completing only when q > 7.35%. Within that
        #: margin either policy is defensible; doing BOTH is strictly worse
        #: than either, which is the defect.
        comp = {"why": "COMPLETION_DISABLED", "side": None, "price": None,
                "qty": None, "pair_cost": None, "cancelled_cheap_rungs": [],
                "withdrew_pending_rungs": [],
                #: HOW the completion would be executed. `cross` stays
                #: False and `cross_why` carries the reason it was not
                #: taken, so a window that rested at the ceiling says
                #: WHY it rested rather than reading like a window with
                #: no offer to lift.
                "cross": False, "cross_why": "CROSS_DISABLED",
                "cross_limit": None, "cross_ask": None,
                "cross_fee_per_share": None, "cross_saving_per_share": None,
                #: the one comparison over every alternative, when wired
                "ranking": {"on": False}}
        if _cpc is not None and _cpc > ZERO:
            exp_c = _exposure(inv, rest)
            cheld, cunm = exp_c["unmatched_side"], exp_c["unmatched_qty"]
            if not cheld or cunm <= ZERO:
                comp["why"] = "NOTHING_UNMATCHED"
            else:
                cside = _other(cheld)
                cavg = inv[cheld][1] / inv[cheld][0]
                cprice = _floor_to(_cpc - cavg, tick)
                cqty = _floor_qty(cunm, params)
                #: THE CROSSING DECISION IS TAKEN HERE, before anything
                #: reads the resting book, because WHICH PRICE the
                #: completion would use decides which resting orders are
                #: completions and which are cheap rungs.
                #:
                #: THE OFFER IS DERIVED FROM `bid`/`ask`, NOT `quote`.
                #: That dict is built further down, AFTER this branch
                #: returns -- the identical trap the `priced()` note
                #: below records, and reading it here is an
                #: UnboundLocalError the moment a completion is enabled.
                #: DOWN's offer is one minus UP's bid, which is what
                #: `quote` would have said.
                #: ---------------- ONE DECISION OVER EVERY ALTERNATIVE.
                #: Consulted BEFORE the completion is priced into the
                #: plan, because its answer decides WHETHER to complete
                #: at all and by which route. It replaces the choice; the
                #: guards below are untouched and all still apply.
                _rank_choice = None
                if params.inventory_ranking_enabled:
                    _rank_choice, comp["ranking"] = _rank_inventory(
                        inv=inv, rest=rest, deficient=cside, deficit=cunm,
                        bid=bid, ask=ask, age=_dec(str(age)),
                        ceiling=cprice, params=params, tick=tick,
                        room=room, t=t)
                c_ask = ask if cside == UP else ONE - bid
                #: A CEILING IS NOT A RESTING PRICE.
                #:
                #: `cprice` is `pair_target - our_average_cost` and reads
                #: NOTHING from the book. When the completion side's own
                #: offer sits below it, resting at the ceiling is an order
                #: THROUGH the offer, which `post_only` rejects outright --
                #: so the completion never rests, never fills, and the
                #: residual it exists to convert stays residual.
                #:
                #: MEASURED on the production defaults: holding UP at 0.30
                #: with DOWN's own ask at 0.40 and a 0.96 target, it posted
                #: DOWN at 0.66. That order cannot rest. Worse, the pair it
                #: was reaching for was available to a MAKER at DOWN's own
                #: bid of 0.38 -- a pair cost of 0.68 against the 0.96 it
                #: asked for, so 28 cents a share of locked pair economics
                #: was left on the table by a price that could not fill.
                #:
                #: Capping one tick inside the offer fixes both at once: the
                #: order rests, and it pays STRICTLY LESS than the ceiling,
                #: so the achieved pair cost can only improve. It is not a
                #: taker route: it never reaches the offer.
                c_cap_px = None
                #: was `_cap`, which shadowed the exposure cap and leaked a
                #: PRICE into STEP `entry.cap_usd` (0.60..0.91 in meas12)
                _ask_in = _floor_to(c_ask - tick, tick)
                if cprice >= c_ask and _ask_in > ZERO and _ask_in < cprice:
                    c_cap_px = _ask_in
                cx = _completion_cross(
                    ceiling=cprice, ask=c_ask, held_avg=cavg,
                    pair_target=_cpc, params=params, tick=tick)
                comp.update(cross_why=cx["why"], cross_ask=cx["ask"],
                            cross_limit=cx["limit"],
                            cross_fee_per_share=cx["fee_per_share"],
                            cross_saving_per_share=cx["saving_per_share"])

                def _is_completion_rung(px):
                    """Is this resting order a COMPLETION, or the cheap
                    straddle rung?

                    The ceiling alone was the discriminator while every
                    completion rested AT the ceiling. A crossing
                    completion rests at the OFFER if it fills only
                    partly, and judging that by the ceiling would read
                    the remainder as a cheap rung -- cancelling and
                    re-placing our own working completion every step,
                    losing its queue place and crossing again for the
                    same shares. Both prices count.
                    """
                    if abs(px - cprice) <= tick:
                        return True
                    #: the MAKER-CAPPED price is a third price this order
                    #: can legitimately rest at. Omitting it would make the
                    #: controller fail to recognise its OWN working
                    #: completion, cancelling and re-placing it every step
                    #: and losing its queue place each time -- the same
                    #: failure this closure was widened to prevent.
                    if c_cap_px is not None and abs(px - c_cap_px) <= tick:
                        return True
                    lim = cx.get("limit_dec")
                    return lim is not None and abs(px - lim) <= tick

                already = any(o["side"] == cside
                              and _is_completion_rung(o["price"])
                              #: UNIFIED: identified by reason, never by
                              #: price -- a best-bid leg can sit at the
                              #: completion price (the duplicate defect)
                              and (not _unified or o.get("reason")
                                   == "STRADDLE_COMPLETION")
                              for o in rest)
                comp.update(side=cside, price=str(cprice), qty=str(cqty),
                            pair_cost=str(cavg + cprice))
                # NOT `priced()` -- that closure is defined further down,
                # after this branch returns, so calling it here is a
                # NameError the moment a completion is enabled. The bound
                # is inlined instead.
                #: A VACUOUS HOLD IS NOT A DECISION. When every non-HOLD
                #: route came back `available=False` -- MAKER_COMPLETE
                #: because its fill rate is deliberately unmeasured,
                #: the taker routes because policy disables them -- the
                #: ranker compared nothing and prefers nothing. Honouring
                #: it then strands the leg forever, which is the one
                #: outcome the unmatched bound exists to prevent.
                #: Carrying naked inventory is not the fail-closed
                #: direction; reducing it is.
                _vacuous = bool(params.ranker_vacuous_hold_falls_back
                                and isinstance(comp.get("ranking"), dict)
                                and comp["ranking"].get("hold_is_vacuous"))
                if _vacuous:
                    comp["ranking_vacuous"] = True
                    comp["ranker_note"] = (
                        "RANKER_NO_PRICEABLE_ALTERNATIVE: every non-HOLD "
                        "route was unavailable, so the baseline completion "
                        "proceeds through the unchanged guards below")
                if _rank_choice == "HOLD" and not _vacuous:
                    #: THE RANKER CHOSE TO CARRY THE LEG, over at least
                    #: one alternative it could actually price. That is
                    #: "nothing on offer is better than waiting", not an
                    #: error. Acting here anyway would be taking a
                    #: decision the one comparison declined to take.
                    comp["why"] = "RANKED_HOLD"
                elif not (PRICE_MIN <= cprice <= PRICE_MAX) or cprice <= ZERO:
                    comp["why"] = "PRICE_OUT_OF_RANGE"
                elif cavg + cprice > _cpc:
                    comp["why"] = "PAIR_ABOVE_TARGET"
                elif cqty <= ZERO:
                    comp["why"] = "QTY_BELOW_MIN"
                elif already:
                    #: A completion from an earlier step is still working,
                    #: so the cheap rung on that side must STILL not be
                    #: queued beside it -- the double-buy does not care
                    #: which step placed the expensive leg.
                    pending = [o for o in want
                               if o.get("op") == "PLACE"
                               and o.get("side") == cside
                               and not _is_completion_rung(o["price"])]
                    for o in pending:
                        want.remove(o)
                        room += o["price"] * o["qty"]
                    comp["withdrew_pending_rungs"] = [str(o["price"])
                                                      for o in pending]
                    comp["why"] = "COMPLETION_ALREADY_WORKING"
                elif _unified and not (
                        cx["cross"] and (_rank_choice is None or str(
                            _rank_choice).startswith("TAKER"))):
                    #: UNIFIED: the maker completion IS the light side's
                    #: best-bid leg, sized once above. No second order.
                    comp["why"] = "UNIFIED_MAKER_VIA_LEG"
                elif cprice * cqty > room:
                    comp["why"] = "NO_EXPOSURE_ROOM"
                else:
                    #: CANCEL THE CHEAP OPPOSITE RUNG FIRST. Every resting
                    #: order on the side we are about to buy expensively is
                    #: withdrawn by exact id, so the window cannot buy that
                    #: side twice. A rung with no readable id cannot be
                    #: withdrawn, and completing beside it would re-create
                    #: the 1925z defect, so that refuses instead.
                    #: `_read_resting` refuses the whole decision when any
                    #: resting order lacks an id, so every entry in `rest`
                    #: is cancellable by exact id here and no
                    #: un-withdrawable rung can reach this point.
                    stale = [o for o in rest if o["side"] == cside
                             and (o.get("reason") != "STRADDLE_COMPLETION"
                                  if _unified else
                                  not _is_completion_rung(o["price"]))]
                    if True:
                        #: A rung queued THIS step is withdrawn before it is
                        #: ever sent -- the straddle loop above runs first,
                        #: so without this the same decision would place the
                        #: cheap rung and the completion together, which is
                        #: the 1925z defect created in one step instead of
                        #: two. Cancelling an id we have not sent is not
                        #: possible, so it is dropped rather than cancelled.
                        pending = [o for o in want
                                   if o.get("op") == "PLACE"
                                   and o.get("side") == cside
                                   and (_unified
                                        or not _is_completion_rung(
                                            o["price"]))]
                        for o in pending:
                            want.remove(o)
                            room += o["price"] * o["qty"]
                        comp["withdrew_pending_rungs"] = [str(o["price"])
                                                          for o in pending]
                        for o in stale:
                            want.append({"op": "CANCEL", "id": o["id"]})
                        comp["cancelled_cheap_rungs"] = [o["id"] for o in stale]
                        #: LIFT A CHEAPER OFFER, OR REST AT THE CEILING.
                        #: `cprice` is the budget ceiling. If the offer on
                        #: this side is already cheaper than the ceiling by
                        #: more than the taker fee, buying it outright is
                        #: the same side in the same size at a strictly
                        #: lower ALL-IN price with certainty, instead of a
                        #: resting bid that can only be hit on the way
                        #: down. Every refusal keeps today's resting
                        #: completion exactly as it was.
                        c_px, c_only = cprice, True
                        #: A RANKED TAKER CHOICE IS A REQUEST, NOT A
                        #: PERMISSION. `_completion_cross` still has to
                        #: find the offer strictly cheaper all-in than
                        #: resting, the envelope still has to grant
                        #: taker_allowed, and the adapter's
                        #: `completion_taker_fault` still re-verifies
                        #: against the live book with its own depth
                        #: haircut, slippage charge and notional cap.
                        #: Conversely a ranked MAKER_COMPLETE is NOT
                        #: allowed to cross, whatever the dominance test
                        #: says, because crossing was not the action that
                        #: was ranked.
                        _wants_taker = (_rank_choice is None
                                        or str(_rank_choice).startswith(
                                            "TAKER"))
                        if cx["cross"] and _wants_taker:
                            comp["cross"] = True
                            c_px, c_only = cx["limit_dec"], False
                        elif cx["cross"] and not _wants_taker:
                            comp["cross_why"] = "RANKED_MAKER_COMPLETE"
                        if c_only and c_cap_px is not None:
                            #: maker path only. A crossing taker limit is
                            #: already bounded by the ceiling and was
                            #: separately authorized; this touches neither.
                            comp["maker_capped_from"] = str(c_px)
                            comp["maker_cap_why"] = "CEILING_CROSSED_THE_OFFER"
                            c_px = c_cap_px
                            comp["price"] = str(c_px)
                            comp["pair_cost"] = str(cavg + c_px)
                        #: ROOM IS CHARGED AT THE CEILING EITHER WAY. A
                        #: crossing limit is bounded by the ceiling by
                        #: construction, so the ceiling remains a valid
                        #: upper bound on what this order can spend and
                        #: the exposure check above does not change
                        #: meaning when crossing is on.
                        room -= cprice * cqty
                        want.append(_place(cside, c_px, cqty,
                                           "STRADDLE_COMPLETION",
                                           post_only=c_only))
                        comp["price"] = str(c_px)
                        comp["pair_cost"] = str(cavg + c_px)
                        comp["why"] = None
                        why_s = ("STRADDLE_COMPLETING_CROSS" if cx["cross"]
                                 else "STRADDLE_COMPLETING")
        #: 1b. THE SECOND STRATEGY, AND THE ONE CHOICE BETWEEN THEM.
        #:
        #: `want` and `room` already carry everything the straddle
        #: decided THIS step, including a completion and the cheap rungs
        #: it cancelled or withdrew. So the late favourite is offered the
        #: room that is genuinely left, and the arbiter compares two
        #: fully-formed plans rather than two wishes.
        #:
        #: A COMPLETION IN FLIGHT STANDS THE LATE FAVOURITE DOWN
        #: ENTIRELY. The completion buys the side OPPOSITE our unmatched
        #: leg; the favourite may be that same side. Letting both run
        #: could buy one side twice in one step -- the 1925z defect in a
        #: new costume -- and a pair is worth more than this candidate
        #: anyway. So the straddle's plan is returned untouched and the
        #: reason is recorded.
        #: ---------------- UNIFIED LOCK PROTECTION, over ALL fill states.
        _lock = {"on": _unified}
        if _unified:
            _lock.update(_lock_protect(inv, rest, _pend, want, params))
            for o in _lock.pop("_drop"):
                want.remove(o)
                room += o["price"] * o["qty"]
            for oid in _lock["cancelled"]:
                want.append({"op": "CANCEL", "id": oid})
        #: ---------------- NO AVERAGING DOWN (default off: None).
        _navd = {"on": False}
        _navd_tol = _dec(params.straddle_no_avg_down_tol) \
            if params.straddle_no_avg_down_tol is not None else None
        if _navd_tol is not None and _navd_tol.is_finite() \
                and _navd_tol >= ZERO:
            _navd = _no_avg_down(inv, rest, _pend, want, last_fill_px,
                                 _navd_tol, _dec(getattr(params, "qty_step",
                                                         None)) or min_qty,
                                 min_qty)
            for o in _navd.pop("_drop", []):
                want.remove(o)
                room += o["price"] * o["qty"]
            for o, q in _navd.pop("_trim", []):
                room += o["price"] * (o["qty"] - q)
                o["qty"] = q
            for oid in _navd.get("cancelled", []):
                want.append({"op": "CANCEL", "id": oid})
        #: ---------------- LATE-EXTENSION CUTOFF (default off: None).
        #: Applied AFTER the guard, on what the guard left: orders the guard
        #: cancelled this step are cancels in flight here and are counted.
        _late_x = {"on": False}
        _lx_c = params.straddle_extend_cutoff_s
        if _lx_c is not None:
            try:
                _lx_c = float(_lx_c)
            except (TypeError, ValueError):
                _lx_c = 0.0                    # unreadable: strictest
            if not (_lx_c == _lx_c) or _lx_c < 0:
                _lx_c = 0.0
            if t >= _lx_c:
                _late_x = _no_avg_down(inv, rest, _pend, want,
                                       {UP: ONE, DOWN: ONE}, ZERO,
                                       _dec(getattr(params, "qty_step",
                                                    None)) or min_qty,
                                       min_qty)
                _late_x["cutoff_s"] = _lx_c
                for o in _late_x.pop("_drop", []):
                    want.remove(o)
                    room += o["price"] * o["qty"]
                for o, q in _late_x.pop("_trim", []):
                    room += o["price"] * (o["qty"] - q)
                    o["qty"] = q
                for oid in _late_x.get("cancelled", []):
                    want.append({"op": "CANCEL", "id": oid})
            else:
                _late_x = {"on": False, "cutoff_s": _lx_c,
                           "why": "BEFORE_CUTOFF"}
        #: ---------------- COMPLETION DEPTH CAP (default off: None).
        _cdc: Dict[str, Any] = {"on": False}
        _cd_k = params.straddle_completion_max_depth_ticks
        if _cd_k is not None:
            try:
                _cd_k = int(_cd_k)
            except (TypeError, ValueError):
                _cd_k = 0                      # unreadable: strictest
            if isinstance(params.straddle_completion_max_depth_ticks,
                          bool) or _cd_k < 0:
                _cd_k = 0
            _cd_lim = {UP: bid - _cd_k * PRICE_MIN,
                       DOWN: (ONE - ask) - _cd_k * PRICE_MIN}

            def _cd_deep(o):
                s_ = o.get("side")
                if s_ not in SIDES or o.get("reason") == RECOVERY_REASON:
                    return False
                if o.get("intent", "BUY") != "BUY":
                    return False
                if not inv[s_][0] < inv[_other(s_)][0]:
                    return False                # completes only
                px = _dec(o.get("price"))
                return px is not None and px < _cd_lim[s_]
            _cd_drop, _cd_cx = [], []
            for o in [o for o in want if o.get("op", "PLACE") == "PLACE"]:
                if _cd_deep(o):
                    want.remove(o)
                    room += _dec(o["price"]) * _dec(o["qty"])
                    _cd_drop.append("%s@%s:%s" % (o["side"], o["price"],
                                                  o["qty"]))
            _cd_planned = {o.get("id") for o in want
                           if o.get("op") == "CANCEL"}
            for o in rest:
                if (o.get("id") is not None and not o.get("cancel_pending")
                        and o["id"] not in _cd_planned and _cd_deep(o)):
                    want.append({"op": "CANCEL", "id": o["id"]})
                    _cd_cx.append(o["id"])
            _cdc = {"on": True, "max_depth_ticks": _cd_k,
                    "limit": {s_: str(_cd_lim[s_]) for s_ in SIDES},
                    "dropped": _cd_drop, "cancelled": _cd_cx}
        late = {"ok": False, "reason": "NOT_EVALUATED"}
        arb = None
        #: PREFIX, NOT EQUALITY. A crossing completion reports
        #: STRADDLE_COMPLETING_CROSS, and matching the resting spelling
        #: alone would have let the late favourite run beside it -- the
        #: 1925z double-buy this very branch exists to prevent, re-created
        #: by a string comparison. Both spellings stand it down.
        completing = (str(why_s or "").startswith("STRADDLE_COMPLETING")
                      or comp.get("why") == "COMPLETION_ALREADY_WORKING")
        if completing:
            late = {"ok": False, "reason": "COMPLETION_IN_FLIGHT"}
        else:
            late = LF.evaluate(
                p_up=p_up, p_age_s=p_age_s,
                t_in_window_s=t, window_s=params.window_s,
                book={"bid": bid, "ask": ask,
                      "bid_shares": (book or {}).get("bid_shares"),
                      "ask_shares": (book or {}).get("ask_shares")},
                inventory={s_: {"qty": inv[s_][0], "cost": inv[s_][1]}
                           for s_ in SIDES},
                resting=rest,
                room_usd=max(ZERO, room),
                loss_room_usd=loss_room_usd,
                clip_usd=params.late_favorite_clip_usd,
                fee_per_share=params.late_favorite_fee_per_share,
                min_edge_per_share=params.late_favorite_min_edge_per_share,
                late_window_s=params.late_favorite_window_s)
            arb = AR.choose(
                straddle_orders=want, completion_order=None,
                completion_ev_usd=None, late=late,
                continuation_usd=params.late_favorite_continuation_usd,
                handoff_margin_usd=params.late_favorite_handoff_margin_usd)
            #: THE ARBITER'S CHOICE IS WHAT GETS EMITTED. On a HANDOFF
            #: that is the cancel ALONE: `deferred_order` is deliberately
            #: left unsent, and a later step places it once `rest` no
            #: longer shows the cancelled id -- the executor's
            #: venue-confirmed view, not a hope.
            want = list(arb["orders"]) + list(arb["cancels"])
            if arb["action"] == AR.HANDOFF:
                why_s = "LATE_FAVORITE_HANDOFF"
            elif arb["why"] == "STRADDLE_AND_LATE_FAVORITE":
                why_s = "STRADDLE_AND_LATE_FAVORITE"
        #: NAME THE CONSTRAINT ON THE ACTION THAT MATTERED MOST.
        #:
        #: When inventory is lopsided the order worth having is the one
        #: on the LIGHT side: it reduces unmatched exposure and completes
        #: the pair. If that side was refused, its reason is the binding
        #: one, whatever the heavy side happened to say last. In live
        #: window 1930z the heavy side's UNMATCHED_CEILING was reported
        #: while the light side's COMPLETE_BUDGET_EXHAUSTED -- the
        #: refusal that actually stopped the pair completing -- sat only
        #: in `refused`.
        #: one CANCEL per id: the requote pass and the completion block can
        #: both decide to withdraw the same leg.
        _seen_c, _dedup = set(), []
        for o in want:
            if o.get("op") == "CANCEL":
                if o.get("id") in _seen_c:
                    continue
                _seen_c.add(o.get("id"))
            _dedup.append(o)
        want = _dedup
        if not [o for o in want if o.get("op") == "PLACE"]:
            _light = None
            if inv[UP][0] != inv[DOWN][0]:
                _light = UP if inv[UP][0] < inv[DOWN][0] else DOWN
            if _light is not None and _side_why.get(_light):
                why_s = _side_why[_light]
        #: ---------------- DYNAMIC ACTION EVALUATION (evaluation only).
        _aev = None
        if params.action_eval is True:
            try:
                _work = [o for o in rest if o.get("side") in SIDES] + [
                    o for o in want if o.get("op", "PLACE") == "PLACE"
                    and o.get("intent", "BUY") == "BUY"
                    and o.get("side") in SIDES]
                _fl = trajectory_floor(inv, rest, params)
                _aev = AV.evaluate(
                    inv=inv, book=book, working=_work, t=float(t),
                    limits={"side_cap_usd": params.straddle_max_side_usd,
                            "unmatched_cap_usd":
                                params.straddle_max_unmatched_usd,
                            "window_loss_usd":
                                params.straddle_max_window_loss_usd},
                    static={"pair_cap": (
                                _dec(params.straddle_max_completed_pair_cost)
                                or _dec(params.straddle_trajectory_pair_cost)),
                            "floor": _fl,
                            "anchors": (last_fill_px
                                        if params.straddle_no_avg_down_tol
                                        is not None else None),
                            "cutoff_s": params.straddle_extend_cutoff_s,
                            "clip": qty},
                    p_model=_dec(p_up) if p_up is not None else None,
                    model=params.action_eval_model)
            except Exception as exc:                   # noqa: BLE001
                #: evaluation only: a failure here never touches the plan
                _aev = {"error": type(exc).__name__}
        ev_s = {"completion": comp,
                "side_refusals": dict(_side_why),
                "one_sided": dict(_one_sided),
                "heavy_underdog": dict(_hu),
                "unified_lock": dict(_lock),
                **({"no_avg_down": dict(_navd)} if _navd.get("on") else {}),
                **({"late_extend_cutoff": dict(_late_x)}
                   if "cutoff_s" in _late_x else {}),
                **({"action_eval": _aev} if _aev is not None else {}),
                **({"completion_depth_cap": dict(_cdc)}
                   if _cdc.get("on") else {}),
                **({"open_offset": dict(_oo_rep)} if _oo_k else {}),
                "position_economics": dict(_position),
                "pacing": dict(_pacing),
                "pair_completion": dict(_pair_plan),
                "payoff_sizing": dict(_sizing),
                "completion_reserve": _reserve,
                "book_relative": {
                    "on": _bookrel,
                    "pair_ceiling": None if _pceil is None else str(_pceil),
                    "join_ticks": int(params.straddle_join_ticks or 0),
                    "fill_model_measured": bool(
                        params.straddle_fill_model_measured),
                    "quotes": {k: str(v) for k, v in _bk.items()
                               if v is not None},
                    "pair_quote_cost": (
                        None if (not _bk or any(v is None
                                                for v in _bk.values()))
                        else str(sum(_bk.values()))),
                    "why": _bk_why},
                "entry_ev": {"rungs": ev_rungs,
                             "rates": {
                                 "p_pair_natural": (
                                     None if params.straddle_p_pair_natural
                                     is None else
                                     str(params.straddle_p_pair_natural)),
                                 "p_complete": (
                                     None if params.straddle_p_complete is None
                                     else str(params.straddle_p_complete)),
                                 "p_lone_win": (
                                     None if params.straddle_p_lone_win is None
                                     else str(params.straddle_p_lone_win)),
                                 "fee_per_share":
                                     str(params.straddle_fee_per_share),
                                 "min_ev_per_share":
                                     str(params.straddle_min_ev_per_share)}},
                "late_favorite": {k: v for k, v in late.items()
                                  if k != "order"},
                "arbiter": None if arb is None else {
                    "action": arb["action"], "why": arb["why"],
                    "evaluation": arb["evaluation"],
                    "deferred_order": (
                        None if not arb.get("deferred_order") else
                        {"side": arb["deferred_order"]["side"],
                         "price": str(arb["deferred_order"]["price"]),
                         "qty": str(arb["deferred_order"]["qty"])})},
                "entry": {"why": why_s, "price": str(_sx), "qty": str(qty),
                          "room_usd": str(max(ZERO, room)),
                          "cap_usd": str(_cap),
                          "rungs": [str(r) for r in _rungs],
                          "ladder_cost_one_side": str(ladder * qty),
                          "pair_cost_if_both_fill": str(2 * _sx)}}
        #: ---------------- OPT-IN LOSS RECOVERY. Skipped entirely when
        #: OFF (the default), so every OFF decision is unchanged. It runs
        #: after everything else has planned this step, so it sees every
        #: order that can still fill, and it only adds one bounded order
        #: (or a cancel) and removes this step's other PLACEs on its side.
        if params.straddle_recovery_mode != RECOVERY_OFF:
            try:
                _rp = recovery_plan(
                    inv=inv, resting=list(rest) + list(_pend), want=want,
                    bid=bid, ask=ask, book=book, t=t, params=params,
                    history=recovery_history,
                    caps={"cap": _cap,
                          "side_cap": recovery_side_cap(params, t),
                          "unm_cap": (_dec(params.straddle_max_unmatched_usd)
                                      or ZERO),
                          "wl_cap": (_dec(params.straddle_max_window_loss_usd)
                                     or ZERO)})
            except Exception as _e:                        # noqa: BLE001
                #: FAIL CLOSED: a recovery that cannot be computed adds
                #: nothing and removes nothing
                _rp = {"mode": params.straddle_recovery_mode,
                       "action": "NONE", "orders": [], "drop_side": None,
                       "why": "RECOVERY_ERROR:%s" % type(_e).__name__}
            if _rp.get("drop_side"):
                _dropped = [o for o in want if o.get("op") == "PLACE"
                            and o.get("side") == _rp["drop_side"]
                            and o.get("reason") != RECOVERY_REASON]
                want = [o for o in want if not any(o is d for d in _dropped)]
                _rp["dropped_places"] = len(_dropped)
            want = list(want) + list(_rp["orders"])
            ev_s["recovery"] = {k: v for k, v in _rp.items()
                                if k != "orders"}
            if _rp["action"].startswith("PLACE_"):
                why_s = _rp["why"]
        #: LAST LINE OF DEFENCE for the straddle branch: a crossing order
        #: leaves only as a completion under a crossing grant.
        if any(o.get("op") == "PLACE"
               and not _crossing_admitted(o, params) for o in want):
            return _result(HOLD_OR_SKIP, "TAKER_ORDER_SUPPRESSED", [],
                           ev_s, exp_s)
        return _result(OPEN_FAVORITE if want else HOLD_OR_SKIP,
                       why_s, want, ev_s, exp_s)

    # 2. Probability and favorite.
    if p_up is None:
        p, source = (bid + ask) / 2, "BOOK"
    else:
        p = _dec(p_up)
        if p is None:
            return hold("P_UP_UNREADABLE", cancel=True)
        p, source = min(ONE, max(ZERO, p)), (p_source if p_source is not None else "CALLER")
    independent = source != "BOOK"
    fav = UP if p >= HALF else DOWN
    prob = {UP: p, DOWN: ONE - p}
    quote = {UP: {"bid": bid, "ask": ask}, DOWN: {"bid": ONE - ask, "ask": ONE - bid}}
    fav_bid = quote[fav]["bid"]

    def priced(x):
        return PRICE_MIN <= x <= PRICE_MAX

    # 3. Entry price and its value after the adverse-selection allowance.
    #    ACCUMULATE rests `accumulate_depth_ticks` below the bid (0 = join
    #    it); EDGE_GATED keeps its own `depth_ticks`.
    _ticks = (params.accumulate_depth_ticks if accumulate
              else params.depth_ticks)
    target = _floor_to(fav_bid - _ticks * tick, tick)

    def ev_at(side, price):
        return prob[side] - price - params.adverse_selection_per_share

    late = t >= params.no_new_entry_after_s

    def complement_depth_block(side):
        """Why a FIRST LEG on `side` is refused for want of a complement
        book, or None. Off when `min_complement_shares` is 0.

        The complement of UP is bought from the DOWN book, whose depth is
        the UP side's BID depth, and vice versa -- the same identity the
        rest of this module uses for prices. Unreadable depth refuses:
        a book we cannot measure is not a book we can rely on completing
        against.
        """
        need = _dec(params.min_complement_shares)
        if need is None or need <= ZERO:
            return None
        avail = (book or {}).get("bid_shares") if side == UP \
            else (book or {}).get("ask_shares")
        got = _dec(avail)
        if got is None:
            return "COMPLEMENT_DEPTH_UNREADABLE"
        if got < need:
            return "COMPLEMENT_DEPTH_SHORT"
        return None

    def entry_block(price, side=None):
        """Why a favorite entry at `price` is refused, or None.

        ACCUMULATE judges the band on `price` -- what this order pays --
        and applies NO edge gate. EDGE_GATED is unchanged: the band on the
        touch, and the adverse-selection edge test.
        """
        if late:
            return "ENTRY_WINDOW_CLOSED"
        cd = complement_depth_block(side if side is not None else fav)
        if cd:
            return cd
        banded = price if accumulate else fav_bid
        if not (params.band_lo <= banded <= params.band_hi):
            return "OUT_OF_BAND"
        if not priced(price):
            return "PRICE_OUT_OF_RANGE"
        if not accumulate and ev_at(fav, price) < params.min_edge_per_share:
            return "EV_BELOW_MIN"
        return None

    # Hedge geometry: the unmatched side is `held`, the hedge buys the other.
    # With `hedge_enabled` False there is no hedge at all: no leg is read as
    # one, none is priced, and none is ever chosen.
    held, unmatched = exp["unmatched_side"], exp["unmatched_qty"]
    if not params.hedge_enabled:
        held, unmatched = None, ZERO
    hedge_side = _other(held) if held else None
    avg_held = inv[held][1] / inv[held][0] if held else None
    hedge_price = _floor_to(quote[hedge_side]["bid"], tick) if held else None
    flipped = bool(held) and prob[held] < HALF - params.flip_margin

    def hedge_block(price):
        """Why a hedge at `price` is refused, or None."""
        pair = avg_held + price
        if pair > params.hard_pair_ceiling:
            return "PAIR_ABOVE_CEILING"
        if pair <= params.hedge_target_pair or flipped:
            return None
        return "PAIR_ABOVE_TARGET"

    # 4./5. Review what is resting: keep only what would be placed again now.
    cancels, review, kept = [], [], []
    kept_hedge_qty = ZERO
    kept_entries = 0
    #: an ACCUMULATE entry tracks the touch exactly: one tick of drift means
    #: paying over the bid (filled by a seller on the way down) or sitting
    #: behind it (never reached). EDGE_GATED keeps its one-tick tolerance.
    drift_tol = ZERO if accumulate else tick
    for o in rest:
        purpose, why = None, None
        on_hedge, on_fav = bool(held) and o["side"] == hedge_side, o["side"] == fav
        if o["age_s"] > params.quote_ttl_s:
            why = "TTL_EXPIRED"
        elif not on_hedge and not on_fav:
            why = "WRONG_SIDE"
        else:
            if on_hedge:
                if abs(o["price"] - hedge_price) > tick:
                    why = "PRICE_DRIFT"
                elif hedge_block(o["price"]) is not None:
                    why = hedge_block(o["price"])
                elif kept_hedge_qty + o["qty"] > unmatched:
                    why = "HEDGE_EXCEEDS_UNMATCHED"
                else:
                    purpose = "HEDGE"
                    kept_hedge_qty += o["qty"]
            if purpose is None and on_fav:
                if abs(o["price"] - target) > drift_tol:
                    why = "PRICE_DRIFT"
                elif entry_block(o["price"], o["side"]) is not None:
                    why = entry_block(o["price"], o["side"])
                elif (accumulate and
                      kept_entries >= int(params.max_resting_entries)):
                    why = "MAX_RESTING_ENTRIES"
                else:
                    purpose, why = "ENTRY", None
                    kept_entries += 1
        if purpose is None:
            cancels.append({"op": "CANCEL", "id": o["id"]})
        else:
            kept.append(dict(o, purpose=purpose))
        review.append({"id": o["id"], "side": o["side"], "price": o["price"],
                       "purpose": purpose, "verdict": "KEEP" if purpose else "CANCEL",
                       "why": why})

    total = exp["total_exposure_usd"]   # counts orders being cancelled: a cancel can lose the race

    # 6. Hedge the unmatched leg. May use the hedge reserve.
    hedge = {"chosen": False,
             "why": ("HEDGING_DISABLED" if not params.hedge_enabled
                     else "NO_UNMATCHED_INVENTORY")}
    if held:
        pair = avg_held + hedge_price
        # Everything already working on the hedge side counts, cancelled or not.
        working = sum((o["qty"] for o in rest if o["side"] == hedge_side), ZERO)
        need = unmatched - working
        room = params.max_exposure_usd - total
        can_afford = room / hedge_price if hedge_price > 0 and room > 0 else ZERO
        h_qty = _floor_qty(min(need, can_afford), params)
        hedge = {"held_side": held, "side": hedge_side, "price": hedge_price,
                 "qty": h_qty, "pair_cost": pair, "avg_held_cost": avg_held,
                 "unmatched_qty": unmatched, "already_working_qty": working,
                 "p_held": prob[held], "flipped": flipped,
                 "ev_per_share": ev_at(hedge_side, hedge_price),
                 "room_usd": room, "chosen": False}
        if not priced(hedge_price):
            hedge["why"] = "PRICE_OUT_OF_RANGE"
        elif hedge_block(hedge_price) is not None:
            hedge["why"] = hedge_block(hedge_price)
        elif need <= 0:
            hedge["why"] = "HEDGE_ALREADY_WORKING"
        elif _floor_qty(need, params) < min_qty:
            hedge["why"] = "QTY_BELOW_MIN"
        elif h_qty < min_qty:
            hedge["why"] = "NO_EXPOSURE_ROOM"
        else:
            hedge["chosen"] = True
            hedge["why"] = ("PAIR_AT_OR_BELOW_TARGET" if pair <= params.hedge_target_pair
                            else "FAVORITE_FLIPPED_PAIR_WITHIN_CEILING")

    # 7. Exit: sell the unmatched leg when the bid pays more than it is worth.
    if not params.taker_allowed:
        exit_ = {"blocked": "TAKER_DISABLED", "chosen": False, "why": "TAKER_DISABLED"}
    elif not held:
        exit_ = {"chosen": False, "why": "NO_UNMATCHED_INVENTORY"}
    else:
        x_price = _floor_to(quote[held]["bid"], tick)
        fee = params.taker_fee_coef * x_price * (ONE - x_price)
        x_qty = _floor_qty(unmatched, params)
        exit_ = {"side": held, "price": x_price, "qty": x_qty,
                 "taker_fee_per_share": fee, "net_per_share": x_price - fee,
                 "value_per_share": prob[held],
                 "ev_per_share": x_price - fee - prob[held], "chosen": False}
        if hedge["chosen"]:
            exit_["why"] = "HEDGE_TAKES_PRIORITY"
        elif not priced(x_price):
            exit_["why"] = "PRICE_OUT_OF_RANGE"
        elif x_qty < min_qty:
            exit_["why"] = "QTY_BELOW_MIN"
        elif x_price - fee > prob[held] + params.min_edge_per_share:
            exit_["chosen"], exit_["why"] = True, "BID_NET_OF_FEE_ABOVE_VALUE"
        else:
            exit_["why"] = "BID_NOT_ABOVE_VALUE"

    # 8. Open or add to the favorite. Entries may not touch the hedge reserve.
    kind = ADD_FAVORITE if inv[fav][0] > 0 else OPEN_FAVORITE
    if params.clip_shares is not None:
        _cs = _dec(params.clip_shares)
        e_qty = (_floor_qty(_cs, params)
                 if _cs is not None and _cs > 0 else D("0.00"))
    else:
        e_qty = (_floor_qty(params.clip_usd / target, params)
                 if target > 0 else D("0.00"))
    notional = target * e_qty
    if params.reserve_mode == "COMPLETION":
        res = completion_reserve(inv, rest, params, add_side=fav,
                                 add_price=target, add_qty=e_qty)
        entry_cap = params.max_exposure_usd - res["usd"]
    elif params.reserve_mode == "NONE":
        res = None
        entry_cap = params.max_exposure_usd
    elif params.reserve_mode == "FIXED":
        res = None
        entry_cap = params.max_exposure_usd - params.hedge_reserve_usd
    else:                                   # unreachable: checked above
        return hold("PARAMS_UNREADABLE", cancel=True)
    entry = {"kind": kind, "side": fav, "fav_bid": fav_bid, "price": target,
             "qty": e_qty, "p_side": prob[fav], "ev_per_share": ev_at(fav, target),
             "min_edge_per_share": params.min_edge_per_share,
             "notional_usd": notional, "room_usd": entry_cap - total,
             "reserve_mode": params.reserve_mode,
             "completion_reserve_usd": None if res is None else res["usd"],
             "cap_usd": params.max_exposure_usd,
             "entry_mode": params.entry_mode,
             "resting_entries": kept_entries,
             "max_resting_entries": (int(params.max_resting_entries)
                                     if accumulate else 1),
             "chosen": False}
    block = entry_block(target)
    if block is None:
        # EDGE_GATED allows one entry at a time. ACCUMULATE allows
        # `max_resting_entries`, which is what "repeated small maker orders
        # while capacity remains" needs: the cap, not a count of one, is
        # what should stop it.
        if accumulate:
            if kept_entries >= int(params.max_resting_entries):
                block = "MAX_RESTING_ENTRIES"
        elif any(o["side"] == fav for o in kept):
            block = "ENTRY_ALREADY_RESTING"
    if block is None and e_qty < min_qty:
        block = "QTY_BELOW_MIN"
    if block is None and total + notional > entry_cap:
        block = "NO_EXPOSURE_ROOM"
    if block is None and (hedge["chosen"] or exit_["chosen"]):
        block = "HEDGE_TAKES_PRIORITY" if hedge["chosen"] else "EXIT_TAKES_PRIORITY"
    entry["chosen"], entry["why"] = block is None, block or "EV_AND_ROOM_OK"

    evaluation = {"independent_estimate": independent, "t_in_window_s": t,
                  "entry_window_open": not late, "quotes": quote,
                  "entry": entry, "hedge": hedge, "exit": exit_, "resting": review}

    def done(action, why, orders):
        # Last line of defence: nothing non-post-only or off-grid leaves here.
        for o in orders:
            if o["op"] == "PLACE":
                if not _crossing_admitted(o, params):
                    return _result(HOLD_OR_SKIP, "TAKER_ORDER_SUPPRESSED", list(cancel_all),
                                   evaluation, exp, fav, p, source)
                if not priced(o["price"]) or o["qty"] < min_qty:
                    return _result(HOLD_OR_SKIP, "ORDER_OUT_OF_RANGE", list(cancel_all),
                                   evaluation, exp, fav, p, source)
                #: AND AGAINST THE VENUE'S OWN GRID, when we were required
                #: to verify it. The checks above use `params`; this one
                #: uses what the venue said. It REFUSES the decision rather
                #: than resizing the order: rounding a sub-minimum quantity
                #: up to the minimum is how a penny intent becomes a
                #: ten-penny order, so nothing here rounds at all.
                if _vspec is not None:
                    _vbad = VC.check_order(o["price"], o["qty"], _vspec)
                    if _vbad:
                        return _result(HOLD_OR_SKIP, "VENUE_%s" % _vbad,
                                       list(cancel_all), evaluation, exp,
                                       fav, p, source)
        return _result(action, why, orders, evaluation, exp, fav, p, source)

    if hedge["chosen"]:
        order = _place(hedge_side, hedge_price.quantize(tick), h_qty, hedge["why"])
        return done(HEDGE_UNDERDOG, hedge["why"], cancels + [order])
    if exit_["chosen"]:
        # Selling the leg leaves nothing to hedge or add to: clear the book too.
        order = _place(held, exit_["price"].quantize(tick), exit_["qty"], exit_["why"],
                       post_only=False, intent="SELL")
        return done(EXIT_OR_FLIP, exit_["why"], list(cancel_all) + [order])
    if entry["chosen"]:
        # the lowest free slot, which is simply how many entries are
        # already resting: the same state decides the same slot, so a
        # replayed decision is still recognised as the same intent.
        order = _place(fav, target.quantize(tick), e_qty, kind,
                       slot=(kept_entries if accumulate else 0))
        return done(kind, entry["why"], cancels + [order])
    if cancels:
        reasons = sorted({r["why"] for r in review if r["verdict"] == "CANCEL"})
        return done(REPRICE, "+".join(reasons), cancels)
    # 9. Nothing to do: the entry's binding reason is the reason.
    return done(HOLD_OR_SKIP, entry["why"], [])


# ============================================================ accumulation
#
# GENUINE INVENTORY-AWARE SAME-SIDE ACCUMULATION (owner #251 7541577569;
# default off). Runs ONLY when the executor hands `decide` an accumulation
# arm whose `on` is True, which happens only in the ACCUMULATION windows of
# an alternating campaign document (see l5_behaviour_probe
# `accumulation_arm`). With no arm -- every existing caller -- `decide` is
# byte-for-byte what it was.
#
# It can only ADD one post-only BUY on a side we already hold (an EXTEND)
# and CANCEL our own resting accumulation order by its exact id. It never
# touches the core decision's orders, never pairs, never crosses: the taker
# alternative is computed and logged, and is never an order. Every add is
# judged on the WHOLE window: inventory, every resting order (cancel-pending
# included) and every PLACE the core decision queued this step, all assumed
# able to fill. The existing caps (side, unmatched, window loss, exposure)
# and the step's loss room bind as ceilings here, and the executor's own
# gates (max live orders, reservation, $85 ceiling, arming, watchdog) are
# applied again downstream, unchanged.

ACCUM_REASON = "ACCUMULATE_EXTEND"
#: the envelope strategy an accumulation order is attributed to and must be
#: authorized for (`l5_persistent_mode.may_submit`)
ACCUM_STRATEGY = "ACCUMULATE"
#: a core decision with one of these `why` prefixes is a fault or a stop:
#: accumulation never runs on top of it (it only withdraws its own order)
ACCUM_BLOCKING_WHY = (
    "PARAMS_UNREADABLE", "BOOK_", "TIME_UNREADABLE", "WINDOW_OVER",
    "INVENTORY_UNREADABLE", "RESTING_UNREADABLE", "FILL_MODEL_UNMEASURED",
    "VENUE_CONSTRAINTS_", "P_UP_UNREADABLE", "CONTROLLER_",
    "VENUE_", "HALT", "TAKER_ORDER_SUPPRESSED", "ORDER_OUT_OF_RANGE")


def _own_accum_ids(resting: Any) -> List[Any]:
    """Exact ids of our own resting accumulation orders, read defensively
    from the raw resting list (works even when it is otherwise unreadable)."""
    out = []
    for o in resting if isinstance(resting, (list, tuple)) else []:
        if isinstance(o, dict) and o.get("reason") == ACCUM_REASON \
                and o.get("id") is not None:
            out.append(o["id"])
    return out


def accumulation_blocked(res: Dict[str, Any], *, t_in_window_s: Any,
                         resting: Any, params: "Params") -> Optional[str]:
    """Why accumulation may not run on top of the core result, or None."""
    why = str(res.get("why") or "")
    if any(why.startswith(p) for p in ACCUM_BLOCKING_WHY):
        return "ACCUM_CORE_BLOCKED:%s" % why[:48]
    t = _num(t_in_window_s)
    if t is None or t < 0:
        return "ACCUM_CLOCK_UNREADABLE"
    if t >= float(params.no_new_entry_after_s):
        return "ACCUM_PAST_NO_NEW_ENTRY"
    rest_ids = [o.get("id") for o in resting
                if isinstance(o, dict)] if isinstance(resting, (list, tuple)) \
        else []
    cids = {o.get("id") for o in (res.get("orders") or [])
            if isinstance(o, dict) and o.get("op") == "CANCEL"}
    if rest_ids and set(rest_ids) <= cids and not any(
            isinstance(o, dict) and o.get("op") == "PLACE"
            for o in (res.get("orders") or [])):
        return "ACCUM_CORE_CANCELLING_HOLD"
    return None


def accumulation_withdraw(res: Dict[str, Any], *, resting: Any,
                          why: str) -> Dict[str, Any]:
    """`res` plus a CANCEL, by exact id, of each of our own resting
    accumulation orders the result does not already cancel. Nothing else."""
    out = dict(res)
    orders = list(out.get("orders") or [])
    have = {o.get("id") for o in orders
            if isinstance(o, dict) and o.get("op") == "CANCEL"}
    ids = [i for i in _own_accum_ids(resting) if i not in have]
    for i in ids:
        orders.append({"op": "CANCEL", "id": i, "reason": "ACCUM_STOP"})
    out["orders"] = orders
    ev = dict(out.get("evaluation") or {})
    ev["accumulation"] = _accum_trace(action="CANCEL" if ids else "NONE",
                                      why=why, cancelled=ids)
    out["evaluation"] = ev
    return out


#: RESIDUAL STOP (2026-12-11; DEFAULT OFF). L5_BTC5M_WINWIN_RESID_STOP_QTY=X
#: refuses any Win-Win accumulation add (directional / open / extend) on a
#: side whose unmatched quantity -- own side qty minus other side qty, both
#: counting held inventory AND every resting order (queued core PLACEs too)
#: -- is already >= X. A completion (the order's side is strictly behind)
#: is never touched. Unset or empty: off, byte-identical. Garbage, 0,
#: negative or non-finite: fail closed to 0 (no add on a side that is level
#: or ahead; completions still pass). Distinct from
#: L5_BTC5M_DACC_RESIDUAL_EXTEND_MAX_QTY (filled-only, DACC size cap).
RESID_STOP_ENV = "L5_BTC5M_WINWIN_RESID_STOP_QTY"


def resid_stop_qty() -> Optional[Decimal]:
    raw = (os.environ.get(RESID_STOP_ENV) or "").strip()
    if not raw:
        return None
    d = _dec(raw)
    if d is None or not d.is_finite() or d <= 0:
        return ZERO
    return d


def resid_stop_filter(acc, *, inventory, resting, threshold):
    """(kept accumulation PLACEs, trace). Fails closed: unreadable state
    drops every add that is not a completion by order position."""
    inv = _read_inventory(inventory)
    rest = _read_resting(resting)
    tot = None
    if inv is not None and rest is not None:
        tot = {sd: inv[sd][0] for sd in SIDES}
        for r in rest:
            tot[r["side"]] += r["qty"]
    kept, blocked = [], []
    for o in acc:
        sd = o.get("side")
        if tot is None or sd not in SIDES:
            blocked.append({"side": sd, "unmatched": None})
            continue
        unm = tot[sd] - tot[_other(sd)]
        if unm < 0 or unm < threshold:
            kept.append(o)
        else:
            blocked.append({"side": sd, "unmatched": _r4(unm)})
    return kept, {"threshold": _r4(threshold), "blocked": blocked,
                  "why": "WINWIN_RESID_STOP" if blocked else None}


def _winwin_narrow_accumulation(res, *, inventory, resting, params, p_up,
                                book, t_in_window_s=None):
    """The Win-Win step, applied to the ACCUMULATION PLACE only (the core
    orders were already narrowed inside `decide`). The core PLACEs queued
    this step count as outstanding. It can only drop, shrink or lower."""
    orders = list(res.get("orders") or [])
    acc = [o for o in orders if o.get("op") == "PLACE"
           and o.get("reason") == ACCUM_REASON]
    if not acc:
        return res
    core = [o for o in orders if o.get("op") == "PLACE"
            and o.get("reason") != ACCUM_REASON]
    rest = list(resting or []) + [
        {"id": "queued-%d" % i, "side": o["side"], "price": o["price"],
         "qty": o["qty"], "age_s": 0} for i, o in enumerate(core)]
    stop_ev = None
    stop = resid_stop_qty()
    if stop is not None:
        acc, stop_ev = resid_stop_filter(acc, inventory=inventory,
                                         resting=rest, threshold=stop)
        if not acc:
            new = [o for o in orders if not (o.get("op") == "PLACE"
                                             and o.get("reason") == ACCUM_REASON)]
            out = dict(res, orders=new)
            ev = dict(out.get("evaluation") or {})
            acc_ev = dict(ev.get("accumulation") or {})
            acc_ev["resid_stop"] = stop_ev
            ev["accumulation"] = acc_ev
            out["evaluation"] = ev
            return out
    fcv_ctx = None
    from src import l5_btc5m_fcv as FCV
    if FCV.on() or getattr(params, "winwin_fcv", False):
        t = _num(t_in_window_s)
        fcv_ctx = {"cfg": FCV.config(),
                   "t_left_s": (None if t is None
                                else float(params.window_s) - t)}
    sub = winwin_apply({"action": res.get("action"), "why": res.get("why"),
                        "orders": acc, "evaluation": {}},
                       inventory=inventory, resting=rest, params=params,
                       p_up=p_up, book=book, fcv_ctx=fcv_ctx)
    kept = [o for o in sub.get("orders") or [] if o.get("op") == "PLACE"]
    new = [o for o in orders if not (o.get("op") == "PLACE"
                                     and o.get("reason") == ACCUM_REASON)]
    new.extend(kept)
    out = dict(res, orders=new)
    ev = dict(out.get("evaluation") or {})
    acc_ev = dict(ev.get("accumulation") or {})
    if stop_ev is not None:
        acc_ev["resid_stop"] = stop_ev
    acc_ev["winwin"] = {"kept": len(kept), "of": len(acc),
                        "trace": str((sub.get("evaluation") or {})
                                     .get("winwin", {}).get("error") or "")}
    ev["accumulation"] = acc_ev
    #: LOGGING ONLY: Win-Win's per-candidate verdict (separate key, so the
    #: accumulation evaluation above is unchanged). Never raises.
    ev["winwin_accum_trace"] = winwin_candidate_trace(
        (sub.get("evaluation") or {}).get("winwin"), p_up=p_up, book=book,
        kept=len(kept), of=len(acc))
    out["evaluation"] = ev
    return out


#: bounds of the per-step Win-Win candidate trace (logging only)
WINWIN_TRACE_MAX_CANDIDATES = 4
WINWIN_TRACE_MAX_TRIES = 3
_WW_ROLE = {"complete": "completion", "extend": "directional",
            "open": "open"}


def _r4(v: Any) -> Optional[str]:
    """`v` rounded to 4 dp as a string, or None. Never raises."""
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v))
        if not d.is_finite():
            return None
        return format(d.quantize(Decimal("0.0001")).normalize(), "f")
    except Exception:                                          # noqa: BLE001
        return None


def winwin_candidate_trace(ww: Any, *, p_up: Any, book: Any, kept: Any = None,
                           of: Any = None) -> Dict[str, Any]:
    """REPORT ONLY: a bounded, id-free summary of Win-Win's verdict on each
    accumulation candidate (`ww` = the `evaluation["winwin"]` trace of
    `winwin_apply`). Per candidate: decision and reason, role
    (completion / directional / open), candidate and decided price and
    qty, the conservative fair actually used (p_up -/+ band), the EVs
    tried, the side's own best bid / ask, the market-mid valuation
    (side mid less l5_btc5m_dynamic_accum.MID_FILL_HAIRCUT) and the payoff
    vector before / after a full fill when the step computed it. Floats are
    rounded to 4 dp; at most WINWIN_TRACE_MAX_CANDIDATES candidates. It
    reads nothing the decision does not already hold and never raises."""
    try:
        ww = ww if isinstance(ww, dict) else {}
        out: Dict[str, Any] = {"kept": kept, "of": of}
        if ww.get("error"):
            out["error"] = str(ww.get("error"))
        band = _dec(os.environ.get(WINWIN_FAIR_BAND_ENV) or "0.02")
        p = _dec(p_up)
        out["p_up"] = _r4(p)
        out["band"] = _r4(band)
        bk = book if isinstance(book, dict) else {}
        bid, ask = _dec(bk.get("bid")), _dec(bk.get("ask"))
        try:
            from src.l5_btc5m_dynamic_accum import MID_FILL_HAIRCUT as hc
        except Exception:                                      # noqa: BLE001
            hc = None
        vec = ww.get("vector_now")
        if isinstance(vec, (list, tuple)) and len(vec) >= 2:
            out["payoff_before"] = {"UP": _r4(vec[0]), "DOWN": _r4(vec[1])}
        decs = [d for d in (ww.get("decisions") or ())
                if isinstance(d, dict)]
        out["n"] = len(decs)
        rows = []
        for d in decs[:WINWIN_TRACE_MAX_CANDIDATES]:
            side = {"YES": UP, "NO": DOWN}.get(d.get("side"))
            row: Dict[str, Any] = {
                "side": side, "decision": d.get("action"),
                "reason": d.get("why"),
                "role": _WW_ROLE.get(d.get("role"), d.get("role")),
                "cand_px": _r4(d.get("px_in")), "cand_qty": _r4(d.get("qty_in")),
                "px": _r4(d.get("px")), "qty": _r4(d.get("qty"))}
            if d.get("fair_used") is not None:
                row["fair_used"] = _r4(d.get("fair_used"))
            elif p is not None and band is not None and side is not None \
                    and d.get("role") != "complete":
                lo, hi = max(CENT, p - band), min(ONE - CENT, p + band)
                row["fair_used"] = _r4(lo if side == UP else hi)
            tried = [[_r4(a), _r4(b)] for a, b in
                     (d.get("ev_tried") or ())][:WINWIN_TRACE_MAX_TRIES]
            if d.get("ev_trading_usd") is not None:
                tried.append([_r4(d.get("px")), _r4(d.get("ev_trading_usd"))])
            row["ev_tried"] = tried
            if bid is not None and ask is not None and side is not None:
                ob = bid if side == UP else ONE - ask
                oa = ask if side == UP else ONE - bid
                row["own_bid"], row["own_ask"] = _r4(ob), _r4(oa)
                if hc is not None:
                    row["mid_value"] = _r4(max(ZERO, (ob + oa) / 2 - hc))
            fc = d.get("fcv")
            if isinstance(fc, dict):
                #: L5_BTC5M_WINWIN_FCV=ON only: the valuation actually used
                row["fcv"] = {kk: (_r4(vv) if not isinstance(vv, str)
                                   else vv) for kk, vv in fc.items()}
            va = d.get("vector_after_full")
            if isinstance(va, (list, tuple)) and len(va) >= 2:
                row["payoff_after"] = {"UP": _r4(va[0]), "DOWN": _r4(va[1])}
            if d.get("pair_cost_all_in") is not None:
                row["pair_cost_all_in"] = _r4(d.get("pair_cost_all_in"))
            rows.append(row)
        out["candidates"] = rows
        return out
    except Exception as exc:                                   # noqa: BLE001
        return {"error": "TRACE:%s" % type(exc).__name__}
#: COMPLETION PAIR-CAP BASIS (meas12 add audit, 2026-12-10; DEFAULT OFF).
#: The maker completion cap is `max_completed_pair_cost - avg(held side)`,
#: the held side's BLENDED average. After a same-side accumulation add on
#: top of an already-matched pair, that lets the completing leg pay up to
#: the cap against the cheap matched lot, so the add + its completion can
#: lock a marginal pair above 1.00 and the window's pair cost above the cap.
#: With L5_BTC5M_PAIR_CAP_BASIS=INVENTORY the completion price is also held
#: so that the WHOLE inventory's pair cost stays <= the cap. It can only
#: lower (never raise) the completion price. Unset: byte-identical. Any
#: other non-empty value fails closed to INVENTORY (the tighter rule).
PAIR_CAP_BASIS_ENV = "L5_BTC5M_PAIR_CAP_BASIS"


def pair_cap_basis() -> str:
    raw = (os.environ.get(PAIR_CAP_BASIS_ENV) or "").strip()
    return "HELD_AVG" if not raw else "INVENTORY"


def inventory_pair_cap_price(inv, held_side, cap, tick):
    """Highest completion price x (floored to `tick`) such that completing
    the held side's unmatched quantity at x keeps the whole inventory's pair
    cost (total cost / held quantity) <= `cap`. Below 0 when no such price."""
    lt = DOWN if held_side == UP else UP
    qh, ch = inv[held_side]
    ql, cl = inv[lt]
    unm = qh - ql
    if unm <= 0:
        return _floor_to(cap, tick)
    return _floor_to((cap * qh - ch - cl) / unm, tick)


#: UNMATCHED-ONLY HELD BASIS (meas13, 2026-12-10; DEFAULT OFF; separate
#: from L5_BTC5M_PAIR_CAP_BASIS). With L5_BTC5M_PAIR_CAP_UNMATCHED_BASIS=ON
#: the completion cap price is `cap - avg cost of the held side's UNMATCHED
#: contracts`, where the first `qty(lagging side)` held contracts (fill
#: order, FIFO) are the matched ones. The held side's fill lots come from
#: inventory[side]["lots"] = [[qty, cost], ...] in fill order (the
#: execution layer attaches them only while this flag is ON). Fees booked
#: on the side but missing from the lots are charged to the unmatched part
#: (stricter). Lots absent or inconsistent -> fail closed to the tighter of
#: the blended and whole-inventory prices. NOTE: unlike the INVENTORY cap,
#: this can RAISE the completion price when the unmatched lot was cheaper
#: than the matched one, so it is not risk-neutral and stays opt-in.
UNMATCHED_BASIS_ENV = "L5_BTC5M_PAIR_CAP_UNMATCHED_BASIS"


def unmatched_basis_on() -> bool:
    return (os.environ.get(UNMATCHED_BASIS_ENV) or "").strip().upper() \
        in ("ON", "1", "TRUE")


def unmatched_held_basis(raw_inventory, inv, held_side):
    """{"basis": avg cost per unmatched held contract or None, "why"}."""
    lt = DOWN if held_side == UP else UP
    qh, ch = inv[held_side]
    ql = inv[lt][0]
    unm = qh - ql
    if unm <= 0:
        return {"basis": None, "why": "NO_UNMATCHED"}
    try:
        lots = (raw_inventory.get(held_side) or {}).get("lots")
        lots = [(_dec(q), _dec(c)) for q, c in lots]
    except Exception:                                          # noqa: BLE001
        return {"basis": None, "why": "LOTS_UNREADABLE"}
    if not lots or any(q is None or c is None or q <= 0 or c < 0
                       for q, c in lots):
        return {"basis": None, "why": "LOTS_UNREADABLE"}
    if sum(q for q, _ in lots) != qh:
        return {"basis": None, "why": "LOTS_QTY_MISMATCH"}
    lot_cost = sum(c for _, c in lots)
    if lot_cost > ch:
        return {"basis": None, "why": "LOTS_COST_MISMATCH"}
    skip, cu = ql, ZERO
    for q, c in lots:
        take = min(q, skip)
        skip -= take
        cu += c * (q - take) / q
    cu += ch - lot_cost                     # unbooked fees: on the unmatched
    return {"basis": cu / unm, "why": "FIFO_LOTS"}


ACCUM_BASELINE = "BASELINE"
ACCUM_ACCUMULATION = "ACCUMULATION"

#: ACCUMULATION SIDE SELECTION (owner #251 2026-12-09 21:17Z; DEFAULT OFF).
#: Diagnosis (analysis/l5/btc5m/accum_selection/README.md): the EXTEND
#: candidate is chosen by model edge q - bid, and the p_up model is
#: under-confident in the tails, so the "edge" is largest on the cheap
#: underdog; it bought ~0.17-0.28 underdog adds and made the underdog the
#: heavy side in 5 of 6 accumulation windows, all 5 lost. Public SLIP-ME
#: prints: adds below ~0.20 lose after fee, and windows whose heavy side was
#: bought as the underdog carry the wallet's whole loss. With the exact
#: value below set, an EXTEND is refused (a) on a side whose own mid is
#: below ACCUM_SEL_FLOOR, and (b) when, on a side whose own mid is below
#: 0.50, it would make that side's held + own resting quantity exceed the
#: other side's HELD quantity (resting never counts as owned). It can only
#: remove or shrink adds. Under the hybrid ladder (L5_BTC5M_HYBRID_EXEC
#: A|B|C) our resting EXTEND is also kept when it sits on a ladder rung
#: (bid - 1 tick .. bid + 1 tick, below the ask) instead of being cancelled
#: every step for not equalling the bid. Unset: byte-identical. Any other
#: non-empty value: no new EXTEND (fail closed).
ACCUM_SELECTION_ENV = "L5_BTC5M_ACCUM_SELECTION"
ACCUM_SELECTION_VALUE = "FLOOR_NO_UNDERDOG_HEAVY"
ACCUM_SEL_FLOOR = D("0.35")
ACCUM_SEL_LEADER = D("0.50")
TICK_SEL = D("0.01")


def accum_selection_mode() -> str:
    raw = (os.environ.get(ACCUM_SELECTION_ENV) or "").strip()
    if not raw:
        return "OFF"
    return "ON" if raw == ACCUM_SELECTION_VALUE else "INVALID"


@dataclass(frozen=True)
class AccumConfig:
    #: conditional-on-fill adverse selection: a passive buy fills more
    #: often when the price is about to move against it, so the probability
    #: we pay for is the model's MINUS this, never the model's
    adverse_haircut: Decimal = D("0.04")
    #: the haircut grows towards mid-probability, where flow is least
    #: informed by the payoff floor: haircut * (1 + 4 q (1 - q)) / 2 .. haircut
    min_edge_per_ct: Decimal = D("0.01")
    #: edge at which the add reaches its full clip (adaptive size)
    full_edge_per_ct: Decimal = D("0.05")
    max_p_age_s: float = 5.0
    max_book_age_s: float = 5.0
    #: no new add with less than this left in the window
    min_t_left_s: float = 45.0
    #: size tapers linearly to the cutoff over this many seconds
    taper_s: float = 120.0
    px_lo: Decimal = D("0.05")
    px_hi: Decimal = D("0.95")
    maker_fee_per_ct: Decimal = D("0")


def _accum_trace(**kw: Any) -> Dict[str, Any]:
    out = {"label": "MODELED marginal economics; not a fill", **kw}
    return {k: (str(v) if isinstance(v, Decimal) else v)
            for k, v in out.items()}


def accumulation_economics(*, side: str, price: Decimal, p_up: Decimal,
                           cfg: AccumConfig) -> Dict[str, Decimal]:
    """Marginal binary terminal payoff of ONE more contract of `side` at
    `price`: it pays $1 if `side` wins, else 0. EV = q_fill - price - fee,
    with q_fill the model probability less the conditional-on-fill
    adverse-selection haircut."""
    q = p_up if side == UP else ONE - p_up
    shape = (ONE + 4 * q * (ONE - q)) / 2
    h = cfg.adverse_haircut * shape
    q_fill = max(ZERO, q - h)
    ev = q_fill - price - cfg.maker_fee_per_ct
    return {"q": q, "haircut": h, "q_fill": q_fill, "ev_per_ct": ev}


def _vector(qty: Dict[str, Decimal], cost: Decimal) -> Dict[str, Decimal]:
    return {UP: qty[UP] - cost, DOWN: qty[DOWN] - cost}


def accumulate(res: Dict[str, Any], *, book: Any, t_in_window_s: Any,
               inventory: Any, resting: Any, params: "Params", p_up: Any,
               p_age_s: Any, loss_room_usd: Any = None,
               cfg: Optional[AccumConfig] = None) -> Dict[str, Any]:
    """Add (at most) one maker EXTEND to `res`, or explain why not.

    Never raises: any error leaves `res`'s orders exactly as they were and
    records the error (fail closed: no add)."""
    cfg = cfg or AccumConfig()
    out = dict(res)
    ev = dict(out.get("evaluation") or {})
    orders = list(out.get("orders") or [])
    try:
        trace = _accumulate(orders, book=book, t=t_in_window_s,
                            inventory=inventory, resting=resting,
                            params=params, p_up=p_up, p_age_s=p_age_s,
                            loss_room_usd=loss_room_usd, cfg=cfg)
    except Exception as exc:                               # noqa: BLE001
        #: fail closed: no add, and our own resting order is withdrawn
        w = accumulation_withdraw(out, resting=resting,
                                  why="ACCUM_ERROR:%s" % type(exc).__name__)
        orders = list(w["orders"])
        trace = w["evaluation"]["accumulation"]
    ev["accumulation"] = trace
    out["evaluation"] = ev
    out["orders"] = orders
    if trace.get("action") == "PLACE" and out.get("action") == HOLD_OR_SKIP:
        out["action"] = ADD_FAVORITE
        out["why"] = ACCUM_REASON
    return out


def _accumulate(orders, *, book, t, inventory, resting, params, p_up,
                p_age_s, loss_room_usd, cfg):
    inv, rest = _read_inventory(inventory), _read_resting(resting)
    if inv is None or rest is None:
        return _accum_trace(action="NONE", why="ACCUM_STATE_UNREADABLE")
    mine = [o for o in rest if o.get("reason") == ACCUM_REASON]
    queued_cancels = {o.get("id") for o in orders if o.get("op") == "CANCEL"}

    def stop(why, **kw):
        #: STALE / UNREADABLE INPUT OR LOSS STOP: no add, and our own resting
        #: accumulation order is withdrawn by its exact id
        for o in mine:
            if o["id"] not in queued_cancels and not o.get("cancel_pending"):
                orders.append({"op": "CANCEL", "id": o["id"],
                               "reason": "ACCUM_STOP"})
        return _accum_trace(action="CANCEL" if mine else "NONE", why=why,
                            cancelled=[o["id"] for o in mine], **kw)

    p = _dec(p_up)
    age = _num(p_age_s)
    if p is None or not (ZERO <= p <= ONE):
        return stop("ACCUM_P_UNREADABLE")
    if age is None or age < 0 or age > cfg.max_p_age_s:
        return stop("ACCUM_P_STALE", p_age_s=age)
    bk = book if isinstance(book, dict) else {}
    bid, ask = _dec(bk.get("bid")), _dec(bk.get("ask"))
    bage = _num(bk.get("age_s"))
    if bid is None or ask is None or not (ZERO < bid < ask < ONE):
        return stop("ACCUM_BOOK_UNREADABLE")
    if bage is None or bage < 0 or bage > min(
            cfg.max_book_age_s, float(params.stale_book_s)):
        return stop("ACCUM_BOOK_STALE", book_age_s=bage)
    tt = _num(t)
    if tt is None or tt < 0:
        return stop("ACCUM_CLOCK_UNREADABLE")
    t_left = float(params.window_s) - tt
    if t_left < cfg.min_t_left_s:
        #: the final seconds: nothing new, and our resting order withdrawn
        return stop("ACCUM_TOO_LATE", t_left_s=t_left)
    room = _dec(loss_room_usd)
    if room is not None and room <= 0:
        return stop("ACCUM_LOSS_STOP", loss_room_usd=room)

    side_cap = _dec(params.straddle_max_side_usd) or ZERO
    unm_cap = _dec(params.straddle_max_unmatched_usd) or ZERO
    wl_cap = _dec(params.straddle_max_window_loss_usd) or ZERO
    if side_cap <= 0 or unm_cap <= 0 or wl_cap <= 0:
        #: no cap, no accumulation: an unbounded add is never admitted
        return stop("ACCUM_CAPS_UNSET")
    loss_cap = wl_cap if room is None else min(wl_cap, room)

    #: everything that could still fill: resting (cancel-pending included)
    #: plus every PLACE already queued this step
    pending = [(o["side"], o["price"], o["qty"]) for o in rest] + [
        (o["side"], _dec(o["price"]), _dec(o["qty"])) for o in orders
        if o.get("op") == "PLACE"]
    worst_now = worst_case_loss_usd(inv, pending)

    sel = accum_selection_mode()
    ladder = False
    if sel == "ON":
        from src import l5_btc5m_hybrid_exec as _HX
        ladder = _HX.mode() in ("A", "B", "C")

    def own_qty_incl_resting(s):
        #: held + every resting/queued order of ours on `s` (may all fill)
        return inv[s][0] + sum((qq for s_, _pp, qq in pending if s_ == s),
                               ZERO)

    cands = []
    for side in SIDES:
        own_bid = bid if side == UP else ONE - ask
        own_ask = ask if side == UP else ONE - bid
        econ = accumulation_economics(side=side, price=own_bid, p_up=p, cfg=cfg)
        taker = accumulation_economics(side=side, price=own_ask, p_up=p,
                                       cfg=cfg)
        tfee = params.taker_fee_coef * own_ask * (ONE - own_ask)
        row = {"side": side, "maker_px": own_bid, "taker_px": own_ask,
               "q": econ["q"], "q_fill": econ["q_fill"],
               "ev_per_ct": econ["ev_per_ct"],
               #: LOGGED ONLY. Never an order, whatever its sign.
               "taker_eval": {"px": str(own_ask), "fee_per_ct": str(tfee),
                              "ev_per_ct": str(taker["ev_per_ct"] - tfee),
                              "executable": False}}
        # replenishment / repricing of our own resting order on this side
        own = [o for o in mine if o["side"] == side]
        if own:
            o = own[0]
            e_own = accumulation_economics(side=side, price=o["price"],
                                           p_up=p, cfg=cfg)["ev_per_ct"]
            off_px = o["price"] != own_bid
            if ladder:
                #: the hybrid ladder may have priced it one rung away
                off_px = not (own_bid - TICK_SEL <= o["price"]
                              <= own_bid + TICK_SEL and o["price"] < own_ask)
            if (e_own < cfg.min_edge_per_ct or off_px) \
                    and o["id"] not in queued_cancels \
                    and not o.get("cancel_pending"):
                orders.append({"op": "CANCEL", "id": o["id"],
                               "reason": "ACCUM_REQUOTE"})
                row["why"] = "ACCUM_REQUOTE_CANCEL"
            else:
                row["why"] = "ACCUM_RESTING"
            cands.append(row)
            continue
        if inv[side][0] <= 0:
            row["why"] = "ACCUM_NOT_HELD"          # opening stays baseline
        elif any(o.get("op") == "PLACE" and o["side"] == side for o in orders):
            row["why"] = "ACCUM_CORE_ORDER_ON_SIDE"
        elif any(o["side"] == side for o in rest):
            row["why"] = "ACCUM_SIDE_HAS_RESTING"
        elif not (cfg.px_lo <= own_bid <= cfg.px_hi) or own_bid < PRICE_MIN \
                or own_bid > PRICE_MAX or own_bid >= own_ask:
            row["why"] = "ACCUM_BOUNDARY_PRICE"
        elif t_left < cfg.min_t_left_s:
            row["why"] = "ACCUM_TOO_LATE"
        elif econ["ev_per_ct"] < cfg.min_edge_per_ct:
            row["why"] = "ACCUM_MARGINAL_EV_BELOW_MIN"
        elif sel == "INVALID":
            row["why"] = "ACCUM_SEL_FLAG_INVALID"
        elif sel == "ON" and (own_bid + own_ask) / 2 < ACCUM_SEL_FLOOR:
            row["why"] = "ACCUM_SEL_DEEP_UNDERDOG"
        elif sel == "ON" and (own_bid + own_ask) / 2 < ACCUM_SEL_LEADER \
                and own_qty_incl_resting(side) >= inv[
                    DOWN if side == UP else UP][0]:
            row["why"] = "ACCUM_SEL_UNDERDOG_WOULD_BE_HEAVY"
        else:
            row["why"] = "ACCUM_CANDIDATE"
        cands.append(row)

    if mine:
        #: ONE accumulation order at a time, on one side only: while ours
        #: rests (or is being requoted) nothing new is placed
        for c in cands:
            if c["why"] == "ACCUM_CANDIDATE":
                c["why"] = "ACCUM_ONE_ORDER_AT_A_TIME"
    best = [c for c in cands if c["why"] == "ACCUM_CANDIDATE"]
    base = {"p_up": p, "t_left_s": t_left, "worst_now": worst_now,
            "loss_cap": loss_cap,
            "candidates": [{k: (str(v) if isinstance(v, Decimal) else v)
                            for k, v in c.items()} for c in cands]}
    acted = [c for c in cands if c["why"] == "ACCUM_REQUOTE_CANCEL"]
    if not best:
        return _accum_trace(action="CANCEL" if acted else "NONE",
                            why=(acted[0]["why"] if acted else
                                 "ACCUM_NO_CANDIDATE"), **base)
    c = max(best, key=lambda r: (r["ev_per_ct"], r["side"] == UP))
    side, px = c["side"], c["maker_px"]
    # adaptive size: clip scaled by edge and by time left
    clip = params.clip_usd
    f_edge = min(ONE, c["ev_per_ct"] / cfg.full_edge_per_ct)
    f_time = min(ONE, D(repr(max(0.0, (t_left - cfg.min_t_left_s)
                                 / cfg.taper_s))))
    want = _floor_qty(clip * f_edge * max(f_time, D("0.25")) / px, params)
    if sel == "ON":
        own_ask_c = c["taker_px"]
        if (px + own_ask_c) / 2 < ACCUM_SEL_LEADER:
            #: an underdog add may at most bring it level, never heavy
            other = DOWN if side == UP else UP
            want = min(want, _floor_qty(max(
                ZERO, inv[other][0] - own_qty_incl_resting(side)), params))

    def fits(q):
        if q < params.min_qty:
            return None
        committed = _side_committed_usd(side, inv, rest) + sum(
            (pp * qq for s_, pp, qq in pending[len(rest):] if s_ == side),
            ZERO)
        if committed + px * q > side_cap:
            return "ACCUM_SIDE_CAP"
        restp = rest + [{"side": s_, "price": pp, "qty": qq}
                        for s_, pp, qq in pending[len(rest):]]
        if _prospective_unmatched_usd(side, px, q, inv, restp) > unm_cap:
            return "ACCUM_UNMATCHED_CAP"
        wc = worst_case_loss_usd(inv, pending + [(side, px, q)])
        if wc > loss_cap:
            return "ACCUM_WORST_CASE_FLOOR"
        tot = sum(inv[s][1] for s in SIDES) + sum(
            (pp * qq for _s, pp, qq in pending), ZERO) + px * q
        if tot > params.max_exposure_usd:
            return "ACCUM_EXPOSURE_CAP"
        return ""

    q, why, binding = want, None, None
    for _ in range(16):
        why = fits(q)
        if why == "" or why is None:
            break
        binding = why
        q = _floor_qty(q / 2, params)
    if why != "":
        return _accum_trace(action="CANCEL" if acted else "NONE",
                            why=binding or "ACCUM_SIZE_BELOW_MIN",
                            side=side, want_qty=want, **base)
    qty = {s: inv[s][0] for s in SIDES}
    cost = sum(inv[s][1] for s in SIDES)
    v_before = _vector(qty, cost)
    qty[side] += q
    v_after = _vector(qty, cost + px * q)
    orders.append(dict(_place(side, px, q, ACCUM_REASON, post_only=True),
                       strategy=ACCUM_STRATEGY))
    return _accum_trace(
        action="PLACE", why=ACCUM_REASON, side=side, price=px, qty=q,
        role="EXTEND", ev_per_ct=c["ev_per_ct"],
        marginal_ev_usd=c["ev_per_ct"] * q,
        floor_before=min(v_before.values()), floor_after=min(v_after.values()),
        worst_after=worst_case_loss_usd(inv, pending + [(side, px, q)]),
        **base)
