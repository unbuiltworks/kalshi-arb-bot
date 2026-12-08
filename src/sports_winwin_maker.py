"""Sports Win-Win passive maker accumulation controller (PURE, DEFAULT OFF).

Owner reference (Kalshi, manual, 2026-12): rest maker bids two ticks below
the market on BOTH outcomes, accumulate, and judge the WHOLE position by its
settlement payoff vector. Example "jeong_lee": 40 YES for $26.90 + 40 NO for
$11.10 = $38.00 cost, $40.00 paid on either outcome, +$2.00 gross (5.26%).

This module is venue-agnostic: a `Venue` carries tick, maker/taker fee
functions and price bounds. Kalshi and PMUS have DIFFERENT economics (fees,
queue, rewards, depth); nothing here assumes one transfers to the other.

It has NO order path. `decide()` maps (book, inventory, outstanding orders)
to desired quotes and an optional taker completion; an engine owns I/O.
`ENABLE_ENV` must equal "YES" for any engine to act on it (default OFF).

Configs (see analysis/l5/sports/manual_maker_reference/):
  B  two-tick passive: both sides at best bid - depth ticks, fixed qty,
     replenish after fills, caps.
  C  B + Win-Win inventory-aware sizing (deficit side larger, surplus side
     paused when imbalance hits its cap) and patient completion pricing
     (deficit side may step up toward the touch only while the whole
     position's average pair cost stays <= pair_cap).
  D  C + adaptive depth (1 tick on wide spreads, wider after jumps) and a
     selective taker completion only when it raises the whole position's
     worst-case payoff net of the taker fee.

Every add is checked against the payoff vector with ALL outstanding orders
assumed filled in every combination (worst case), never against a reward
or rebate that is not credited.
"""
from __future__ import annotations

import itertools
import math
import os
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_EVEN, Decimal as D
from typing import Callable, Dict, List, Mapping, Optional, Tuple

ENABLE_ENV = "SPORTS_WINWIN_MAKER_ENABLED"
SIDES = ("YES", "NO")
ZERO, ONE, CENT = D(0), D(1), D("0.01")


def enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    return (os.environ if env is None else env).get(ENABLE_ENV, "") == "YES"


def _cent(x: D) -> D:
    return x.quantize(CENT, rounding=ROUND_HALF_EVEN)


# ------------------------------------------------------------------ venues
@dataclass(frozen=True)
class Venue:
    name: str
    tick: D
    maker_fee: Callable[[D, D], D]
    taker_fee: Callable[[D, D], D]
    px_min: D = D("0.01")
    px_max: D = D("0.99")


def kalshi_fee(rate: D) -> Callable[[D, D], D]:
    """Kalshi published schedule: ceil-to-cent(rate * C * P * (1-P)) per
    order fill. Sports maker rate per series must be source-confirmed."""
    def f(px: D, qty: D) -> D:
        raw = rate * qty * px * (ONE - px)
        return D(math.ceil(raw * 100 - D("1e-9"))) / 100 if raw > 0 else ZERO
    return f


def pmus_fee(theta: D) -> Callable[[D, D], D]:
    """PMUS schedule estimate theta * C * P * (1-P), banker's cent."""
    return lambda px, qty: _cent(theta * qty * px * (ONE - px))


KALSHI = Venue("kalshi", CENT, kalshi_fee(D("0.0175")), kalshi_fee(D("0.07")))
# PMUS: maker fee 0 in the sports replay convention; taker 0.0695 (src/pmus_fees)
PMUS = Venue("pmus", CENT, lambda p, q: ZERO, pmus_fee(D("0.0695")))


# --------------------------------------------------------------- inventory
@dataclass
class Inventory:
    qty: Dict[str, D] = field(default_factory=lambda: {"YES": ZERO, "NO": ZERO})
    cost: Dict[str, D] = field(default_factory=lambda: {"YES": ZERO, "NO": ZERO})
    fees: D = ZERO

    def add(self, side: str, px: D, qty: D, fee: D = ZERO) -> None:
        self.qty[side] += qty
        self.cost[side] += px * qty
        self.fees += fee

    def total_cost(self) -> D:
        return self.cost["YES"] + self.cost["NO"] + self.fees

    def payoff_vector(self) -> Dict[str, D]:
        """Net settlement payoff per outcome: payout of that outcome minus
        the all-in acquisition cost of the whole inventory."""
        c = self.total_cost()
        return {"YES": self.qty["YES"] - c, "NO": self.qty["NO"] - c}

    def floor(self) -> D:
        return min(self.payoff_vector().values())

    def matched(self) -> D:
        return min(self.qty["YES"], self.qty["NO"])

    def avg(self, side: str) -> Optional[D]:
        q = self.qty[side]
        return self.cost[side] / q if q else None

    def copy(self) -> "Inventory":
        return Inventory(dict(self.qty), dict(self.cost), self.fees)


def worst_floor(inv: Inventory, orders: List[Tuple[str, D, D]],
                venue: Venue) -> D:
    """Worst settlement floor over every subset of outstanding maker orders
    (side, px, qty) filling in full."""
    worst = inv.floor()
    for k in range(1, len(orders) + 1):
        for sub in itertools.combinations(orders, k):
            x = inv.copy()
            for s, p, q in sub:
                x.add(s, p, q, venue.maker_fee(p, q))
            worst = min(worst, x.floor())
    return worst


