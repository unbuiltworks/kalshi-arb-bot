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
    base = {s: side_bid(book, s) - dep * venue.tick for s in SIDES}
    out = Decision({"YES": None, "NO": None})

    # D: selective taker completion of the deficit side
    if cfg.taker_completion:
        tk = _taker(cfg, venue, book, inv)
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
        if cfg.completion and deficit > 0:
            oa = inv.avg(other[s])
            if oa is not None:
                cap = ONE if (aged and cfg.breakeven_after_age) else cfg.pair_cap
                cap_px = cap - oa - venue.maker_fee(ONE / 2, ONE)
                # step up toward the touch, never cross, never above cap
                tgt = min(side_bid(book, s), _floor_tick(cap_px, venue))
                px = max(px, tgt)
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
        if base[s] + base[other[s]] > cfg.pair_cap and not (cfg.completion and deficit > 0):
            out.why[s] = "pair_cap"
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


def _floor_tick(px: D, venue: Venue) -> D:
    return (px / venue.tick).to_integral_value(rounding="ROUND_FLOOR") * venue.tick


def _taker(cfg: Config, venue: Venue, book: Book,
           inv: Inventory) -> Optional[Tuple[str, D, D]]:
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
                x.floor() >= ZERO and x.total_cost() <= cfg.per_market_usd:
            return (s, ask, q)
    return None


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


# ===================================================== accumulation (P1)
# Issue #251 P1 roadmap (owner, 2026-12): genuine repeated same-side
# accumulation on top of THIS controller, OFFLINE and DEFAULT OFF.
# `accumulate()` is a pure function like `decide()`: no order path, no I/O.
# It reuses this module's Venue fees, Inventory, Book helpers and the
# existing Config limits UNCHANGED (per_market_usd, max_loss_usd,
# max_imbalance, max_qty, qty, px bounds, depth). `decide()` above is not
# modified: with the flag off every output is identical to 78a8e346.
#
# Economics of one candidate BUY (side, px, qty):
#   delta payoff vector  YES/NO (+ VOID when void_px is set): the change in
#                        net settlement payoff of the WHOLE inventory,
#                        all-in (venue fee; PMUS maker fee 0).
#   marginal EV          qty * (worth - haircut - px) - fee, where worth is
#                        the side's LEAST favourable value in the fair band
#                        (YES: lo, NO: 1 - hi) and haircut is the
#                        conditional-on-fill adverse selection per contract
#                        (a maker fill is more likely when the price is
#                        moving against us). Uncredited rewards/rebates: 0.
#   incremental floor    worst-case floor over every corner of the
#                        outstanding orders, after minus before.
#   exposure             booked all-in cost + every resting order's notional
#                        (pending orders ARE exposure).
# No proven accumulation rule exists; nothing here is established by settled
# evidence, and no profitability ranking is implied (replay parity is not
# established). Taker evaluation is computed and logged ONLY: it is never
# executable and there is no authorization path in this module.
ACCUM_ENV = "SPORTS_WINWIN_ACCUMULATION"
ACCUM_LABEL = ("SHADOW accumulation intent: marginal payoff economics; not an "
               "order, not a fill, not realized; taker never executable")


def accumulation_on(env: Optional[Mapping[str, str]] = None) -> bool:
    return (os.environ if env is None else env).get(ACCUM_ENV, "") == "1"


@dataclass(frozen=True)
class AccumConfig:
    limits: Config = CONFIG_B              # existing limits, unchanged
    adverse_haircut: D = D("0.02")         # $/contract, conditional on fill
    taker_haircut: D = ZERO                # taker: price is known at fill
    min_edge_usd: D = ZERO                 # marginal EV must be > this
    max_book_age_s: float = 5.0
    max_fair_age_s: float = 30.0
    min_tte_s: float = 300.0               # no new adds closer than this
    min_remaining: float = 0.15            # game progress: no adds past 85%
    decay_remaining: float = 0.5           # full size above 50% remaining
    decay_tte_s: float = 3600.0            # full size at or beyond this
    min_size_frac: D = D("0.2")
    replenish_frac: D = D("0.5")           # top up below this share resting
    void_px: Optional[D] = None            # VOID settles each contract here


