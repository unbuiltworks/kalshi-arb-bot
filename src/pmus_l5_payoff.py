"""L5 PAYOFF: two-outcome inventory economics for the L5 brain (pure).

Engine flag PMUS_L5_PAYOFF=1 (default OFF). Issue #251, 3 Dec 2026.

WHAT IT ANSWERS. For one market holding YES and NO inventory, what is the
P&L if YES settles and if NO settles, and how many more contracts of a side
is it worth buying at a given price, counting what the position already
holds? The existing controller judges a bid in isolation (conservative fair
- price >= min edge) and pairs on `price + held-side average <= PAIR_CAP`;
neither sees the two settlement outcomes, so it can average down blindly,
keep hedging a position that is already locked in profit, or buy an
expensive hedge that gives up more expected value than it removes risk.

ACCOUNTING (exact, the engine's own book). The engine keeps, per side, the
contracts held `pos[s]` and the net cash paid `cost[s]`; a SELL fill takes
its proceeds off `cost[s]` (Engine._record_fill), so realized exits are
already inside `cost`. With C = cost[YES] + cost[NO] + fees:

    P&L if YES settles = pos[YES] - C          P&L if NO settles = pos[NO] - C

PMUS NETTING. The venue nets YES against NO in one market (its position is
signed), so holding y YES and n NO is venue position y - n plus cash. The
two outcome numbers above are identical under netting: a contract pair
pays $1 either way, whether the venue nets it now or at settlement. Buying
NO at p while net long YES is, at the venue, selling YES at 1 - p; the
payoff, the fee formula (theta * p * (1 - p), symmetric) and these
functions agree. So a "realized exit" of the over-weight side is expressed
as a BUY of the other side; nothing here needs (or sends) a SELL.

THE OBJECTIVE. For a BUY of q contracts of side s at price p, conservative
per-contract edge e (the engine's `best_bid_admit` net: conservative fair
- p - fee - adverse-selection haircut + VERIFIED reward only, minus the
extra payoff haircut) and the outcomes after the trade O_yes(q), O_no(q):

    J(q) = q * e  +  risk * min(O_yes(q), O_no(q))

i.e. conservative expected value plus a weight on the WORST settled
outcome (mean / worst-case). With risk = 0 it is pure conservative EV.
Consequences (all tested):
  - buying the SHORT side (the outcome currently worse) up to equalisation
    raises the worst outcome at rate (1 - p) per contract, so an
    inexpensive hedge / lock passes even at a small negative edge, and at
    zero edge the plan equalises the outcomes; beyond equalisation it only
    adds exposure;
  - adding to the HEAVY side lowers the worst outcome by p per contract
    and must out-earn risk * p -- no blind averaging down, no concentration
    for a sliver of edge. The OPENING clip of a flat market is judged at
    open_risk (default 0: the engine's own admission decides it), so the
    weight manages inventory and does not simply stop trading;
  - a hedge whose conservative edge is below -hedge_max_cost per contract
    is refused whatever risk it removes (no unnecessary hedging), and a
    negative-edge buy is never sized past equalisation;
  - PROFIT PROTECTION: once both outcomes are >= 0 (locked), a buy may not
    take the worse outcome below keep * the locked amount;
  - reward enters ONLY through e, i.e. as the engine's verified incremental
    reward (0 today). Projected / pending / skipped rewards never count.

J is concave in q (linear EV plus a minimum of linear functions) and the profit floor
is an interval in q, so the optimum is at 0, the size cap or one of the
breakpoints (equalisation, zero crossing, the floor); those are evaluated
exactly, fee included. The caller can only use the answer to SHRINK or
DROP an order the engine already admitted: every cap, clip, pair-cost
ceiling, loss stop and gate stays above this module.

No fair (edge unknown) -> {"qty": None, "why": "no_fair"}: the caller keeps
its own decision (fail closed is the engine's: new exposure without a fair
is already refused there)."""
from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal as D
from typing import Any, Callable, Dict, Iterable, Mapping, Optional

ZERO = D(0)
ONE = D(1)
SIDES = ("YES", "NO")
LABEL = ("payoff under each settlement outcome from the book's own pos / "
         "cost; not realized until settlement")


def _d(v: Any, default: Any = ZERO) -> D:
    try:
        if v is None or isinstance(v, bool):
            return D(str(default))
        x = D(str(v))
        return x if x.is_finite() else D(str(default))
    except (ArithmeticError, ValueError, TypeError):
        return D(str(default))


def other(side: str) -> str:
    return "NO" if side == "YES" else "YES"


def outcomes(pos: Mapping[str, Any], cost: Mapping[str, Any],
             fees: Any = 0) -> Dict[str, D]:
    """P&L under each settlement: {"YES": pos_yes - C, "NO": pos_no - C}."""
    c = _d(cost.get("YES")) + _d(cost.get("NO")) + _d(fees)
    return {s: _d(pos.get(s)) - c for s in SIDES}


