"""Opportunity-based sizing for pair-COMPLETING maker orders (BTC5m).

DEFAULT OFF. `L5_BTC5M_OPP_SIZING=ON` (every window) or `=ALTERNATE`
(odd 5-minute slot since 00:00Z = arm B, as L5_BTC5M_WINWIN_FCV). Unset,
OFF or anything else: `apply` is never called and every decision is
byte-identical. Nothing here is deployed, armed or approved.

Applied once per decision, last, to the PLACE orders the controller
already built (straddle, completion, accumulation, adaptive completion).
It only ever ENLARGES an order, and only an order that COMPLETES a pair:

  * the order's side is the LIGHT side: unmatched = other_held -
    (own_held + own resting + own PLACEs queued earlier this step) > 0;
  * the enlarged qty never exceeds that unmatched quantity, so the order
    can never grow the imbalance (an imbalance-growing OPEN/EXTEND is
    never touched -- see the rejected dev/l5-btc5m-opportunity-sizing);
  * locked margin 1 - basis_other - px - fee >= min_lock (pair cost
    <= 0.96 by default) and fill-conditioned EV/ct
    p_fill * (lock - adverse) > 0 (the haircut is charged once);
  * multiplier = clamp(EV/ref_edge, 1, max_mult) of the controller's qty,
    capped by depth_frac * visible touch depth on our side;
  * then reduced until every existing bound still holds with the enlarged
    order and everything already resting/queued: max_exposure_usd,
    loss_room_usd, the straddle side cap, the window worst-case loss cap,
    and the worst-case settlement loss must not rise (it falls for a
    real completion);
  * never changes a price, post_only, intent or reason; never adds or
    drops an order; never touches CANCELs. Any doubt -> qty unchanged.

Every evaluated order gets a trace row in res["opp_sizing"].
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Dict, List, Optional

ENV = "L5_BTC5M_OPP_SIZING"
D = Decimal
ZERO, ONE = D("0"), D("1")


def mode(env: Optional[Dict[str, str]] = None) -> str:
    e = os.environ if env is None else env
    raw = (e.get(ENV) or "").strip().upper()
    return raw if raw in ("ON", "ALTERNATE") else "OFF"


def arm(market_index: Optional[int], env=None) -> Dict[str, Any]:
    """Per-window arm. ON -> B always; ALTERNATE -> B on odd slot index,
    A on even/unparseable; else OFF (no report)."""
    m = mode(env)
    if m == "ON":
        return {"mode": "ON", "arm": "B", "on": True}
    if m != "ALTERNATE":
        return {"mode": "OFF", "arm": None, "on": False}
    if market_index is None:
        return {"mode": "ALTERNATE", "arm": "A", "on": False,
                "why": "SLUG_UNPARSEABLE"}
    on = market_index % 2 == 1
    return {"mode": "ALTERNATE", "arm": "B" if on else "A", "on": on,
            "window_index": market_index}


@dataclass(frozen=True)
class OppParams:
    max_mult: Decimal = D("4")
    min_lock: Decimal = D("0.04")       # pair cost <= 0.96
    adverse: Decimal = D("0.01")        # per-ct fill-conditioned haircut
    #: P(fill) of a maker completion: 73/124 completion orders filled in
    #: the 38 settled windows (2026-12-10/11). Measured, not a model.
    p_fill: Decimal = D("0.59")
    ref_edge: Decimal = D("0.01")       # EV/ct at which the multiplier is 1
    depth_frac: Decimal = D("0.10")
    max_orders_for_worst: int = 12


def _d(x: Any) -> Optional[Decimal]:
    try:
        v = D(str(x))
    except Exception:                                          # noqa: BLE001
        return None
    return v if v.is_finite() else None


def _q(x: Optional[Decimal]) -> Optional[str]:
    return None if x is None else str(x.quantize(D("0.0001")))


def apply(res: Dict[str, Any], *, book: Any, inventory: Any, resting: Any,
          loss_room_usd: Any, params: Any,
          op: OppParams = OppParams()) -> Dict[str, Any]:
    from src import l5_btc5m_controller as C
    orders = res.get("orders") or []
    places = [o for o in orders if o.get("op") == "PLACE"]
    pids = {id(o) for o in places}
    trace: Dict[str, Any] = {"on": True, "orders": [], "why": None,
                             "label": "MODELLED fill-conditioned EV; not a fill"}
    out = dict(res)
    out["opp_sizing"] = trace
    if not places:
        trace["why"] = "NO_PLACE"
        return out
    inv = C._read_inventory(inventory)                         # noqa: SLF001
    rest = C._read_resting(resting)                            # noqa: SLF001
    bk = book if isinstance(book, dict) else {}
    bid, ask = _d(bk.get("bid")), _d(bk.get("ask"))
    if inv is None or rest is None or bid is None or ask is None:
        trace["why"] = "STATE_UNREADABLE"
        return out
    room = _d(loss_room_usd)
    step = _d(getattr(params, "qty_step", None)) or D("0.01")
    fee = _d(getattr(params, "completion_fee_per_share", ZERO)) or ZERO
    cap = _d(getattr(params, "max_exposure_usd", None))
    side_cap = _d(getattr(params, "straddle_max_side_usd", ZERO)) or ZERO
    wl_cap = _d(getattr(params, "straddle_max_window_loss_usd", ZERO)) or ZERO
    cancelled = {o.get("id") for o in orders if o.get("op") == "CANCEL"}
    #: a cancel can still fill before it lands: keep it in the worst case,
    #: but not in the "already completing" quantity
    live = [(r["side"], r["price"], r["qty"]) for r in rest]
    live_keep = [(r["side"], r["price"], r["qty"]) for r in rest
                 if r["id"] not in cancelled]
    queued: List[tuple] = []           # PLACEs earlier in this step (final qty)
    new_orders = []
    for o in orders:
        if id(o) not in pids:
            new_orders.append(o)
            continue
        side, px, q0 = o.get("side"), _d(o.get("price")), _d(o.get("qty"))
        tr = {"side": side, "price": None if px is None else str(px),
              "fixed_qty": None if q0 is None else str(q0), "qty": None,
              "reason": o.get("reason"), "kind": None, "binding": None}
        trace["orders"].append(tr)
        qty = q0
        try:
            if side not in C.SIDES or px is None or q0 is None or q0 <= 0:
                tr["why"] = "UNREADABLE"
                continue
            if o.get("post_only") is False:
                tr["why"] = "NOT_MAKER"
                continue
            other = C.DOWN if side == C.UP else C.UP
            mine = inv[side][0] + sum((x[2] for x in live_keep + queued
                                       if x[0] == side), ZERO)
            unm = inv[other][0] - mine
            if unm <= 0:
                tr.update(kind="OPEN" if inv[side][0] == inv[other][0] == 0
                          else "EXTEND", why="NOT_A_COMPLETION")
                continue
            tr["kind"] = "COMPLETE"
            basis = inv[other][1] / inv[other][0]
            lock = ONE - basis - px - fee
            ev = op.p_fill * (lock - op.adverse)
            dep = _d(bk.get("bid_shares") if side == C.UP else bk.get("ask_shares"))
            tr.update(unmatched_other=str(unm), basis_other=_q(basis),
                      lock_margin=_q(lock), pair_cost=_q(basis + px),
                      p_fill=str(op.p_fill), ev_per_ct=_q(ev),
                      depth_visible=None if dep is None else str(dep))
            if q0 >= unm:
                tr.update(why="ALREADY_COMPLETES", binding="unmatched")
                continue
            if lock < op.min_lock or ev <= 0:
                tr.update(why="LOCK_BELOW_MIN", binding="lock")
                continue
            mult = max(ONE, min(op.max_mult, ev / op.ref_edge))
            stages = [("multiplier", q0 * mult), ("unmatched", unm)]
            if dep is not None and dep > 0:
                stages.append(("depth", op.depth_frac * dep))
            tgt = min(v for _, v in stages)
            binding = min(stages, key=lambda s: s[1])[0]
            tgt = (tgt / step).to_integral_value(rounding=ROUND_FLOOR) * step

            def ok(x: Decimal) -> Optional[str]:
                extra = (x - q0) * px
                tot = (inv[C.UP][1] + inv[C.DOWN][1]
                       + sum((p * qq for _, p, qq in live + queued), ZERO)
                       + px * x)
                if cap is not None and tot > cap:
                    return "max_exposure"
                if room is None or extra > room:
                    return "loss_room"
                if side_cap > 0:
                    sc = inv[side][1] + sum((p * qq for s, p, qq in live + queued
                                             if s == side), ZERO) + px * x
                    if sc > side_cap:
                        return "side_cap"
                base = live + queued
                if len(base) + 1 > op.max_orders_for_worst:
                    return "too_many_orders"
                w0 = C.worst_case_loss_usd(inv, base + [(side, px, q0)])
                w1 = C.worst_case_loss_usd(inv, base + [(side, px, x)])
                if w1 > w0:
                    return "worst_case_floor"
                if wl_cap > 0 and w1 > wl_cap:
                    return "window_loss_cap"
                return None
            why = None
            while tgt > q0:
                why = ok(tgt)
                if why is None:
                    break
                binding = why
                tgt -= step
            if tgt <= q0:
                tr.update(why="NO_ROOM:%s" % why, binding=binding)
                continue
            qty = tgt
            tr.update(qty=str(qty), mult=_q(mult), binding=binding,
                      why="ENLARGED_COMPLETION",
                      worst_before=_q(C.worst_case_loss_usd(
                          inv, live + queued + [(side, px, q0)])),
                      worst_after=_q(C.worst_case_loss_usd(
                          inv, live + queued + [(side, px, qty)])))
        except Exception as exc:                               # noqa: BLE001
            qty = q0
            tr["why"] = "ERROR:%s" % type(exc).__name__
        finally:
            if tr.get("qty") is None:
                tr["qty"] = tr["fixed_qty"]
            if side in C.SIDES and px is not None and qty is not None:
                queued.append((side, px, qty))
            new_orders.append(o if qty == q0 else dict(o, qty=qty))
    out["orders"] = new_orders
    return out