ACCUM_DEFAULT = AccumConfig()


def accum_states(acfg: AccumConfig) -> Tuple[str, ...]:
    return SIDES + (("VOID",) if acfg.void_px is not None else ())


def accum_vector(inv: Inventory, acfg: AccumConfig) -> Dict[str, D]:
    v = inv.payoff_vector()
    if acfg.void_px is not None:
        v["VOID"] = (inv.qty["YES"] + inv.qty["NO"]) * acfg.void_px \
            - inv.total_cost()
    return v


Order = Tuple[str, D, D]


def accum_worst(inv: Inventory, orders: List[Order], venue: Venue,
                acfg: AccumConfig) -> Dict[str, D]:
    """Worst floor, worst imbalance and exposure over every corner of the
    outstanding maker orders (each fills 0 or in full; the payoff is
    linear in each fill so the extremes are at the corners)."""
    floor = min(accum_vector(inv, acfg).values())
    imb = abs(inv.qty["YES"] - inv.qty["NO"])
    for k in range(1, len(orders) + 1):
        for sub in itertools.combinations(orders, k):
            x = inv.copy()
            for s, p, q in sub:
                x.add(s, p, q, venue.maker_fee(p, q))
            floor = min(floor, min(accum_vector(x, acfg).values()))
            imb = max(imb, abs(x.qty["YES"] - x.qty["NO"]))
    usd = inv.total_cost() + sum((p * q + venue.maker_fee(p, q)
                                  for _, p, q in orders), ZERO)
    return {"floor": floor, "imbalance": imb, "usd": usd}


def marginal_ev(side: str, px: D, qty: D, fee: D, fair: Tuple[D, D],
                haircut: D) -> D:
    lo, hi = fair
    worth = lo if side == "YES" else ONE - hi
    return qty * (worth - haircut - px) - fee


def evaluate_add(inv: Inventory, side: str, px: D, qty: D, *,
                 venue: Venue, acfg: AccumConfig, fair: Tuple[D, D],
                 resting: Mapping[str, Optional[Tuple[D, D]]],
                 taker: bool = False) -> Dict[str, object]:
    """Marginal economics of one BUY. For a maker candidate the candidate
    REPLACES this side's resting order; the other side's resting order
    stays in every corner."""
    lim = acfg.limits
    fee = (venue.taker_fee if taker else venue.maker_fee)(px, qty)
    haircut = acfg.taker_haircut if taker else acfg.adverse_haircut
    before_orders = [(s, o[0], o[1]) for s, o in resting.items() if o]
    keep = [(s, o[0], o[1]) for s, o in resting.items()
            if o and s != side]
    x = inv.copy()
    x.add(side, px, qty, fee)
    v0, v1 = accum_vector(inv, acfg), accum_vector(x, acfg)
    b = accum_worst(inv, before_orders, venue, acfg)
    if taker:                       # fills now; resting orders unchanged
        a = accum_worst(x, before_orders, venue, acfg)
    else:                           # resting candidate: judged at 0 and full
        a = accum_worst(inv, keep + [(side, px, qty)], venue, acfg)
    ev = marginal_ev(side, px, qty, fee, fair, haircut)
    other_s = "NO" if side == "YES" else "YES"
    role = ("OPEN" if inv.qty[side] == 0 and inv.qty[other_s] == 0 else
            "COMPLETE" if inv.qty[side] < inv.qty[other_s] else "EXTEND")
    reason = "ok"
    if ev <= acfg.min_edge_usd:
        reason = "marginal_ev_not_positive"
    elif a["usd"] > lim.per_market_usd:
        reason = "limit:per_market_usd"
    elif a["floor"] < -lim.max_loss_usd:
        reason = "limit:max_loss_usd"
    elif a["imbalance"] > lim.max_imbalance and \
            a["imbalance"] > b["imbalance"]:
        reason = "limit:max_imbalance"
    return {"side": side, "px": px, "qty": qty, "fee": fee, "taker": taker,
            "role": role, "ev": ev, "haircut": haircut,
            "delta_vector": {k: v1[k] - v0[k] for k in v0},
            "floor_before": b["floor"], "floor_after": a["floor"],
            "d_floor": a["floor"] - b["floor"], "usd_after": a["usd"],
            "imbalance_after": a["imbalance"], "ok": reason == "ok",
            "reason": reason}