def state(pos: Mapping[str, Any], cost: Mapping[str, Any],
          fees: Any = 0) -> Dict[str, Any]:
    """Both outcomes, the worst / best, whether the position is LOCKED
    (no settlement loses), the short side (worse outcome) and the gap
    (contracts of the short side that equalise the outcomes)."""
    o = outcomes(pos, cost, fees)
    worst, best = min(o.values()), max(o.values())
    short = None if o["YES"] == o["NO"] else (
        "YES" if o["YES"] < o["NO"] else "NO")
    held = any(_d(pos.get(s)) > 0 for s in SIDES)
    # LOCKED: inventory held and no settlement loses (a flat market is not)
    return {"pnl_yes": o["YES"], "pnl_no": o["NO"], "worst": worst,
            "best": best, "locked": bool(held and worst >= 0),
            "short": short,
            "gap": best - worst,
            "held": {s: _d(pos.get(s)) for s in SIDES}}


def after_buy(pos: Mapping[str, Any], cost: Mapping[str, Any], side: str,
              px: Any, qty: Any, fee: Any = 0) -> tuple:
    """(pos, cost) after buying `qty` of `side` at `px` (fee added to the
    side's cost, so it lowers both outcomes)."""
    p = {s: _d(pos.get(s)) for s in SIDES}
    c = {s: _d(cost.get(s)) for s in SIDES}
    q = _d(qty)
    p[side] += q
    c[side] += q * _d(px) + _d(fee)
    return p, c


def lock_price(pos: Mapping[str, Any], cost: Mapping[str, Any],
               fees: Any = 0) -> Optional[Dict[str, Any]]:
    """The highest price at which buying the short side's gap locks both
    outcomes >= 0 (fee excluded), or None when nothing is short or no
    price < 1 locks. Buying `gap` of the short side at p makes both
    outcomes equal to best - gap * p."""
    st = state(pos, cost, fees)
    if st["short"] is None or st["gap"] <= 0 or st["best"] <= 0:
        return None
    px = st["best"] / st["gap"]
    if px <= 0:
        return None
    return {"side": st["short"], "qty": st["gap"], "max_px": min(px, ONE)}


def objective(o: Mapping[str, D], ev: D, risk: D) -> D:
    return ev + risk * min(o["YES"], o["NO"])


def _floor_q(x: D, step: D) -> D:
    if x <= 0:
        return ZERO
    return (x / step).to_integral_value(rounding=ROUND_DOWN) * step


