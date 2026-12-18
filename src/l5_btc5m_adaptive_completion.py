"""BTC5m ADAPTIVE COMPLETION REPRICING (release candidate "B"). DEFAULT OFF.

Arm A (flag off, `Params.adaptive_completion` False) returns the controller's
decision object untouched -- the same object, byte for byte.

Arm B, applied after `_decide_sized` (and after the hybrid layer, which is
off live): when inventory is unbalanced, compare each step

  HOLD     the current inventory plus whatever completion the core
           controller already works on the light side (usually a maker bid
           pinned at floor(cap - held_avg), often far below the book), and
  REPRICE  a single post-only maker BUY of the light side for exactly the
           unmatched quantity, at JOIN (the side's best bid) or PASSIVE
           (one tick behind). Never above the side's bid, never at or above
           its ask: it cannot cross.

Both are scored by expected value under the controller's own p_up:

  EV(x) = EV(inventory) + P_fill(x) * U * (q_light - x - ADVERSE(x))

  * P_fill: pre-registered rung base (JOIN .60, PASSIVE .35, halving per
    further tick), times a QUEUE factor from the recorded depth at the
    touch, times a TIME factor (time remaining / 120 s, capped at 1).
  * ADVERSE: fill-conditioned adverse selection. Live: 62-66% of maker
    completions saw a >=2-tick move against them within 10 s, so a fill is
    valued at the POST-fill price (2.5c JOIN, 2.0c PASSIVE), not mid.
  * No fill is ever assumed; holding is always an alternative. When the
    unmatched (held) side is favoured, q_light is small and HOLD wins, so
    asymmetric inventory is kept. Pairing is never forced.

REPRICE is chosen only when EV(reprice) > EV(hold) + margin AND, if it
fills, the whole-inventory floor stays >= -completion_loss_budget AND the
window worst case stays inside the EXISTING window loss cap and the
campaign loss room (the budget consumes the same room, it is not extra)
AND exposure stays inside max_exposure_usd. No limit is raised.

Churn: the core's resting completion must have rested `min_dwell_s` before
it is replaced; our own order is kept (queue preserved) unless the target
moves >= 2 ticks and it has rested `min_dwell_s`. Replacement is
cancel-first: the new order is placed only on a later step once no other
light-side order (including cancel-pending ones, which can still fill) is
working, so a cancel/fill race cannot over-complete. Every input is read
from inventory/resting/book each step: restart-safe, no hidden state.

The trace (both payoffs, EVs, chosen action) is returned under
`adaptive_completion` and logged on every STEP.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Any, Dict, List, Optional

D = Decimal
ZERO, ONE = D("0"), D("1")
TICK = D("0.01")
AC_REASON = "ADAPTIVE_COMPLETION"
AC_STRATEGY = "STRADDLE"
P_BASE = {"JOIN": D("0.60"), "PASSIVE": D("0.35")}
ADVERSE = {"JOIN": D("0.025"), "PASSIVE": D("0.020")}
QUEUE_REF_SHARES = D("50")
TIME_REF_S = D("120")
MOVE_TICKS = 2
#: WHOLE-POSITION REBALANCE (default OFF; exactly "ON" enables). A maker
#: complement of the light side that strictly improves the WHOLE window's
#: worst settlement outcome (filled inventory + every other outstanding order
#: at its worst fill) is not refused by the completion loss budget (which
#: then binds only on worsening) and is worked at the touch even when the EV
#: gate prefers holding. Every other check is unchanged.
WPR_ENV = "L5_BTC5M_WHOLE_POSITION_REBALANCE"


def whole_position_rebalance_on(env=None) -> bool:
    import os
    return ((env if env is not None else os.environ).get(WPR_ENV) or "") \
        .strip() == "ON"


def improves_worst_case(inv, could, side, px, qty, fee=ZERO) -> bool:
    """True when filling `qty` of `side` at `px` (+fee/ct) strictly lowers
    the worst-case window loss over every subset of the other orders."""
    from src import l5_btc5m_controller as C
    if qty <= 0:
        return False
    inv2 = dict(inv)
    inv2[side] = (inv[side][0] + qty, inv[side][1] + (px + fee) * qty)
    return C.worst_case_loss_usd(inv2, could) < C.worst_case_loss_usd(inv, could)


LOT = D("0.01")


def rebalance_qty(inv, could, side, px, qty_max, fee=ZERO,
                  depth=None) -> Optional[Decimal]:
    """WHOLE-POSITION REBALANCE: the quantity (LOT granularity, <= qty_max,
    <= `depth` when given) of `side` at `px` (+fee/ct) that maximises the
    window's worst settlement outcome over every subset of `could`, or None
    when no quantity strictly improves it. The other outcome may not be
    pushed below the new worst case by the purchase itself (no overshoot).
    The worst loss is a max of convex functions of q, hence convex: its
    lot-step differences are non-decreasing, so the minimising lot is found
    by binary search on the sign of the difference."""
    from src import l5_btc5m_controller as C
    hi = qty_max if depth is None else min(qty_max, depth)
    hi = hi.quantize(LOT, rounding=ROUND_DOWN) if hi is not None else ZERO
    if hi < LOT:
        return None
    other = "DOWN" if side == "UP" else "UP"

    def f(k):
        q_ = LOT * k
        inv2 = dict(inv)
        inv2[side] = (inv[side][0] + q_, inv[side][1] + (px + fee) * q_)
        return C.worst_case_loss_usd(inv2, could)

    #: no overshoot: the other outcome may not fall below this side's
    n = int(min(hi, inv[other][0] - inv[side][0]) / LOT) \
        if inv[other][0] > inv[side][0] else 0
    if n < 1:
        return None
    lo, up = 1, n
    while lo < up:
        mid = (lo + up) // 2
        if f(mid + 1) - f(mid) >= 0:
            up = mid
        else:
            lo = mid + 1
    best = (f(lo), LOT * lo)
    if not best[0] < f(0):
        best = None
    return None if best is None else best[1]


def _d(x: Any) -> Optional[Decimal]:
    try:
        return None if x is None or isinstance(x, bool) else D(str(x))
    except Exception:                                          # noqa: BLE001
        return None


def _q2(x: Decimal) -> Decimal:
    return x.quantize(D("0.0001"))


def side_book(side: str, bid: Decimal, ask: Decimal) -> tuple:
    return (bid, ask) if side == "UP" else (ONE - ask, ONE - bid)


def payoffs(inv: Dict[str, tuple]) -> Dict[str, Decimal]:
    cost = inv["UP"][1] + inv["DOWN"][1]
    return {"UP": inv["UP"][0] - cost, "DOWN": inv["DOWN"][0] - cost}


def ev_of(pay: Dict[str, Decimal], p: Decimal) -> Decimal:
    return p * pay["UP"] + (ONE - p) * pay["DOWN"]


def fill_prob(px: Decimal, sbid: Decimal, depth: Optional[Decimal],
              time_left_s: Optional[Decimal]) -> Dict[str, Any]:
    """P(fill) of a maker BUY at `px` given the side's best bid. Not fitted:
    rung base x queue factor (only at the touch) x time factor."""
    d = int(((sbid - px) / TICK).to_integral_value())
    if d <= 0:
        rung, base = "JOIN", P_BASE["JOIN"]
    else:
        rung, base = "PASSIVE", P_BASE["PASSIVE"] * (D("0.5") ** (d - 1))
    qf = ONE
    if d <= 0 and depth is not None and depth >= 0:
        qf = QUEUE_REF_SHARES / (QUEUE_REF_SHARES + depth)
    tf = ONE
    if time_left_s is not None:
        tf = max(ZERO, min(ONE, time_left_s / TIME_REF_S))
    return {"rung": rung, "ticks_below_bid": d, "p": base * qf * tf,
            "adverse": ADVERSE[rung]}


def _floor_qty(x: Decimal) -> Decimal:
    return x.quantize(D("0.01"), rounding=ROUND_DOWN)


def apply(res: Dict[str, Any], *, book: Any, t_in_window_s: Any,
          inventory: Any, resting: Any, p_up: Any, loss_room_usd: Any,
          params: Any) -> Dict[str, Any]:
    if not getattr(params, "adaptive_completion", False):
        return res
    from src import l5_btc5m_controller as C
    tr: Dict[str, Any] = {"on": True, "action": "NONE"}
    out = dict(res)
    out["adaptive_completion"] = tr
    ev = res.get("evaluation") if isinstance(res.get("evaluation"), dict) \
        else {}
    if "pair_completion" not in ev:
        #: not the straddle step (a hold, a stop, a refusal): untouched
        tr["why"] = "NOT_STRADDLE_STEP"
        return out
    bk = book if isinstance(book, dict) else {}
    bid, ask, p = _d(bk.get("bid")), _d(bk.get("ask")), _d(p_up)
    inv, rest = C._read_inventory(inventory), C._read_resting(resting)  # noqa: SLF001
    budget = _d(getattr(params, "ac_loss_budget_usd", None))
    margin = _d(getattr(params, "ac_ev_margin_usd", None))
    try:
        dwell = float(getattr(params, "ac_min_dwell_s", None))
        t = D(str(float(t_in_window_s)))
        wlen = D(str(float(params.window_s)))
    except (TypeError, ValueError):
        dwell, t, wlen = None, None, None
    if None in (bid, ask, p, inv, rest, budget, margin, dwell, t) \
            or not (ZERO < p < ONE) or budget < 0 or margin < 0 \
            or not (ZERO < bid < ask < ONE):
        tr["why"] = "STATE_UNREADABLE"
        return out
    orders: List[Dict[str, Any]] = list(res.get("orders") or [])
    cancelled = {o.get("id") for o in orders if o.get("op") == "CANCEL"}
    live = [r for r in rest if r["id"] not in cancelled]
    U = abs(inv["UP"][0] - inv["DOWN"][0])
    pay0 = payoffs(inv)
    ev0 = ev_of(pay0, p)
    tr.update(p_up=str(p), payoff_hold={k: str(_q2(v)) for k, v in pay0.items()},
              ev_inventory=str(_q2(ev0)), unmatched=str(U))
    ours_all = [r for r in live if r.get("reason") == AC_REASON
                and not r.get("cancel_pending")]

    def cancel(r, why):
        orders.append({"op": "CANCEL", "id": r["id"]})
        cancelled.add(r["id"])
        tr.setdefault("cancels", []).append({"id": str(r["id"]), "why": why})

    if U <= 0:
        for r in ours_all:
            cancel(r, "AC_BALANCED")
        tr.update(action="CANCEL" if ours_all else "NONE", why="BALANCED")
        out["orders"] = orders
        return out
    hv = "UP" if inv["UP"][0] > inv["DOWN"][0] else "DOWN"
    lt = "DOWN" if hv == "UP" else "UP"
    for r in ours_all:
        if r["side"] != lt:
            cancel(r, "AC_WRONG_SIDE")
    ours = [r for r in ours_all if r["side"] == lt]
    sbid, sask = side_book(lt, bid, ask)
    q_lt = p if lt == "UP" else ONE - p
    depth = _d(bk.get("bid_shares") if lt == "UP" else bk.get("ask_shares"))
    tleft = wlen - t
    core_rest = [r for r in live if r["side"] == lt
                 and r.get("reason") != AC_REASON]
    core_places = [o for o in orders if o.get("op") == "PLACE"
                   and o.get("side") == lt and o.get("reason") != AC_REASON]
    U = _floor_qty(U)

    def scored(px, qty):
        fp = fill_prob(px, sbid, depth, tleft)
        q = min(qty, U)
        val = ev0 + fp["p"] * q * (q_lt - px - fp["adverse"])
        return val, fp

    # HOLD: the existing plan as-is, ours if working, else the core's
    if ours:
        base = max(ours, key=lambda r: r["price"])
        base_px, base_q = base["price"], base["qty"]
    else:
        cands = [(r["price"], r["qty"]) for r in core_rest] + \
            [(_d(o.get("price")), _d(o.get("qty"))) for o in core_places]
        cands = [c for c in cands if c[0] is not None and c[1] is not None]
        base_px, base_q = (max(cands) if cands else (None, None))
    if base_px is not None:
        ev_hold, fph = scored(base_px, base_q)
        tr["hold_order"] = {"price": str(base_px), "qty": str(base_q),
                            "p_fill": str(_q2(fph["p"]))}
    else:
        ev_hold = ev0
    tr["ev_hold"] = str(_q2(ev_hold))

    # constraints for a completion at px for U
    wl_cap = _d(getattr(params, "straddle_max_window_loss_usd", None)) or ZERO
    room = _d(loss_room_usd)
    cap = _d(getattr(params, "max_exposure_usd", None))
    keep_rest = [r for r in live if not (r["side"] == lt)]
    keep_places = [o for o in orders if o.get("op") == "PLACE"
                   and o.get("side") != lt]
    could = [(r["side"], r["price"], r["qty"]) for r in keep_rest] + \
        [(o["side"], _d(o["price"]), _d(o["qty"])) for o in keep_places]

    wpr = whole_position_rebalance_on()
    tr["whole_position_rebalance"] = wpr
    could_wc = could
    if wpr:
        #: light-side orders asked to cancel (earlier or in this step) can
        #: still fill: they count in every worst-case test of the rebalance
        could_wc = could + [(r["side"], r["price"], r["qty"]) for r in rest
                            if r["side"] == lt and (r.get("cancel_pending")
                                                    or r["id"] in cancelled)]
    _qcache: Dict[Any, Any] = {}

    def qty_at(px):
        """U, or (rebalance on) the worst-case-maximising quantity at px."""
        if not wpr:
            return U
        if px not in _qcache:
            _qcache[px] = rebalance_qty(inv, could_wc, lt, px, U)
        return _qcache[px] if _qcache[px] is not None else U

    def improving(px):
        return wpr and len(could_wc) <= 11 and \
            rebalance_qty(inv, could_wc, lt, px, U) is not None

    def admissible(px):
        Q = qty_at(px)
        inv2 = dict(inv)
        inv2[lt] = (inv[lt][0] + Q, inv[lt][1] + px * Q)
        pay = payoffs(inv2)
        why = None
        if min(pay.values()) < -budget and not improving(px):
            why = "COMPLETION_LOSS_BUDGET"
        elif len(could_wc) > 11:
            why = "TOO_MANY_ORDERS"
        else:
            wc = C.worst_case_loss_usd(inv, could_wc + [(lt, px, Q)])
            if wl_cap > ZERO and wc > wl_cap:
                why = "WINDOW_LOSS_CEILING"
            elif room is not None and wc > room:
                why = "CAMPAIGN_LOSS_ROOM"
            elif cap is not None:
                exp = inv["UP"][1] + inv["DOWN"][1] + px * Q + sum(
                    (c[1] * c[2] for c in could_wc), ZERO)
                if exp > cap:
                    why = "EXPOSURE_CAP"
        return why, pay

    best = None
    cand_tr = []
    for px in (sbid, sbid - TICK):
        if not (TICK <= px < sask) or px > sbid or U <= 0:
            continue
        why, pay = admissible(px)
        val, fp = scored(px, qty_at(px))
        cand_tr.append({"price": str(px), "rung": fp["rung"],
                        "p_fill": str(_q2(fp["p"])), "ev": str(_q2(val)),
                        "payoff_if_filled": {k: str(_q2(v))
                                             for k, v in pay.items()},
                        "refused": why})
        if wpr:
            cand_tr[-1]["qty"] = str(qty_at(px))
        if why is None and (best is None or val > best[0]):
            best = (val, px)
    tr["candidates"] = cand_tr
    want = best is not None and best[0] > ev_hold + margin
    #: BREAK-EVEN COMPLETION (default OFF): a maker completion at
    #: min(BE_cap, ask - 1 tick) overrides HOLD_BETTER / DWELL / the 2-tick
    #: move rule for this completion only -- the price is <= BE_cap by
    #: construction and must pass the same admissibility checks.
    be_px = None
    from src import l5_btc5m_be_completion as BE
    if BE.on() and U > 0 and inv[hv][0] > 0:
        _bp, btr = BE.price(side=lt, book=bk, heavy_avg=inv[hv][1] / inv[hv][0],
                            fee=ZERO, m=BE.margin())
        tr["be_completion"] = btr
        if _bp is not None:
            why_be, _ = admissible(_bp)
            btr["refused"] = why_be
            if why_be is None:
                be_px = _bp
                best = (scored(_bp, U)[0], _bp)
                want = True
    if wpr and be_px is None:
        #: worst-case-improving complement: work it at the touch (the
        #: first admissible improving rung, touch first) regardless of the
        #: EV/dwell preference for holding, sized to maximise the worst case
        for c in cand_tr:
            _px = D(c["price"])
            if c["refused"] is None and improving(_px):
                be_px = _px
                best = (scored(_px, qty_at(_px))[0], _px)
                want = True
                tr["rebalance"] = {"price": str(be_px),
                                   "qty": str(qty_at(_px))}
                break
    tr["ev_reprice"] = None if best is None else str(_q2(best[0]))

    if ours:
        o = ours[0]
        bad, _ = admissible(o["price"])
        ev_o, _ = scored(o["price"], o["qty"])
        if o["qty"] > U or len(ours) > 1:
            for r in ours:
                cancel(r, "AC_QTY_EXCEEDS_UNMATCHED")
            tr.update(action="CANCEL", why="QTY_EXCEEDS_UNMATCHED")
        elif bad is not None or (ev_o <= ev0 and be_px is None):
            #: no longer worth more than holding the position bare
            cancel(o, "AC_NOT_WORTH_HOLD")
            tr.update(action="CANCEL", why="NOT_WORTH:%s" % (bad or "EV"))
        elif be_px is not None and o["price"] != be_px:
            cancel(o, "AC_BE_REPRICE")
            tr.update(action="CANCEL_TO_REPRICE", why="BE_TRACK",
                      target=str(be_px))
        elif be_px is not None:
            tr.update(action="KEEP", why="BE_AT_TARGET")
        elif want and abs(best[1] - o["price"]) >= MOVE_TICKS * TICK \
                and o["age_s"] >= dwell:
            cancel(o, "AC_REPRICE")
            tr.update(action="CANCEL_TO_REPRICE", why="TARGET_MOVED",
                      target=str(best[1]))
        else:
            tr.update(action="KEEP", why="QUEUE_KEPT")
        if tr["action"] == "KEEP" or tr["action"] == "CANCEL_TO_REPRICE":
            #: while ours works (or is being replaced) the core does not
            #: add a second completion on the same side
            orders = [x for x in orders if not any(x is c for c in core_places)]
        out["orders"] = orders
        return out
    if not want:
        tr.update(action="HOLD", why="HOLD_BETTER" if best else "NO_ADMISSIBLE")
        out["orders"] = orders
        return out
    young = [r for r in core_rest if r["age_s"] < dwell
             and not r.get("cancel_pending")]
    if young and be_px is None:
        tr.update(action="HOLD", why="DWELL")
        out["orders"] = orders
        return out
    orders = [x for x in orders if not any(x is c for c in core_places)]
    pend = [r for r in core_rest if r.get("cancel_pending")]
    to_cancel = [r for r in core_rest if not r.get("cancel_pending")
                 and r["id"] not in cancelled]
    for r in to_cancel:
        cancel(r, "AC_REPLACE_CORE")
    if to_cancel or pend or [r for r in rest if r["side"] == lt
                             and r["id"] in cancelled
                             and r.get("reason") != AC_REASON]:
        tr.update(action="CANCEL_TO_REPRICE", why="CANCEL_FIRST",
                  target=str(best[1]))
    else:
        _Q = qty_at(best[1])
        o = C._place(lt, best[1], _Q, AC_REASON)                # noqa: SLF001
        o["strategy"] = AC_STRATEGY
        orders.append(o)
        tr.update(action="REPRICE", why="EV_BETTER", price=str(best[1]),
                  qty=str(_Q))
        if out.get("action") == C.HOLD_OR_SKIP:
            out["action"] = C.OPEN_FAVORITE
    out["orders"] = orders
    return out