def accum_size(acfg: AccumConfig, tte_s: Optional[float],
               progress: Optional[float] = None) -> D:
    """Adaptive quote size: the base clip decays linearly with time to
    expiry below decay_tte_s (or, for sports, with the remaining share of
    the game below decay_remaining), never below min_size_frac of the clip
    and never above the existing max_qty. Whole contracts."""
    lim = acfg.limits
    if tte_s is not None:
        r = tte_s / acfg.decay_tte_s
    else:
        r = (1.0 - float(progress)) / acfg.decay_remaining
    frac = ONE if r >= 1 else max(acfg.min_size_frac, D(str(round(r, 6))))
    q = (lim.qty * frac).to_integral_value(rounding="ROUND_FLOOR")
    return min(lim.max_qty, max(ONE, q))


def _accum_px(acfg: AccumConfig, venue: Venue, book: Book,
              side: str) -> Tuple[Optional[D], str]:
    lim = acfg.limits
    px = side_bid(book, side) - _depth(lim, book, venue) * venue.tick
    if px < max(lim.px_min, venue.px_min) or px > min(lim.px_max, venue.px_max):
        return None, "boundary_px"
    if px >= side_ask(book, side):
        return None, "would_cross"
    return px, "ok"


def accumulate(acfg: AccumConfig, venue: Venue, book: Book, inv: Inventory,
               resting: Mapping[str, Optional[Tuple[D, D]]], *,
               fair: Optional[Tuple[D, D]], book_age_s: Optional[float],
               fair_age_s: Optional[float], tte_s: Optional[float],
               loss_stopped: Optional[bool],
               credited_reward_usd: Optional[D] = None,
               progress: Optional[float] = None,
               block_reason: Optional[str] = None) -> Dict[str, object]:
    """Per side: NONE / KEEP / NEW / REPLENISH / REPLACE / CANCEL of the
    single maker order, plus a log-only taker evaluation. Asymmetric
    inventory is allowed; the opposite side is never forced (each side is
    quoted only on its own positive marginal EV within the limits)."""
    resting = {s: resting.get(s) for s in SIDES}
    out: Dict[str, object] = {
        "label": ACCUM_LABEL, "flag": ACCUM_ENV,
        "vector_now": accum_vector(inv, acfg),
        "rewards": {"credited_usd": credited_reward_usd, "in_ev": False},
        "taker_eval": {}, "evals": {}, "actions": {}, "status": "RUN",
        "why": "", "block_reason": block_reason, "progress": progress}

    def stop(status: str, why: str) -> Dict[str, object]:
        out["status"], out["why"] = status, why
        out["actions"] = {s: ("CANCEL" if resting[s] else "NONE")
                          for s in SIDES}
        return out

    if loss_stopped is None or loss_stopped:
        return stop("STOP", "loss_stop" if loss_stopped else
                    "loss_state_unknown")
    if book_age_s is None or book_age_s > acfg.max_book_age_s:
        return stop("STOP", "stale_book")
    if book.yes_ask <= book.yes_bid:
        return stop("STOP", "crossed_book")
    if fair is None:
        return stop("HOLD", "no_fair")
    if fair_age_s is None or fair_age_s > acfg.max_fair_age_s:
        return stop("STOP", "stale_fair")
    fair = (D(str(fair[0])), D(str(fair[1])))
    if not (ZERO <= fair[0] <= fair[1] <= ONE):
        return stop("STOP", "bad_fair")
    if tte_s is not None:
        if tte_s < acfg.min_tte_s:
            return stop("HOLD", "near_expiry")
    elif progress is None:
        return stop("HOLD", "no_expiry_info")
    elif not 0.0 <= float(progress) <= 1.0:
        return stop("STOP", "bad_progress")
    elif 1.0 - float(progress) < acfg.min_remaining:
        return stop("HOLD", "near_expiry")

    size = accum_size(acfg, tte_s, progress)
    ctx = dict(resting)
    for s in SIDES:
        # selective taker: computed and logged only, never executable
        ask = side_ask(book, s)
        if venue.px_min <= ask <= venue.px_max:
            t = evaluate_add(inv, s, ask, size, venue=venue, acfg=acfg,
                             fair=fair, resting=ctx, taker=True)
            t.update(executable=False, authorized=False)
            out["taker_eval"][s] = t
        px, why = _accum_px(acfg, venue, book, s)
        want = None
        if px is None:
            out["evals"][s] = {"reason": why}
        else:
            q = size
            e = evaluate_add(inv, s, px, q, venue=venue, acfg=acfg,
                             fair=fair, resting=ctx)
            # shrink to the largest whole size inside every limit
            while not e["ok"] and e["reason"].startswith("limit:") and q > 1:
                q -= 1
                e = evaluate_add(inv, s, px, q, venue=venue, acfg=acfg,
                                 fair=fair, resting=ctx)
            out["evals"][s] = e
            if e["ok"]:
                want = (px, q)
        cur = resting[s]
        if want is None:
            act = "CANCEL" if cur else "NONE"
            ctx[s] = None
        elif cur is None:
            act = "NEW"
        elif cur[0] != want[0]:
            act = "REPLACE"
        elif cur[1] >= acfg.replenish_frac * want[1]:
            act, want = "KEEP", cur                 # keep queue priority
        else:
            act = "REPLENISH"                       # after partial/full fill
        if want is not None:
            ctx[s] = want
        out["actions"][s] = act if want is None else (act, want[0], want[1])
    return out