def buy_plan(pos: Mapping[str, Any], cost: Mapping[str, Any], side: str,
             px: Any, max_qty: Any, edge_pc: Any, cfg: Mapping[str, Any],
             fee_fn: Optional[Callable[[D, D], D]] = None,
             step: Any = "0.01", fees: Any = 0,
             ahead: Iterable = ()) -> Dict[str, Any]:
    """The payoff-optimal quantity (<= max_qty, in `step`s) of a BUY of
    `side` at `px`. `edge_pc` is the conservative per-contract edge (None
    = no fair). `ahead`: (side, px, qty) bids of this market assumed to
    fill BEFORE this one (the same side's resting bids: the conservative
    order for concentration). cfg: risk (>= 0), keep (0..1), hedge_max_cost
    (USD per contract >= 0), min_gain (USD per contract >= 0).

    Returns {"qty": D or None, "why", "before", "after", "dj", "dev",
    "dworst", "locks", "lock"} (decimals as Decimal)."""
    st_step = _d(step, "0.01")
    if st_step <= 0:
        st_step = D("0.01")
    side = "YES" if str(side).upper() == "YES" else "NO"
    p0 = {s: _d(pos.get(s)) for s in SIDES}
    c0 = {s: _d(cost.get(s)) for s in SIDES}
    for s_, px_, q_ in ahead or ():
        s_ = "YES" if str(s_).upper() == "YES" else "NO"
        p0, c0 = after_buy(p0, c0, s_, px_, q_)
    before = state(p0, c0, fees)
    out: Dict[str, Any] = {"qty": None, "why": None, "before": before,
                           "after": None, "dj": None, "dev": None,
                           "dworst": None, "locks": False,
                           "lock": lock_price(p0, c0, fees)}
    if edge_pc is None:
        out["why"] = "no_fair"
        return out
    e = _d(edge_pc)
    p = _d(px)
    top = _floor_q(_d(max_qty), st_step)
    if not (ZERO < p < ONE) or top <= 0:
        out.update(qty=ZERO, why="nothing_to_size")
        return out
    risk = max(ZERO, _d(cfg.get("risk"), "0"))
    # a FLAT market (nothing held, nothing ahead): the opening clip is
    # judged at `open_risk` (default 0 = the engine's own admission
    # stands); every later addition sees the position and pays `risk`
    flat = not any(v > 0 for v in before["held"].values())
    if flat:
        risk = max(ZERO, _d(cfg.get("open_risk"), "0"))
    keep = min(ONE, max(ZERO, _d(cfg.get("keep"), "0.5")))
    hmax = max(ZERO, _d(cfg.get("hedge_max_cost"), "0"))
    gmin = max(ZERO, _d(cfg.get("min_gain"), "0"))
    fee = fee_fn or (lambda _p, _q: ZERO)
    short = before["short"] == side
    gap = before["gap"] if short else ZERO
    if e < 0:
        # a negative-edge buy is only ever a HEDGE: the short side, at a
        # bounded give-up, never sized past equalisation
        if not short:
            out.update(qty=ZERO, why="negative_edge_not_a_hedge")
            return out
        if -e > hmax:
            out.update(qty=ZERO, why="hedge_too_expensive")
            return out
        top = min(top, _floor_q(gap, st_step))
        if top <= 0:
            out.update(qty=ZERO, why="nothing_to_hedge")
            return out
    # PROFIT PROTECTION: only a strictly positive locked amount is guarded
    floor = keep * before["worst"] if before["locked"] and \
        before["worst"] > 0 else None
    # cfg["floor_abs"]: an explicit protected floor (e.g. a ratcheted peak
    # locked profit) replacing keep x current worst. The worst outcome is
    # concave (min of two linear functions) in q, so a quantity that holds
    # the floor holds it at EVERY partial fill too; other resting bids are
    # never assumed to fill (no offsetting fill is relied on).
    if cfg.get("floor_abs") is not None and before["locked"]:
        floor = _d(cfg["floor_abs"])

    def outc(q: D) -> Dict[str, D]:
        pp, cc = after_buy(p0, c0, side, p, q, fee(p, q) if q > 0 else 0)
        return outcomes(pp, cc, fees)

    def jv(q: D) -> D:
        return objective(outc(q), q * e, risk)

    # breakpoints: equalisation, the side's zero crossings, the floor
    cands = {ZERO, top}
    if short and gap > 0:
        cands.add(_floor_q(gap, st_step))
    o_side = before["pnl_yes"] if side == "YES" else before["pnl_no"]
    o_oth = before["pnl_no"] if side == "YES" else before["pnl_yes"]
    if o_side < 0:
        cands.add(_floor_q(-o_side / (ONE - p), st_step))
    if o_oth > 0:
        cands.add(_floor_q(o_oth / p, st_step))
    if floor is not None and o_oth > floor:
        cands.add(_floor_q((o_oth - floor) / p, st_step))
    # each breakpoint is rounded down to the step: try the next step too
    cands |= {c + st_step for c in cands}
    j0 = jv(ZERO)
    best_q, best_j = ZERO, j0
    for q in sorted(c for c in cands if ZERO < c <= top):
        o = outc(q)
        if floor is not None and min(o.values()) < floor:
            continue
        j = objective(o, q * e, risk)
        if j - j0 < gmin * q:
            continue
        if j > best_j:
            best_q, best_j = q, j
    o1 = outc(best_q)
    w0 = before["worst"]
    w1 = min(o1.values())
    out.update(qty=best_q, after={"pnl_yes": o1["YES"], "pnl_no": o1["NO"],
                                  "worst": w1, "locked": bool(
                                      w1 >= 0 and (best_q > 0 or
                                                   before["locked"]))},
               dj=best_j - j0, dev=best_q * e, dworst=w1 - w0,
               locks=bool(best_q > 0 and w1 >= 0 and w0 < 0))
    if best_q <= 0:
        out["why"] = ("protect_locked_profit" if floor is not None and
                      e >= 0 else "no_positive_value")
    else:
        out["why"] = ("locks_both_outcomes" if out["locks"] else
                      "hedge" if e < 0 else
                      "reduces_worst_case" if w1 > w0 else
                      "positive_value")
    return out


def config(env: Mapping[str, str]) -> Dict[str, D]:
    """The payoff knobs from the environment (every value bounded)."""
    def g(name: str, default: str, lo: str, hi: str) -> D:
        v = _d(env.get(name), default) if (env.get(name) or "").strip() \
            else D(default)
        return min(D(hi), max(D(lo), v))
    return {"risk": g("PMUS_L5_PAYOFF_RISK", "0.25", "0", "5"),
            "open_risk": g("PMUS_L5_PAYOFF_OPEN_RISK", "0", "0", "5"),
            "keep": g("PMUS_L5_PAYOFF_KEEP", "0.5", "0", "1"),
            "hedge_max_cost": g("PMUS_L5_PAYOFF_HEDGE_MAX_COST", "0.02",
                                "0", "0.5"),
            "min_gain": g("PMUS_L5_PAYOFF_MIN_GAIN", "0", "0", "0.5"),
            "as_usd": g("PMUS_L5_PAYOFF_AS_USD", "0", "0", "0.5")}


def brief(plan: Mapping[str, Any]) -> Dict[str, Any]:
    """A JSON-safe one-line summary of a buy_plan result."""
    def s(v: Any) -> Any:
        if isinstance(v, D):
            return str(v.quantize(D("0.0001")))
        if isinstance(v, Mapping):
            return {k: s(x) for k, x in v.items() if k != "held"}
        return v
    return {k: s(plan.get(k)) for k in ("qty", "why", "before", "after",
                                        "dj", "dev", "dworst", "locks")}


