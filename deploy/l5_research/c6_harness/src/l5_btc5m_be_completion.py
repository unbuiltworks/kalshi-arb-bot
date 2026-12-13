"""BTC5m BREAK-EVEN COMPLETION PRICING (C6). DEFAULT OFF.

`L5_BTC5M_BE_COMPLETION` != "ON": nothing here changes any price; every caller keeps its existing path.

Evidence (Campaign 4, 2026-12-13, c4/ONE_SIDED_7.md): in 1335, 1350, 1400 and 1435 the light-side completion
rested 0.07-0.11 below an executable break-even complement price while hundreds to thousands of shares traded
through it; the bid climbed one tick per ~21-27 s replace cycle and adaptive completion chose HOLD_BETTER.

When the inventory is one-sided (heavy filled, light side short) and the window is inside the completion
cutoff, the light-side completion is a post-only maker BID at

    px = min(BE_cap, light_ask - 1 tick),   BE_cap = floor_cent(1 - heavy_avg - fee - margin)

* jumps straight to px on the first step that sees the fill (no one-tick ladder);
* if light_bid <= BE_cap, px >= light_bid (joins or improves the bid); never crosses (px < ask);
* never above BE_cap (pair cost of the completed gap <= 1 - margin);
* re-evaluated every step, so it tracks the ask within BE_cap.

It only PRICES. Every existing check (unmatched, exposure, subset risk, reserve, cancel-confirmed-before-
replace, exact-order cancel, post-only, no taker) still runs on the order it produces. No reward or rebate.
"""
from __future__ import annotations

import os
from decimal import Decimal as D, InvalidOperation

ENV = "L5_BTC5M_BE_COMPLETION"
MARGIN_ENV = "L5_BTC5M_BE_COMPLETION_MARGIN"
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")
MARGIN_DEFAULT = D("0.00")
MARGIN_MAX = D("0.10")
STATE = "BE_COMPLETION"


def on(env=None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV) == "ON"


def margin(env=None) -> D:
    """margin below a pair cost of 1.00; unset/unparseable/out of [0, 0.10] -> 0.00."""
    env = os.environ if env is None else env
    raw = env.get(MARGIN_ENV)
    if raw is None or str(raw).strip() == "":
        return MARGIN_DEFAULT
    try:
        m = D(str(raw).strip())
    except (InvalidOperation, ValueError):
        return MARGIN_DEFAULT
    if not m.is_finite() or m < ZERO or m > MARGIN_MAX:
        return MARGIN_DEFAULT
    return m


def _d(x):
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def _floor_cent(x):
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def side_quote(side, book):
    """(bid, ask) of `side` from the single UP book; DOWN bid = 1 - UP ask, DOWN ask = 1 - UP bid."""
    if not isinstance(book, dict):
        return None, None
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None, None
    return (b, a) if side == "UP" else (ONE - a, ONE - b)


def be_cap(heavy_avg, fee=ZERO, m=MARGIN_DEFAULT):
    h = _d(heavy_avg)
    if h is None:
        return None
    return _floor_cent(ONE - h - (_d(fee) or ZERO) - (_d(m) or ZERO))


def price(*, side, book, heavy_avg, fee=ZERO, m=MARGIN_DEFAULT):
    """(px or None, trace). px = min(BE_cap, ask - 1 tick); None when unpriceable or below one tick."""
    tr = {"side": side, "margin": str(m)}
    bid, ask = side_quote(side, book)
    cap = be_cap(heavy_avg, fee, m)
    if bid is None or cap is None:
        tr["why"] = "BOOK_UNREADABLE" if bid is None else "COST_UNREADABLE"
        return None, tr
    px = min(cap, _floor_cent(ask - TICK))
    tr.update(bid=str(bid), ask=str(ask), be_cap=str(cap), price=str(px),
              joins_bid=bool(bid <= cap), rule="JOIN_OR_IMPROVE" if bid <= cap else "REST_AT_CAP")
    if px < TICK:
        tr["why"] = "BELOW_TICK"
        return None, tr
    # invariants: never crosses, never above the cap, joins the bid when the bid is admissible
    if not (px < ask and px <= cap and (bid > cap or px >= bid)):
        tr["why"] = "INVARIANT"
        return None, tr
    tr["why"] = "OK"
    return px, tr


def candidate(*, qty, cost, book, t_in_window_s, complete_until_s, fee=ZERO, m=None, p_up=None):
    """PURE candidate action for a single decision engine / execution owner. Submits nothing.

    qty/cost: {"UP": shares, "DOWN": all-in cost} of venue-confirmed inventory. Returns (action or None, trace);
    action = {side, price, qty, post_only: True, kind: "COMPLEMENT", state: BE_COMPLETION,
              payoff_before, payoff_after, min_payoff_improvement, ev_improvement (None without p_up)}.
    Settlement payoffs are net of the completion's cost and fee (no reward or rebate). The owner still runs
    every risk check (unmatched, exposure, subset risk, reserve) and the cancel/replace protocol."""
    m = margin() if m is None else m
    tr = {"rule": "min(BE_cap, ask - 1 tick)"}
    t, cut = _d(t_in_window_s), _d(complete_until_s)
    if t is None or cut is None or t >= cut:
        tr["why"] = "OUTSIDE_COMPLETION_CUTOFF"
        return None, tr
    q = {s: _d(qty.get(s)) or ZERO for s in ("UP", "DOWN")}
    c = {s: _d(cost.get(s)) or ZERO for s in ("UP", "DOWN")}
    if q["UP"] == q["DOWN"]:
        tr["why"] = "NOT_ONE_SIDED"
        return None, tr
    h = "UP" if q["UP"] > q["DOWN"] else "DOWN"
    lt = "DOWN" if h == "UP" else "UP"
    gap = (q[h] - q[lt]).quantize(TICK, rounding="ROUND_FLOOR")
    px, ptr = price(side=lt, book=book, heavy_avg=c[h] / q[h], fee=fee, m=m)
    tr["price"] = ptr
    if px is None or gap <= ZERO:
        tr["why"] = ptr.get("why") if px is None else "NO_GAP"
        return None, tr
    fe = _d(fee) or ZERO

    def pay(qq, cc):
        tot = cc["UP"] + cc["DOWN"]
        return {"UP": qq["UP"] - tot, "DOWN": qq["DOWN"] - tot}

    before = pay(q, c)
    q2, c2 = dict(q), dict(c)
    q2[lt] += gap
    c2[lt] += gap * (px + fe)
    after = pay(q2, c2)
    p = _d(p_up)
    ev = None
    if p is not None and ZERO < p < ONE:
        ev = (p * after["UP"] + (ONE - p) * after["DOWN"]) - (p * before["UP"] + (ONE - p) * before["DOWN"])
    act = {"side": lt, "price": px, "qty": gap, "post_only": True, "kind": "COMPLEMENT", "state": STATE,
           "payoff_before": {k: str(v) for k, v in before.items()},
           "payoff_after": {k: str(v) for k, v in after.items()},
           "min_payoff_improvement": min(after.values()) - min(before.values()), "ev_improvement": ev}
    tr["why"] = "OK"
    return act, tr