# ------------------------------------------------ durable state (restart)
@dataclass
class AccumState:
    """Fills and resting orders for one market, reloadable after restart.
    Source of truth stays the venue reconciliation; this is the
    controller's view of it."""
    fills: List[Tuple[str, D, D, D]] = field(default_factory=list)
    resting: Dict[str, Optional[Tuple[D, D]]] = field(
        default_factory=lambda: {"YES": None, "NO": None})

    def inventory(self) -> Inventory:
        inv = Inventory()
        for s, p, q, f in self.fills:
            inv.add(s, p, q, f)
        return inv

    def on_fill(self, side: str, px: D, qty: D, fee: D = ZERO) -> None:
        self.fills.append((side, px, qty, fee))
        o = self.resting.get(side)
        if o is not None:
            left = o[1] - qty
            self.resting[side] = (o[0], left) if left > 0 else None

    def to_json(self) -> Dict[str, object]:
        return {"fills": [[s, str(p), str(q), str(f)]
                          for s, p, q, f in self.fills],
                "resting": {s: None if o is None else [str(o[0]), str(o[1])]
                            for s, o in self.resting.items()}}

    @classmethod
    def from_json(cls, d: Mapping[str, object]) -> "AccumState":
        st = cls()
        st.fills = [(s, D(p), D(q), D(f)) for s, p, q, f in d["fills"]]
        st.resting = {s: None if o is None else (D(o[0]), D(o[1]))
                      for s, o in d["resting"].items()}
        return st