def best_bid(pos: Mapping[str, Any], cost: Mapping[str, Any], side: str,
             prices: Iterable, edge_fn: Callable[[D], Any], max_qty: Any,
             cfg: Mapping[str, Any], decay: Any = "0.5", step: Any = "0.01",
             ahead: Iterable = (), fees: Any = 0) -> Optional[Dict[str, Any]]:
    """ACTIVE generation (PMUS_L5_PAYOFF_ACTIVE): the maker bid on `side`
    that best improves the whole position. `prices`: candidate prices,
    touch first (each deeper tick k is weighted decay**k, a fill-rate
    proxy: a deeper bid is cheaper if it fills but fills less often).
    edge_fn(px) -> conservative per-contract edge or None (no fair).
    Returns the best {"px", "qty", "dj", "score", "k", "why", "locks",
    "after"} with a positive quantity, or None. Caps / limits are the
    caller's: it re-sizes or refuses, never this function."""
    dec = _d(decay, "0.5")
    best = None
    for k, px in enumerate(prices or ()):
        p = _d(px)
        e = edge_fn(p)
        if e is None:
            continue
        r = buy_plan(pos, cost, side, p, max_qty, e, cfg, step=step,
                     fees=fees, ahead=ahead)
        if not r["qty"] or r["qty"] <= 0 or r["dj"] is None or r["dj"] <= 0:
            continue
        sc = r["dj"] * (dec ** k)
        if best is None or sc > best["score"]:
            best = {"px": p, "qty": r["qty"], "dj": r["dj"], "score": sc,
                    "k": k, "why": r["why"], "locks": r["locks"],
                    "after": r["after"]}
    return best


def retain(pos: Mapping[str, Any], cost: Mapping[str, Any], side: str,
           rest_px: Any, rest_qty: Any, best: Optional[Mapping[str, Any]],
           edge_fn: Callable[[D], Any], cfg: Mapping[str, Any],
           k_rest: int = 0, decay: Any = "0.5", step: Any = "0.01",
           min_dj: Any = "0.01", rel: Any = "0.25",
           fees: Any = 0) -> Dict[str, Any]:
    """REPRICE HYSTERESIS for an ACTIVE resting bid (rest_px, remaining
    rest_qty). Keep it -- and its queue place -- unless the economics
    MATERIALLY changed:
      * it no longer adds value at its own price (dj <= 0 / no fair), or
      * it is now larger than the position wants (excess exposure), or
      * the best candidate beats it by more than max(min_dj, rel x its
        own score) (a better price / size worth a lost queue place), or
      * after fills its remainder is below half of what the position
        now wants (replenish).
    A touch move alone never reprices. Returns {"keep", "why"}."""
    p = _d(rest_px)
    q = _d(rest_qty)
    e = edge_fn(p)
    if e is None:
        return {"keep": False, "why": "no_fair"}
    r = buy_plan(pos, cost, side, p, q, e, cfg, step=step, fees=fees)
    if not r["qty"] or r["qty"] <= 0 or r["dj"] is None or r["dj"] <= 0:
        return {"keep": False, "why": "no_value_at_rest"}
    if r["qty"] < q:
        return {"keep": False, "why": "excess_qty"}
    sc = r["dj"] * (_d(decay, "0.5") ** int(k_rest))
    if best is not None:
        if _d(best["qty"]) > 2 * q and _d(best["px"]) == p:
            return {"keep": False, "why": "replenish"}
        gain = _d(best["score"]) - sc
        if gain > max(_d(min_dj), _d(rel) * sc):
            return {"keep": False, "why": "materially_better"}
    return {"keep": True, "why": "economics_unchanged"}


def _as_buy(o: Mapping[str, Any]) -> tuple:
    """(side, px, qty) of a fillable order as a BUY: PMUS netting makes a
    SELL of s at p a BUY of the other side at 1 - p (module docstring)."""
    s = "YES" if str(o.get("side")).upper() == "YES" else "NO"
    p, q = _d(o.get("px")), max(ZERO, _d(o.get("qty")))
    if str(o.get("action") or "BUY").upper() == "SELL":
        return other(s), ONE - p, q
    return s, p, q