# ------------------------------------------------------------------ config
@dataclass(frozen=True)
class Config:
    name: str = "B"
    depth_ticks: int = 2
    qty: D = D(5)
    max_qty: D = D(15)
    per_market_usd: D = D(12)          # all-in cost cap per market
    max_loss_usd: D = D(5)             # worst-case floor >= -max_loss_usd
    max_imbalance: D = D(15)           # |YES - NO| contracts
    pair_cap: D = D("0.96")            # quoted pair / completion avg cap
    px_min: D = D("0.05")
    px_max: D = D("0.95")
    inventory_aware: bool = False      # C
    completion: bool = False           # C
    adaptive: bool = False             # D
    taker_completion: bool = False     # D
    taker_min_gain_usd: D = D("0.01")  # D: floor must rise by at least this
    # residual controls (E/F; all off by default = B/C/D unchanged)
    max_spread_ticks: Optional[int] = None   # open only when spread <= N
    pull_on_jump: bool = False         # no opening quotes after a fast move
    velocity_ticks: Optional[int] = None     # pull ALL quotes on >= N ticks/10s
    prematch_only: bool = False        # no opening quotes in-play
    max_lone_qty: Optional[D] = None   # unmatched contracts cap (openers)
    lone_max_age_s: Optional[float] = None   # older lone leg -> complete only
    breakeven_after_age: bool = False  # aged deficit may bid up to break-even
    # ---- accumulator corrections (dev/sports-accumulator-corrections).
    # Every field below defaults to "off": B..F behave exactly as before.
    open_pair_gate: bool = True        # False: an opening leg is NOT gated on
    #                                    an immediately reachable pair_cap pair
    max_unpaired_usd: Optional[D] = None     # cap on unpaired cost (envelope)
    # 1. opening-leg selection (applies to non-deficit adds only)
    open_min_edge_ticks: Optional[int] = None  # px <= fair - N ticks; no
    #                                            fresh fair -> no opener
    open_max_fair_age_s: float = 30.0
    open_min_depth: Optional[D] = None       # min displayed touch size, both
    #                                          sides; unknown depth -> no opener
    open_min_spread_ticks: Optional[int] = None
    open_sports: Optional[Tuple[str, ...]] = None
    open_min_to_start_s: Optional[float] = None   # pre-match lead time
    # 2. inventory skew
    skew_ticks_per_clip: int = 0       # surplus side back N ticks per clip of
    #                                    imbalance, deficit side up N ticks
    skew_withdraw_clips: Optional[int] = None   # surplus side withdrawn at
    #                                             >= N clips of imbalance
    # 3. execution
    place_mode: str = "back"           # back (depth_ticks) | join | improve
    queue_max_ahead: Optional[D] = None   # join only if displayed size at the
    #                                       level <= this, else improve/back
    requote_min_s: float = 0.0         # engine: min dwell before repricing
    # 4. selective taker completion
    taker_floor_min: D = ZERO          # floor after the taker must be >= this
    # 4b. PRICE-CAPPED selective taker completion (dev/sports-taker-
    # completion). taker_pair_cap set = the taker is decided by
    # taker_completion() below instead of the floor-only rule above.
    taker_pair_cap: Optional[D] = None       # all-in pair cost incl. fee cap
    taker_min_margin: D = ZERO               # ... less this margin
    taker_max_usd: Optional[D] = None        # one taker order, fee included
    taker_slippage_ticks: int = 0            # limit = ask + N ticks
    taker_clip: Optional[D] = None           # contracts per taker order
    taker_gate_pair_cap: Optional[D] = None  # engine final gate (ex fee)
    # 5. reward selection (openers only; modelled share is never money)
    reward_select: bool = False
    reward_max_target: Optional[D] = None    # programme target size <= this
    reward_min_share: Optional[D] = None     # own qty / (own + displayed)


CONFIG_B = Config("B")
CONFIG_C = replace(CONFIG_B, name="C", inventory_aware=True, completion=True)
CONFIG_D = replace(CONFIG_C, name="D", adaptive=True, taker_completion=True)
# residual-controlled variants; parameters tuned on 21 Nov only (see
# analysis/l5/sports/manual_maker_reference/replay_residual.py)
# (= the IS-chosen grid point; it did NOT improve OOS 28 Nov -- research only)
RESIDUAL_CONTROLS = dict(velocity_ticks=3, max_lone_qty=D(10),
                         lone_max_age_s=900.0, breakeven_after_age=True)
CONFIG_E = replace(CONFIG_C, name="E", **RESIDUAL_CONTROLS)
CONFIG_F = replace(CONFIG_D, name="F", **RESIDUAL_CONTROLS)


@dataclass(frozen=True)
class Book:
    yes_bid: D
    yes_ask: D
    yes_ask_qty: Optional[D] = None    # for taker sizing (YES)
    yes_bid_qty: Optional[D] = None    # NO ask size = YES bid size
    jump: bool = False                 # recent >= 2-tick touch move
    inplay: bool = False               # event has started
    velocity_ticks: int = 0            # |mid move| over the last 10 s, ticks
    lone_age_s: float = 0.0            # age of the oldest unmatched contract
    fair_yes: Optional[D] = None       # consensus fair of YES (reference mid)
    fair_age_s: Optional[float] = None
    sport: Optional[str] = None
    to_start_s: Optional[float] = None  # seconds until start (<0 = in-play)
    reward_target: Optional[D] = None  # live programme target size; None =
    #                                    no programme known for this market