def whole_floor(pos: Mapping[str, Any], cost: Mapping[str, Any],
                orders: Iterable, keep: Any = 1, fees: Any = 0,
                new: Optional[Mapping[str, Any]] = None,
                step: Any = "0.01") -> Dict[str, Any]:
    """WHOLE-POSITION LOCK FLOOR (PMUS_L5_PAYOFF_KEEP=1 in the engine).

    Floor w_f = keep x the CURRENT worst outcome while the position is
    locked with worst > 0 (the same guard as buy_plan), never the level
    after queued orders. 2-vertex reduction (BUY-only orders, outcomes
    linear in each order's filled fraction): over every fill state of the
    outstanding orders, the YES outcome is lowest when every fillable NO
    order fills and no YES order does, and vice versa, so the floor holds
    at EVERY fill state iff, per side s,

        used[s] = sum(q * p, every fillable order on s) <= O_other(s) - w_f

    with O_other(YES) = the NO-settlement P&L and vice versa. `orders`:
    every fillable order of the market -- resting, cancel-pending,
    in-flight / uncertain reservations, partial-fill remainders, ladder
    levels -- as mappings {id, side, px, qty (remaining), action ("BUY" /
    "SELL"), at (placement time; newer = larger)}; id None = cannot be
    cancelled (a reservation). Opposite-side orders never enter a side's
    sum. When a side is over budget, its cancellable orders are chosen
    NEWEST FIRST until it fits ("cancel"); what cannot be fixed by
    cancelling is "breach". `new`: an order to admit (same mapping, no
    id): "new_max_qty" is the most it may be (in `step`s) beside EVERY
    fillable order on its side, cancel-pending ones included (a cancel
    is only final once confirmed); "new_ok" whether its qty fits.

    Returns {"floor", "budget", "used", "cancel", "breach", "ok",
    "new_ok", "new_max_qty"}; floor None = nothing locked (no constraint).
    """
    st = state(pos, cost, fees)
    k = min(ONE, max(ZERO, _d(keep, "1")))
    floor = k * st["worst"] if st["locked"] and st["worst"] > 0 else None
    out: Dict[str, Any] = {"floor": floor, "budget": {}, "used": {},
                           "cancel": [], "breach": {}, "ok": True,
                           "new_ok": True, "new_max_qty": None}
    norm = []
    for o in orders or ():
        s, p, q = _as_buy(o)
        if q > 0:
            norm.append((s, p, q, o.get("id"), _d(o.get("at"))))
    for s in SIDES:
        out["used"][s] = sum((p * q for s_, p, q, _i, _a in norm if s_ == s),
                             ZERO)
    if floor is None:
        return out
    opp = {"YES": st["pnl_no"], "NO": st["pnl_yes"]}
    for s in SIDES:
        bud = opp[s] - floor
        out["budget"][s] = bud
        used = out["used"][s]
        if used <= bud:
            continue
        for s_, p, q, oid, _a in sorted(
                (x for x in norm if x[0] == s and x[3] is not None),
                key=lambda x: -x[4]):
            if used <= bud:
                break
            out["cancel"].append(oid)
            used -= p * q
        if used > bud:
            out["breach"][s] = used - bud
        out["used_after_cancel"] = dict(out.get("used_after_cancel") or {},
                                        **{s: used})
    out["ok"] = not out["cancel"] and not out["breach"]
    if new is not None:
        # a cancel only takes effect when the venue confirms it: until then
        # the order can fill, so the room is judged on the full sum
        s, p, q = _as_buy(new)
        left = out["budget"][s] - out["used"][s]
        st_step = _d(step, "0.01")
        out["new_max_qty"] = _floor_q(left / p, st_step) if p > 0 else ZERO
        out["new_ok"] = p * q <= left
    return out


def taker_complete(pos: Mapping[str, Any], cost: Mapping[str, Any],
                   side: str, levels: Iterable, fee_fn: Callable[[list], Any],
                   max_qty: Any, step: Any = "0.01", min_lock: Any = "0.005",
                   fees: Any = 0) -> Dict[str, Any]:
    """TAKER PAYOFF COMPLETION: the IOC BUY of `side` against the visible
    asks `levels` [(px, qty), best first] that makes BOTH settlement
    outcomes >= min_lock after its own taker fees (fee_fn(fills) -> USD for
    the fills list). Pure arithmetic: no fair value is needed, nothing is
    assumed about later fills. Sized to maximise the worst outcome (the
    guaranteed P&L), smallest such quantity on ties, never above max_qty.
    Returns {"qty", "limit", "fills", "fee", "after", "why"}; qty 0 when no
    quantity locks."""
    st_step = _d(step, "0.01")
    p0 = {s: _d(pos.get(s)) for s in SIDES}
    c0 = {s: _d(cost.get(s)) for s in SIDES}
    side = "YES" if str(side).upper() == "YES" else "NO"
    top = _floor_q(_d(max_qty), st_step)
    lv = [(_d(p), _d(q)) for p, q in levels or () if _d(q) > 0
          and ZERO < _d(p) < ONE]
    out = {"qty": ZERO, "limit": None, "fills": [], "fee": ZERO,
           "after": None, "why": "no_depth"}
    if top <= 0 or not lv:
        return out

    def walk(q):
        fills, left = [], q
        for p, avail in lv:
            if left <= 0:
                break
            t = min(left, avail)
            fills.append((p, t))
            left -= t
        return fills if left <= 0 else None

    depth = sum(q for _p, q in lv)
    cands = set()
    cum = ZERO
    for _p, q in lv:
        cum += q
        cands.add(_floor_q(min(cum, top), st_step))
    gap = abs(p0["YES"] - p0["NO"])
    if gap > 0:
        cands.add(_floor_q(min(gap, top, depth), st_step))
    cands |= {c - st_step for c in list(cands)}
    best = None
    for q in sorted(c for c in cands if ZERO < c <= min(top, depth)):
        fills = walk(q)
        if fills is None:
            continue
        f = _d(fee_fn(fills))
        pp, cc = dict(p0), dict(c0)
        for p, t in fills:
            pp, cc = after_buy(pp, cc, side, p, t)
        o = outcomes(pp, cc, _d(fees) + f)
        w = min(o.values())
        if w < _d(min_lock):
            continue
        if best is None or w > best["w"]:
            best = {"w": w, "q": q, "fills": fills, "fee": f, "o": o}
    if best is None:
        out["why"] = "no_profitable_lock"
        return out
    out.update(qty=best["q"], limit=max(p for p, _t in best["fills"]),
               fills=best["fills"], fee=best["fee"],
               after={"pnl_yes": best["o"]["YES"], "pnl_no": best["o"]["NO"],
                      "worst": best["w"]}, why="taker_locks_both_outcomes")
    return out


# ---------------------------------------------------------------------------
# FEE-AWARE COMPLETION PRICE AND WHOLE-POSITION ACTION COMPARISON (offline).
# Issue #251 (2026-12-06). Pure functions; nothing here is called by the
# engine. Fees come from src/pmus_fees (theta * C * p * (1 - p), banker's
# rounding to the cent, per fill with the whole-order cap). The hard floor
# is ALWAYS computed with the GROSS taker fee; the 70% API taker rebate is
# published program terms (docs.polymarket.us/fees) and is reported only on
# separately labelled "modeled_rebate" lines, never inside a floor. Maker
# rebate: this account is below maker Tier 1 (venue: no rebate), so maker
# fills are counted at fee 0 and rebate 0. Liquidity rewards never enter.
# ---------------------------------------------------------------------------

def _gross_taker_fee(fills: Iterable, theta: Any) -> D:
    from src import pmus_fees as FEES
    return sum(FEES.taker_fee_order(list(fills), theta=_d(theta)), ZERO)


def settlement_floor(pos: Mapping[str, Any], cost: Mapping[str, Any],
                     fees: Any = 0) -> D:
    """min(pos_yes, pos_no) - (cost_yes + cost_no + fees): the guaranteed
    settled P&L (the minimum of both outcomes)."""
    return min(outcomes(pos, cost, fees).values())


def max_completion_price(pos: Mapping[str, Any], cost: Mapping[str, Any],
                         target_floor: Any, qty: Any = None,
                         theta: Any = "0.0695", tick: Any = "0.01",
                         taker: bool = True, rebate_pct: Any = 0,
                         fees: Any = 0) -> Dict[str, Any]:
    """Highest price on the `tick` grid at which buying `qty` of the DEFICIT
    side (default: the whole gap) leaves the settlement floor >= target.

    Buying the deficit side raises only that side's quantity; total cost
    rises by q*p + fee. Floor after = min(n_def + q, n_heavy) - C - q*p - fee.
    The tick grid is enumerated exactly with the shared banker's-rounded
    fee (one fill). This is the ONE completion-price implementation shared
    by sports and crypto: src/l5_hybrid_completion.max_completion_price
    delegates here.

    Returns the gross (hard) answer and, labelled, the rebate-adjusted
    model (gross fee minus banker's-rounded rebate) -- NOT cash, never for
    the hard floor. `continuous_*` solve the unrounded equality
    (reference only)."""
    st = state(pos, cost, fees)
    t = _d(tick, "0.01")
    th = _d(theta) if taker else ZERO
    if st["short"] is None:
        return {"side": None, "why": "no_deficit"}
    side = st["short"]
    q = _d(st["gap"] if qty is None else qty)
    rp = min(ONE, max(ZERO, _d(rebate_pct)))
    base_cost = sum((_d(cost.get(s)) for s in SIDES), ZERO) + _d(fees)
    p_def, p_heavy = _d(pos.get(side)), _d(pos.get(other(side)))
    target = _d(target_floor)
    if q <= 0:
        return {"side": side, "qty": q, "why": "no_qty"}

    def floor_at(p: D, rebate: bool) -> tuple:
        fee = _gross_taker_fee([(p, q)], th) if th > 0 else ZERO
        reb = (fee * rp).quantize(D("0.01"), rounding=ROUND_HALF_EVEN) \
            if rebate else ZERO
        fl = min(p_def + q, p_heavy) - base_cost - q * p - fee + reb
        return fl, fee, reb

    def search(rebate: bool) -> Optional[D]:
        # exact enumeration from the top tick down (the method of the
        # hybrid branch's original): no monotonicity assumed across the
        # fee's banker's-rounding steps
        n_ticks = int((ONE / t).to_integral_value(rounding=ROUND_DOWN))
        if n_ticks > 10000:
            raise ValueError("tick grid too large")
        for i in range(n_ticks, 0, -1):
            p = i * t
            if p < ONE and floor_at(p, rebate)[0] >= target:
                return p
        return None

    def continuous(eff: D) -> Optional[D]:
        # q*p + eff*q*p*(1-p) = K  ->  eff*q*p^2 - q(1+eff)p + K = 0
        k = min(p_def + q, p_heavy) - base_cost - target
        if k <= 0:
            return None
        if eff == 0:
            return k / q
        a, b = eff * q, -q * (ONE + eff)
        disc = b * b - 4 * a * k
        if disc < 0:
            return None
        return (-b - disc.sqrt()) / (2 * a)

    out: Dict[str, Any] = {"side": side, "qty": q, "target_floor": target,
                           "theta": th, "floor_now": st["worst"]}
    g = search(False)
    out["max_price_gross"] = g
    out["continuous_gross"] = continuous(th)
    if g is not None:
        fl, fee, _r = floor_at(g, False)
        out.update(floor_at_max_gross=fl, fee_at_max_gross=fee)
    if rp > 0 and th > 0:
        out["modeled_rebate"] = {
            "label": "MODEL ONLY: program-terms rebate, not credited cash",
            "rebate_pct": rp, "max_price": search(True),
            "continuous": continuous(th * (ONE - rp))}
    out["why"] = "ok" if g is not None else "target_unreachable"
    return out