@dataclass
class Decision:
    quotes: Dict[str, Optional[Tuple[D, D]]]   # side -> (px, qty) or None
    taker: Optional[Tuple[str, D, D]] = None   # (side, px, qty)
    why: Dict[str, str] = field(default_factory=dict)


def side_bid(book: Book, side: str) -> D:
    return book.yes_bid if side == "YES" else ONE - book.yes_ask


def side_ask(book: Book, side: str) -> D:
    return book.yes_ask if side == "YES" else ONE - book.yes_bid


def _depth(cfg: Config, book: Book, venue: Venue) -> int:
    if not cfg.adaptive:
        return cfg.depth_ticks
    spread_ticks = int((book.yes_ask - book.yes_bid) / venue.tick)
    if book.jump:
        return cfg.depth_ticks + 1
    if spread_ticks >= 3:
        return max(1, cfg.depth_ticks - 1)
    return cfg.depth_ticks


def decide(cfg: Config, venue: Venue, book: Book, inv: Inventory,
           resting: Mapping[str, Optional[Tuple[D, D]]]) -> Decision:
    """Desired maker quote per side (replaces any resting quote) and an
    optional taker completion. `resting` is used only for the worst-case
    check of the OTHER side's outstanding order."""
    other = {"YES": "NO", "NO": "YES"}
    dep = _depth(cfg, book, venue)
    base = {s: _place(cfg, venue, book, s, dep) for s in SIDES}
    out = Decision({"YES": None, "NO": None})

    # D: selective taker completion of the deficit side
    if cfg.taker_completion:
        tk = _taker(cfg, venue, book, inv, resting)
        if tk is not None:
            out.taker = tk
            x = inv.copy()
            x.add(tk[0], tk[1], tk[2], venue.taker_fee(tk[1], tk[2]))
            inv = x

    imb = inv.qty["YES"] - inv.qty["NO"]
    if cfg.velocity_ticks is not None and book.velocity_ticks >= cfg.velocity_ticks:
        out.why = {s: "velocity_pull" for s in SIDES}
        return out
    spread_ticks = int((book.yes_ask - book.yes_bid) / venue.tick)
    aged = cfg.lone_max_age_s is not None and imb != 0 and \
        book.lone_age_s >= cfg.lone_max_age_s
    open_block = None
    if cfg.max_spread_ticks is not None and spread_ticks > cfg.max_spread_ticks:
        open_block = "spread_regime"
    elif cfg.pull_on_jump and book.jump:
        open_block = "jump"
    elif cfg.prematch_only and book.inplay:
        open_block = "inplay"
    elif aged:
        open_block = "lone_aged"
    elif cfg.max_lone_qty is not None and abs(imb) >= cfg.max_lone_qty:
        open_block = "lone_cap"
    for s in SIDES:
        px = base[s]
        deficit = (inv.qty[other[s]] - inv.qty[s])
        qty = cfg.qty
        if cfg.inventory_aware:
            if deficit > 0:
                qty = min(cfg.max_qty, max(cfg.qty, deficit))
            elif deficit < 0:
                qty = max(ZERO, cfg.qty - (-deficit) // 2)
        if open_block and not deficit > 0:
            out.why[s] = open_block
            continue
        clips = math.ceil(abs(imb) / cfg.qty) if cfg.qty > 0 else 0
        if deficit < 0 and cfg.skew_withdraw_clips is not None and \
                clips >= cfg.skew_withdraw_clips:
            out.why[s] = "skew_withdraw"
            continue
        if cfg.skew_ticks_per_clip and clips and deficit != 0:
            sh = cfg.skew_ticks_per_clip * clips * venue.tick
            if deficit < 0:
                px = px - sh                       # surplus side backs off
            else:                                  # deficit side leans in,
                px = min(px + sh, side_ask(book, s) - venue.tick)  # no cross
        if not deficit > 0:
            sel = _open_select(cfg, venue, book, s, px, qty)
            if sel is not None:
                out.why[s] = sel
                continue
        if cfg.completion and deficit > 0:
            oa = inv.avg(other[s])
            if oa is not None:
                cap = ONE if (aged and cfg.breakeven_after_age) else cfg.pair_cap
                cap_px = cap - oa - venue.maker_fee(ONE / 2, ONE)
                # step up toward the touch, never cross, never above cap
                capf = _floor_tick(cap_px, venue)
                tgt = min(side_bid(book, s), capf)
                # px is base, or the skewed (leaned-in) price: the lean is
                # honoured only up to the completion cap
                px = max(base[s], tgt, min(px, capf))
        if (s == "YES" and imb >= cfg.max_imbalance) or \
                (s == "NO" and -imb >= cfg.max_imbalance):
            out.why[s] = "imbalance_cap"
            continue
        if qty <= 0:
            out.why[s] = "surplus_side"
            continue
        if px < max(cfg.px_min, venue.px_min) or px > min(cfg.px_max, venue.px_max) \
                or px >= side_ask(book, s):
            out.why[s] = "px_bounds"
            continue
        # quoted pair must be fee-safe below pair_cap (fresh pair economics)
        if cfg.open_pair_gate and base[s] + base[other[s]] > cfg.pair_cap \
                and not (cfg.completion and deficit > 0):
            out.why[s] = "pair_cap"
            continue
        if cfg.max_unpaired_usd is not None and not deficit > 0 and px > 0:
            # size the add down so the unpaired cost stays within the cap
            held = abs(imb) * (inv.avg(s) or ZERO) if deficit < 0 else ZERO
            room = (cfg.max_unpaired_usd - held) / px
            qty = min(qty, room.to_integral_value(rounding="ROUND_FLOOR"))
            if qty <= 0:
                out.why[s] = "unpaired_cap"
                continue
        if inv.total_cost() + px * qty + venue.maker_fee(px, qty) > cfg.per_market_usd:
            out.why[s] = "market_cap"
            continue
        orders = [(s, px, qty)]
        o = resting.get(other[s])
        if o is not None:
            orders.append((other[s], o[0], o[1]))
        if worst_floor(inv, orders, venue) < -cfg.max_loss_usd:
            out.why[s] = "floor"
            continue
        out.quotes[s] = (px, qty)
        out.why[s] = "quote"
    return out


def _place(cfg: Config, venue: Venue, book: Book, side: str, dep: int) -> D:
    """Resting price for `side`. back: best bid - dep ticks. join: the best
    bid. improve: one tick above the best bid when that still leaves the
    spread uncrossed, else join. queue_max_ahead: joining needs the displayed
    size at the level to be known and <= the cap, else improve; never chase
    across the spread."""
    bid, ask = side_bid(book, side), side_ask(book, side)
    if cfg.place_mode == "back":
        return bid - dep * venue.tick
    can_improve = bid + venue.tick < ask
    if cfg.place_mode == "improve":
        return bid + venue.tick if can_improve else bid
    if cfg.place_mode != "join":
        raise ValueError("place_mode " + repr(cfg.place_mode))
    if cfg.queue_max_ahead is not None:
        ahead = book.yes_bid_qty if side == "YES" else book.yes_ask_qty
        if ahead is None or ahead > cfg.queue_max_ahead:
            return bid + venue.tick if can_improve else bid - dep * venue.tick
    return bid


def _open_select(cfg: Config, venue: Venue, book: Book, side: str,
                 px: D, qty: D) -> Optional[str]:
    """Corrections 1 and 5: reason an OPENING (non-deficit) add is refused,
    or None. Missing inputs fail closed for the check that needs them."""
    if cfg.open_sports is not None and book.sport not in cfg.open_sports:
        return "open_sport"
    if cfg.open_min_to_start_s is not None and (
            book.to_start_s is None or
            book.to_start_s < cfg.open_min_to_start_s):
        return "open_time_to_start"
    spread_ticks = int((book.yes_ask - book.yes_bid) / venue.tick)
    if cfg.open_min_spread_ticks is not None and \
            spread_ticks < cfg.open_min_spread_ticks:
        return "open_spread_tight"
    if cfg.open_min_depth is not None:
        if book.yes_bid_qty is None or book.yes_ask_qty is None or \
                min(book.yes_bid_qty, book.yes_ask_qty) < cfg.open_min_depth:
            return "open_depth"
    if cfg.open_min_edge_ticks is not None:
        if book.fair_yes is None or book.fair_age_s is None or \
                book.fair_age_s > cfg.open_max_fair_age_s:
            return "open_no_fair"
        fair = book.fair_yes if side == "YES" else ONE - book.fair_yes
        if px > fair - cfg.open_min_edge_ticks * venue.tick:
            return "open_overpriced"
    if cfg.reward_select:
        if book.reward_target is None:
            return "reward_no_programme"
        if cfg.reward_max_target is not None and \
                book.reward_target > cfg.reward_max_target:
            return "reward_target_unrealistic"
        if cfg.reward_min_share is not None:
            disp = book.yes_bid_qty if side == "YES" else book.yes_ask_qty
            if disp is None or qty / (qty + disp) < cfg.reward_min_share:
                return "reward_share"
    return None


def keep_resting(cfg: Config, cur: Optional[Tuple[D, D]],
                 want: Optional[Tuple[D, D]], age_s: float) -> bool:
    """Correction 3 (requote cadence). True = leave the resting order alone.
    A withdrawal (want None) is never delayed; a reprice waits until the
    order has rested requote_min_s, so the quote does not chase the touch."""
    if cur is None or want is None:
        return cur == want
    if cur[0] == want[0] and cur[1] * 2 >= want[1]:
        return True                     # same price: keep queue priority
    return age_s < cfg.requote_min_s


def _floor_tick(px: D, venue: Venue) -> D:
    return (px / venue.tick).to_integral_value(rounding="ROUND_FLOOR") * venue.tick


def _taker(cfg: Config, venue: Venue, book: Book, inv: Inventory,
           resting: Optional[Mapping[str, Optional[Tuple[D, D]]]] = None
           ) -> Optional[Tuple[str, D, D]]:
    if cfg.taker_pair_cap is not None:
        # price-capped mode: the same pure decision the engine asks
        tc = TakerCap(
            pair_cap=cfg.taker_pair_cap, min_margin=cfg.taker_min_margin,
            max_usd=cfg.taker_max_usd, min_gain_usd=cfg.taker_min_gain_usd,
            slippage_ticks=cfg.taker_slippage_ticks, clip=cfg.taker_clip,
            per_market_usd=cfg.per_market_usd,
            gate_pair_cap=cfg.taker_gate_pair_cap)
        dec, _why = taker_completion(
            tc, venue, inv,
            {s: side_ask(book, s) for s in SIDES},
            {"YES": book.yes_ask_qty, "NO": book.yes_bid_qty},
            tuple((s, o[0], o[1]) for s, o in (resting or {}).items()
                  if o is not None))
        return None if dec is None else (dec["side"], dec["px"], dec["qty"])
    for s, o in (("YES", "NO"), ("NO", "YES")):
        d = inv.qty[o] - inv.qty[s]
        if d <= 0:
            continue
        ask = side_ask(book, s)
        avail = book.yes_ask_qty if s == "YES" else book.yes_bid_qty
        q = d if avail is None else min(d, D(int(avail)))
        if q <= 0:
            continue
        x = inv.copy()
        x.add(s, ask, q, venue.taker_fee(ask, q))
        if x.floor() >= inv.floor() + cfg.taker_min_gain_usd and \
                x.floor() >= cfg.taker_floor_min and \
                x.total_cost() <= cfg.per_market_usd:
            return (s, ask, q)
    return None


# ---------------------------- price-capped selective taker completion
@dataclass(frozen=True)
class TakerCap:
    """Bounds of ONE selective taker completion. Every field is a refusal
    bound: none of them can make an order larger, dearer or more frequent
    than the caller's own limits allow."""
    pair_cap: D                        # all-in completed pair cost cap
    min_margin: D                      # locked per pair, net of the fee
    max_usd: Optional[D]               # px * qty + fee of one taker order
    min_gain_usd: D = D("0.01")        # worst-case floor must rise by this
    slippage_ticks: int = 0            # limit = ask + N ticks (judged there)
    clip: Optional[D] = None           # contracts per order
    per_market_usd: Optional[D] = None  # all-in cost of the market after
    gate_pair_cap: Optional[D] = None  # limit + other avg <= this (ex fee)
    qty_step: D = ONE                  # quantity granularity
    max_count: Optional[int] = None    # taker orders per campaign (engine)


def taker_completion(tc: TakerCap, venue: Venue, inv: Inventory,
                     ask: Mapping[str, Optional[D]],
                     ask_qty: Mapping[str, Optional[D]],
                     resting: Tuple[Tuple[str, D, D], ...] = ()
                     ) -> Tuple[Optional[Dict[str, object]], str]:
    """(decision, why). A decision is a limit BUY that CROSSES the spread on
    the side the inventory holds LESS of, or None with the refusal reason.

    WIN-WIN, whole inventory: the order is taken only when, at its LIMIT
    price (the worst fill) and net of the taker fee,
      * it buys no more than the unpaired quantity (never new exposure);
      * the completed pair is price-capped:
          other side's average cost + limit + fee per contract
            <= pair_cap - min_margin        (pair_cap <= 1: never locks a
                                             loss);
      * the worst-case settlement floor of the WHOLE inventory, with every
        outstanding maker order assumed filled in every combination, rises
        by at least min_gain_usd;
      * its marginal locked payoff qty * (1 - other avg - limit) - fee is
        strictly positive.
    The fee is the gross published fee: no credit of any kind is counted
    that the venue has not paid. Not forcing a pair: when any check fails
    the answer is "no taker" and the maker completion keeps resting.
    Unknown displayed size, price or cost is a refusal."""
    y, n = inv.qty["YES"], inv.qty["NO"]
    if y == n:
        return None, "no_unpaired_inventory"
    s, o = ("NO", "YES") if y > n else ("YES", "NO")
    deficit = inv.qty[o] - inv.qty[s]
    if not (tc.pair_cap.is_finite() and ZERO < tc.pair_cap <= ONE) or \
            not (tc.min_margin.is_finite() and tc.min_margin >= 0) or \
            tc.max_usd is None or not (tc.max_usd.is_finite() and
                                       tc.max_usd > 0) or \
            tc.slippage_ticks < 0 or tc.qty_step <= 0:
        return None, "config"
    a = ask.get(s)
    if a is None or not (a.is_finite() and ZERO < a < ONE):
        return None, "ask_unknown"
    px = a + tc.slippage_ticks * venue.tick
    if px > venue.px_max or px >= ONE:
        return None, "px_bounds"
    avail = ask_qty.get(s)
    if avail is None or not avail.is_finite():
        return None, "depth_unknown"
    q = min(deficit, avail)
    if tc.clip is not None:
        q = min(q, tc.clip)
    step = tc.qty_step

    def down(x: D) -> D:
        return (x / step).to_integral_value(rounding="ROUND_FLOOR") * step
    # one order's notional (fee included) inside max_usd
    q = down(min(q, tc.max_usd / px))
    while q > 0 and px * q + venue.taker_fee(px, q) > tc.max_usd:
        q -= step
    if q <= 0:
        return None, "no_size"
    fee = venue.taker_fee(px, q)
    other_avg = inv.avg(o)
    if other_avg is None or not other_avg.is_finite():
        return None, "cost_unknown"
    all_in = other_avg + px + fee / q
    if tc.gate_pair_cap is not None and other_avg + px > tc.gate_pair_cap:
        return None, "gate_pair_cap"
    if all_in > tc.pair_cap - tc.min_margin:
        return None, "pair_cost_above_cap"
    margin = q * (ONE - other_avg - px) - fee
    if not margin > 0:
        return None, "marginal_payoff_not_positive"
    x = inv.copy()
    x.add(s, px, q, fee)
    if tc.per_market_usd is not None and x.total_cost() > tc.per_market_usd:
        return None, "market_cap"
    orders = list(resting)
    before = worst_floor(inv, orders, venue)
    after = worst_floor(x, orders, venue)
    if after < before + tc.min_gain_usd:
        return None, "floor_gain_below_min"
    return {"side": s, "px": px, "qty": q, "fee": fee,
            "other_avg": other_avg, "pair_cost_all_in": all_in,
            "locked_margin_usd": margin, "floor_before": before,
            "floor_after": after, "payoff_before": inv.payoff_vector(),
            "payoff_after": x.payoff_vector()}, "taker_complete"


# ------------------------------------------------------------ economics
def economics(inv: Inventory, outcome_yes: Optional[int]) -> Dict[str, object]:
    """Split settled P&L into matched and residual. Fees counted once,
    allocated to matched/residual by contract share. Rewards are NOT here:
    they are reported separately and only when credited."""
    m = inv.matched()
    ay, an = inv.avg("YES") or ZERO, inv.avg("NO") or ZERO
    gross_matched = m * (ONE - ay - an)
    res_side = "YES" if inv.qty["YES"] > inv.qty["NO"] else "NO"
    rq = abs(inv.qty["YES"] - inv.qty["NO"])
    ravg = ay if res_side == "YES" else an
    out: Dict[str, object] = {
        "matched_contracts": m, "residual_contracts": rq,
        "residual_side": res_side if rq else None,
        "pair_cost": (ay + an) if m else None,
        "matched_gross": gross_matched, "fees": inv.fees,
        "payoff_vector": inv.payoff_vector(), "cost": inv.total_cost(),
        "label": "unsettled"}
    if outcome_yes is not None:
        won = (outcome_yes == 1) == (res_side == "YES")
        res = rq * ((ONE if won else ZERO) - ravg)
        out.update(residual_pnl=res,
                   net=gross_matched + res - inv.fees,
                   label="settled")
    return out


# ------------------------------------------- accumulator corrections (env)
# Branch dev/sports-accumulator-corrections. Every flag defaults OFF; with
# all of them off accumulator_config() is the plain accumulator baseline
# (config C sizing/completion, opening legs NOT gated on a reachable
# pair_cap pair). This module still has NO order path: the config is read
# by the log-only shadow (src/sports_winwin_shadow.py) and by the replay.
ACC_ENV = "SPORTS_ACC_ENABLED"                 # master, must equal "YES"
ACC_FLAGS = ("SPORTS_ACC_OPEN_SELECT", "SPORTS_ACC_SKEW", "SPORTS_ACC_EXEC",
             "SPORTS_ACC_TAKER", "SPORTS_ACC_REWARD_SELECT")


def acc_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    return (os.environ if env is None else env).get(ACC_ENV, "") == "YES"


def _env_num(env: Mapping[str, str], key: str, cast, default):
    """Parse an optional numeric variable. Empty / 'none' -> None; anything
    unparsable or non-finite raises (fail closed: no silent default)."""
    raw = (env.get(key) or "").strip()
    if raw == "":
        return default
    if raw.lower() == "none":
        return None
    v = cast(raw)
    if isinstance(v, D) and not v.is_finite():
        raise ValueError(key + " is not finite")
    return v


def accumulator_config(env: Optional[Mapping[str, str]] = None) -> Config:
    """Config for the Sports accumulator from SPORTS_ACC_* variables. Size
    and risk variables default to the 7 Dec probe envelope and are NOT
    widened by any correction flag."""
    env = os.environ if env is None else env
    on = lambda k: env.get(k, "") == "1"                       # noqa: E731
    kw = dict(
        name="ACC", inventory_aware=True, completion=True,
        open_pair_gate=False,
        qty=_env_num(env, "SPORTS_ACC_QTY", D, D(2)),
        max_qty=_env_num(env, "SPORTS_ACC_MAX_QTY", D, D(4)),
        per_market_usd=_env_num(env, "SPORTS_ACC_PER_MARKET_USD", D, D(6)),
        max_unpaired_usd=_env_num(env, "SPORTS_ACC_MAX_UNPAIRED_USD", D, D(1)),
        pair_cap=_env_num(env, "SPORTS_ACC_PAIR_CAP", D, D("0.96")))
    if on("SPORTS_ACC_OPEN_SELECT"):
        sports = (env.get("SPORTS_ACC_OPEN_SPORTS") or "").strip()
        kw.update(
            open_min_edge_ticks=_env_num(env, "SPORTS_ACC_OPEN_MIN_EDGE_TICKS", int, None),
            open_max_fair_age_s=_env_num(env, "SPORTS_ACC_OPEN_MAX_FAIR_AGE_S", float, 30.0),
            open_min_depth=_env_num(env, "SPORTS_ACC_OPEN_MIN_DEPTH", D, None),
            open_min_spread_ticks=_env_num(env, "SPORTS_ACC_OPEN_MIN_SPREAD_TICKS", int, None),
            max_spread_ticks=_env_num(env, "SPORTS_ACC_OPEN_MAX_SPREAD_TICKS", int, None),
            open_min_to_start_s=_env_num(env, "SPORTS_ACC_OPEN_MIN_TO_START_S", float, None),
            open_sports=tuple(x for x in sports.split(",") if x) or None)
    if on("SPORTS_ACC_SKEW"):
        kw.update(
            skew_ticks_per_clip=_env_num(env, "SPORTS_ACC_SKEW_TICKS_PER_CLIP", int, 0),
            skew_withdraw_clips=_env_num(env, "SPORTS_ACC_SKEW_WITHDRAW_CLIPS", int, None))
    if on("SPORTS_ACC_EXEC"):
        kw.update(
            place_mode=(env.get("SPORTS_ACC_PLACE_MODE") or "back").strip(),
            depth_ticks=_env_num(env, "SPORTS_ACC_DEPTH_TICKS", int, 2),
            queue_max_ahead=_env_num(env, "SPORTS_ACC_QUEUE_MAX_AHEAD", D, None),
            requote_min_s=_env_num(env, "SPORTS_ACC_REQUOTE_MIN_S", float, 0.0))
        if kw["place_mode"] not in ("back", "join", "improve"):
            raise ValueError("SPORTS_ACC_PLACE_MODE")
    if on("SPORTS_ACC_TAKER"):
        kw.update(
            taker_completion=True,
            taker_floor_min=_env_num(env, "SPORTS_ACC_TAKER_FLOOR_MIN", D, ZERO),
            taker_min_gain_usd=_env_num(env, "SPORTS_ACC_TAKER_MIN_GAIN_USD", D, D("0.01")))
    if on("SPORTS_ACC_REWARD_SELECT"):
        kw.update(
            reward_select=True,
            reward_max_target=_env_num(env, "SPORTS_ACC_REWARD_MAX_TARGET", D, None),
            reward_min_share=_env_num(env, "SPORTS_ACC_REWARD_MIN_SHARE", D, None))
    return Config(**kw)


# ------------------------------------ order-path opening gate (default OFF)
# SPORTS LIVE VALIDATION 1 (deploy/SPORTS_LIVE_VALIDATION_1.md). The engine
# (src/pmus_sports_two_sided.py) asks open_refusal() about every NEW-EXPOSURE
# bid when BOTH SPORTS_ACC_ENABLED=YES and SPORTS_ACC_ORDER_GATE=1. The gate
# is REFUSE-ONLY: it can withhold or withdraw an opening bid, never place,
# raise, resize or cross one, and never touches a risk-reducing bid on the
# side the market holds less of. Wired: correction 5 (reward eligibility)
# and correction 1's fair-edge check. NOT wired, and refused as a
# configuration error so nothing new is sent: skew, execution and TAKER
# completion (a taker needs its own order path and separate authorization).
ACC_ORDER_GATE_ENV = "SPORTS_ACC_ORDER_GATE"   # must equal "1"
ACC_GATE_UNWIRED = ("SPORTS_ACC_SKEW", "SPORTS_ACC_EXEC", "SPORTS_ACC_TAKER")
_GATE_UNSUPPORTED = ("open_min_depth", "open_min_spread_ticks",
                     "max_spread_ticks", "open_min_to_start_s", "open_sports",
                     "reward_min_share")


def acc_order_gate_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return acc_enabled(env) and env.get(ACC_ORDER_GATE_ENV, "") == "1"


# SPORTS LIVE VALIDATION 2 (deploy/SPORTS_LIVE_VALIDATION_2.md, PROPOSAL):
# the price-capped selective TAKER COMPLETION above, in the order path.
# Needs SPORTS_ACC_ENABLED=YES + SPORTS_ACC_ORDER_GATE=1 +
# SPORTS_ACC_TAKER_COMPLETE=1, and the engine additionally requires its own
# existing taker authorization (PMUS_TWO_SIDED_ALLOW_TAKER=1): without that
# switch nothing non-post-only can leave the process. The required values
# have NO default: a missing, unparsable or out-of-range one is a
# configuration error (no taker AND no new exposure).
ACC_TAKER_COMPLETE_ENV = "SPORTS_ACC_TAKER_COMPLETE"   # must equal "1"
TAKER_STAGE = "two_sided_complete_taker"       # an existing completion stage
TAKER_MAX_USD_CEILING = D("1.00")              # one taker order, hard ceiling
TAKER_MIN_MARGIN_CEILING = D("0.20")
TAKER_SLIPPAGE_TICKS_CEILING = 2
TAKER_MAX_COUNT_CEILING = 20


def acc_taker_complete_on(env: Optional[Mapping[str, str]] = None) -> bool:
    env = os.environ if env is None else env
    return acc_order_gate_on(env) and \
        env.get(ACC_TAKER_COMPLETE_ENV, "") == "1"


def taker_complete_config(env: Optional[Mapping[str, str]] = None
                          ) -> TakerCap:
    """The taker completion's bounds from SPORTS_ACC_TAKER_* variables.
    Raises ValueError unless every value is present where required, parses
    and lies inside its hard ceiling."""
    env = os.environ if env is None else env

    def need(key, cast):
        v = _env_num(env, key, cast, None)
        if v is None:
            raise ValueError("required:" + key)
        return v
    cap = need("SPORTS_ACC_TAKER_PAIR_CAP", D)
    margin = _env_num(env, "SPORTS_ACC_TAKER_MIN_MARGIN", D, D("0.01"))
    max_usd = need("SPORTS_ACC_TAKER_MAX_USD", D)
    count = need("SPORTS_ACC_TAKER_MAX_COUNT", int)
    gain = _env_num(env, "SPORTS_ACC_TAKER_MIN_GAIN_USD", D, D("0.01"))
    slip = _env_num(env, "SPORTS_ACC_TAKER_SLIPPAGE_TICKS", int, 0)
    if margin is None or gain is None or slip is None:
        raise ValueError("taker_value_none")
    if not (ZERO < cap <= ONE):
        raise ValueError("range:SPORTS_ACC_TAKER_PAIR_CAP")
    if not (ZERO < margin <= TAKER_MIN_MARGIN_CEILING):
        raise ValueError("range:SPORTS_ACC_TAKER_MIN_MARGIN")
    if not (ZERO < max_usd <= TAKER_MAX_USD_CEILING):
        raise ValueError("range:SPORTS_ACC_TAKER_MAX_USD")
    if not (0 < count <= TAKER_MAX_COUNT_CEILING):
        raise ValueError("range:SPORTS_ACC_TAKER_MAX_COUNT")
    if not gain > 0:
        raise ValueError("range:SPORTS_ACC_TAKER_MIN_GAIN_USD")
    if not (0 <= slip <= TAKER_SLIPPAGE_TICKS_CEILING):
        raise ValueError("range:SPORTS_ACC_TAKER_SLIPPAGE_TICKS")
    return TakerCap(pair_cap=cap, min_margin=margin, max_usd=max_usd,
                    min_gain_usd=gain, slippage_ticks=slip, max_count=count)


def order_gate_config(env: Optional[Mapping[str, str]] = None) -> Config:
    """The gate's config. Raises ValueError for anything the order path does
    not implement or cannot check (the engine then refuses new exposure)."""
    env = os.environ if env is None else env
    for k in ACC_GATE_UNWIRED:
        if (env.get(k) or "").strip() not in ("", "0"):
            raise ValueError("unwired_flag:" + k)
    cfg = accumulator_config(env)
    for k in _GATE_UNSUPPORTED:
        if getattr(cfg, k) is not None:
            raise ValueError("unsupported_check:" + k)
    taker = env.get(ACC_TAKER_COMPLETE_ENV, "") == "1"
    if taker:
        taker_complete_config(env)     # a bad taker value refuses everything
    elif (env.get(ACC_TAKER_COMPLETE_ENV) or "").strip() not in ("", "0"):
        raise ValueError("bad_value:" + ACC_TAKER_COMPLETE_ENV)
    if cfg.open_min_edge_ticks is None and not cfg.reward_select \
            and not taker:
        raise ValueError("no_check_configured")
    if cfg.reward_select and (cfg.reward_max_target is None or
                              cfg.reward_max_target <= 0):
        raise ValueError("reward_max_target_required")
    return cfg


def order_gate_boot(env: Optional[Mapping[str, str]] = None) -> Dict[str, object]:
    """The gate as this process runs it, for the engine's boot log (a
    deployment is verified from its own output). Never raises."""
    try:
        cfg = order_gate_config(env)
    except Exception as exc:                              # noqa: BLE001
        return {"on": True, "config_error": str(exc)[:80],
                "effect": "all new exposure refused"}
    out: Dict[str, object] = {
        "on": True, "refuse_only": True, "taker": False,
        "reward_select": cfg.reward_select,
        "reward_max_target": None if cfg.reward_max_target is None
        else str(cfg.reward_max_target),
        "open_min_edge_ticks": cfg.open_min_edge_ticks,
        "open_max_fair_age_s": cfg.open_max_fair_age_s}
    if acc_taker_complete_on(env):
        tc = taker_complete_config(env)      # validated just above
        out["taker"] = "completion_only"
        out["taker_complete"] = {
            "pair_cap": str(tc.pair_cap), "min_margin": str(tc.min_margin),
            "max_usd": str(tc.max_usd), "max_count": tc.max_count,
            "min_gain_usd": str(tc.min_gain_usd),
            "slippage_ticks": tc.slippage_ticks, "stage": TAKER_STAGE,
            "needs": "PMUS_TWO_SIDED_ALLOW_TAKER=1 (separate authorization)"}
    return out


def open_refusal(cfg: Config, venue: Venue, side: str, px: D, qty: D,
                 deficit: D, fair_yes: Optional[D] = None,
                 fair_age_s: Optional[float] = None,
                 reward_target: Optional[D] = None) -> Optional[str]:
    """Why a NEW-EXPOSURE bid (`deficit` = other side held - this side held
    <= 0) is refused, or None. Same checks, same order and same fail-closed
    reasons as the replayed controller (_open_select): no fresh fair, no
    programme or an unknown target size are refusals."""
    if deficit > 0:
        return None                    # completes held inventory: not gated
    book = Book(ZERO, ONE, fair_yes=fair_yes, fair_age_s=fair_age_s,
                reward_target=reward_target)
    return _open_select(cfg, venue, book, side, px, qty)