def _apply(pos, cost, side, action, fills, fee):
    """BUY adds contracts and cost; SELL removes contracts and takes the
    proceeds off cost (Engine._record_fill). The fee always adds to cost."""
    p = {s: _d(pos.get(s)) for s in SIDES}
    c = {s: _d(cost.get(s)) for s in SIDES}
    for px, q in fills:
        if action == "SELL":
            p[side] -= q
            c[side] -= q * px
        else:
            p[side] += q
            c[side] += q * px
    c[side] += fee
    return p, c


def _pending_states(pending: list) -> list:
    """Fill states of outstanding orders that bound the floor. Outcomes are
    linear in each order's filled fraction, so the extremes are 0/1 per
    order: every subset for <= 8 orders, else none / all / all of one
    side's BUY-equivalents (the 2-vertex reduction of whole_floor)."""
    n = len(pending)
    if n <= 8:
        return [[pending[i] for i in range(n) if m >> i & 1]
                for m in range(1 << n)]
    ys = [o for o in pending if _as_buy(o)[0] == "YES"]
    ns = [o for o in pending if _as_buy(o)[0] == "NO"]
    return [[], list(pending), ys, ns]


def compare_actions(pos: Mapping[str, Any], cost: Mapping[str, Any],
                    pending: Iterable = (), *, side: Optional[str] = None,
                    qty: Any = None, rest_px: Any = None,
                    ask_levels: Iterable = (), take_limit: Any = None,
                    bid_levels: Iterable = (), reduce_qty: Any = None,
                    theta: Any = "0.0695", rebate_pct: Any = 0,
                    partial: Iterable = ("0.5",), fees: Any = 0,
                    prob_yes: Any = None, step: Any = "0.01"
                    ) -> Dict[str, Any]:
    """WHOLE-POSITION comparison of HOLD / REST (post-only bid on the
    deficit side, maker: fee 0, no rebate) / TAKE (marketable limit BUY at
    `take_limit`, only visible depth at or below it) / REDUCE (taker SELL
    of the heavy side into `bid_levels`).

    Every action is judged on the SAME joint scenarios: the new order fills
    0, each `partial` fraction, or fully (no atomicity; latency can leave a
    marketable order unfilled), crossed with every fill state of the
    already-outstanding `pending` orders (resting, cancel-pending, reserved;
    {side, px, qty, action}; maker, fee 0). Per action: `floor_full` (new
    order full, no pending fill), `floor_worst` over all scenarios, gross
    fee at full fill and -- only with prob_yes -- `ev_full_model`, kept apart
    from floors. The modeled API rebate is a separate labelled line and
    never changes a floor or the ranking; rewards never enter. Ranking:
    highest floor_worst, then floor_full (a floor ranking, not EV)."""
    st = state(pos, cost, fees)
    stp = _d(step, "0.01")
    deficit = (side or st["short"] or "YES").upper()
    heavy = other(deficit)
    q = _d(st["gap"] if qty is None else qty)
    th, rp = _d(theta), min(ONE, max(ZERO, _d(rebate_pct)))
    fr = [ZERO] + [_d(f) for f in partial if ZERO < _d(f) < ONE] + [ONE]
    pend = [o for o in (pending or ()) if _d(o.get("qty")) > 0]
    pstates = _pending_states(pend)

    def walk(levels, limit, want, buy=True):
        fills, left = [], want
        for p, avail in levels:
            p, avail = _d(p), _d(avail)
            if left <= 0:
                break
            if avail <= 0:
                continue
            if limit is not None and (p > limit if buy else p < limit):
                break
            t_ = min(left, avail)
            fills.append((p, t_))
            left -= t_
        return fills

    def scale(fills, f):
        tot = _floor_q(sum((t_ for _p, t_ in fills), ZERO) * f, stp)
        out_, left = [], tot
        for p, t_ in fills:
            if left <= 0:
                break
            u = min(t_, left)
            out_.append((p, u))
            left -= u
        return out_

    def evaluate(name, act_side, action, full_fills, taker):
        rows = []
        for f in fr:
            fills = scale(full_fills, f)
            fee = _gross_taker_fee(fills, th) if taker and fills else ZERO
            p1, c1 = _apply(pos, cost, act_side, action, fills, fee)
            for ps in pstates:
                pp, cc = p1, c1
                for o in ps:
                    s_, px_, q_ = _as_buy(o)
                    pp, cc = after_buy(pp, cc, s_, px_, q_)
                rows.append(settlement_floor(pp, cc, fees))
        fee_full = (_gross_taker_fee(full_fills, th)
                    if taker and full_fills else ZERO)
        pf, cf = _apply(pos, cost, act_side, action, full_fills, fee_full)
        o_full = outcomes(pf, cf, fees)
        res = {"action": name, "side": act_side, "order_action": action,
               "fills_full": full_fills,
               "qty_full": sum((t_ for _p, t_ in full_fills), ZERO),
               "fee_gross_full": fee_full,
               "floor_full": min(o_full.values()),
               "floor_worst": min(rows), "scenarios": len(rows)}
        if taker and rp > 0 and fee_full > 0:
            res["modeled_rebate"] = {
                "label": "MODEL ONLY: not credited cash; excluded from floors",
                "amount": (fee_full * rp).quantize(
                    D("0.01"), rounding=ROUND_HALF_EVEN)}
        if prob_yes is not None:
            py = _d(prob_yes)
            res["ev_full_model"] = py * o_full["YES"] + \
                (ONE - py) * o_full["NO"]
        return res

    acts = [evaluate("HOLD", deficit, "BUY", [], False)]
    if rest_px is not None and q > 0:
        acts.append(evaluate("REST", deficit, "BUY",
                             [(_d(rest_px), q)], False))
    if take_limit is not None and q > 0:
        fl = walk(ask_levels, _d(take_limit), q, True)
        if fl:
            acts.append(evaluate("TAKE", deficit, "BUY", fl, True))
    rq = min(_d(reduce_qty), _d(pos.get(heavy))) \
        if reduce_qty is not None else ZERO
    if rq > 0:
        fl = walk(bid_levels, None, rq, False)
        if fl:
            acts.append(evaluate("REDUCE", heavy, "SELL", fl, True))
    ranked = sorted(acts, key=lambda a: (a["floor_worst"], a["floor_full"]),
                    reverse=True)
    return {"actions": acts, "best_by_floor": ranked[0]["action"],
            "deficit_side": deficit, "pending_orders": len(pend),
            "note": ("floors use gross taker fees; fills are never assumed; "
                     "no reward or rebate in any floor")}


# ---------------------------------------------------------------------------
# compare_action: SCENARIO-WEIGHTED incremental value of one candidate order
# set given pending orders (formerly src/l5_hybrid_action_value.compare_action,
# which now re-exports this). compare_actions (plural) ranks HOLD / REST /
# TAKE / REDUCE by settlement floor on enumerated fill states;
# compare_action (singular) scores caller-supplied causal fill paths.
# ---------------------------------------------------------------------------

def compare_action(*, inventory, pending, candidate, scenarios):
    """inventory=(YES qty, NO qty, net cash cost).
    pending and candidate: sequences of (side, BUY/SELL, qty, price, theta).
    scenarios: weight, p_up, fills (pending then candidate fractions).
    Returns incremental EV and minimum floor on supplied paths ONLY.
    Not a hard risk check; existing order-plan stress and venue gates
    required. Fees: src/pmus_fees (one fee per order fill)."""
    from src import pmus_fees as FEES

    def num(x):
        v = D(str(x))
        if not v.is_finite():
            raise ValueError("nonfinite input")
        return v

    def unit(x):
        v = num(x)
        if not ZERO <= v <= ONE:
            raise ValueError("probability/fraction outside [0,1]")
        return v
    orders = list(pending) + list(candidate)
    n = len(pending)

    def st(fractions):
        y, no, c = map(num, inventory)
        for (side, action, qty, price, theta), fraction in zip(orders,
                                                              fractions):
            q, p = num(qty) * unit(fraction), num(price)
            if side not in SIDES or action not in ("BUY", "SELL") or \
                    num(qty) <= 0 or not 0 < p < 1:
                raise ValueError("invalid order")
            sign = 1 if action == "BUY" else -1
            c += sign * q * p + FEES.taker_fee_charge(p, q, theta=num(theta))
            if side == "YES":
                y += sign * q
            else:
                no += sign * q
            if min(y, no) < 0:
                raise ValueError("oversell")
        if min(y, no) < 0:
            raise ValueError("negative inventory")
        return y - c, no - c
    mass = delta = D(0)
    floor = None
    for row in scenarios:
        w, p = unit(row["weight"]), unit(row["p_up"])
        fs = list(row["fills"])
        if len(fs) != len(orders):
            raise ValueError("fill vector length")
        a, b = st(fs)
        x, z = st(fs[:n] + [0] * len(candidate))
        mass += w
        delta += w * (p * (a - x) + (1 - p) * (b - z))
        floor = min(a, b) if floor is None else min(floor, a, b)
    if mass != 1:
        raise ValueError("scenario weights must sum to one")
    return {"incremental_ev": delta, "sampled_floor": floor}
