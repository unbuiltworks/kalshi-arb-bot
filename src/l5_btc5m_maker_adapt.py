"""Adaptive maker price placement for BTC5m (owner #251 19:22Z). DEFAULT OFF.

`L5_BTC5M_MAKER_ADAPT=ON` enables it; anything else (unset included) is OFF
and `apply` returns its input unchanged (flag-off parity).

Aimed at the dominant adverse-fill class in the live fill lifecycle
(analysis/l5/btc5m/fill_lifecycle/): QUEUE_SELECT (filled at the touch,
mid then moved against us) and PRICE_MOVE (model/index fell between quote
and fill). The rule, pre-registered, one parameter-free variant:

  For a post-only maker BUY on side S, quote ONE TICK BEHIND the price the
  controller chose when, since the previous decision, S's book mid fell
  (book momentum against S) OR S's model probability fell by >= 2c.
  Otherwise the price is unchanged.

It only ever LOWERS a price (never crosses, never raises), never changes
quantity, never adds or drops an order, never touches CANCELs or crossing
orders. Every downstream cap is unchanged. Missing previous state -> no
change (the first decision of a window quotes as before).
"""
from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Dict, Optional

FLAG_ENV = "L5_BTC5M_MAKER_ADAPT"
D = Decimal
TICK = D("0.01")
P_DROP = D("0.02")


def enabled(env: Optional[Dict[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get(FLAG_ENV) or "").strip().upper() == "ON"


def _d(x: Any) -> Optional[Decimal]:
    try:
        return None if x is None or isinstance(x, bool) else D(str(x))
    except Exception:                                          # noqa: BLE001
        return None


def _side_mid(side: str, bid: Decimal, ask: Decimal) -> Decimal:
    m = (bid + ask) / 2
    return m if side == "UP" else 1 - m


def back_off(side: str, *, book: Any, prev_book: Any, p_up: Any,
             prev_p_up: Any) -> Optional[str]:
    """The reason to back off one tick on `side`, or None."""
    b, pb = book or {}, prev_book or {}
    bid, ask = _d(b.get("bid")), _d(b.get("ask"))
    pbid, pask = _d(pb.get("bid")), _d(pb.get("ask"))
    if None not in (bid, ask, pbid, pask):
        if _side_mid(side, bid, ask) < _side_mid(side, pbid, pask):
            return "MID_FELL"
    p, pp = _d(p_up), _d(prev_p_up)
    if p is not None and pp is not None:
        ps, pps = (p, pp) if side == "UP" else (1 - p, 1 - pp)
        if pps - ps >= P_DROP:
            return "MODEL_FELL"
    return None


def apply(res: Dict[str, Any], *, book: Any, prev_book: Any, p_up: Any,
          prev_p_up: Any, env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    if not enabled(env):
        return res
    orders, trace = [], []
    for o in res.get("orders") or []:
        if (o.get("op") != "PLACE" or o.get("post_only") is False
                or o.get("intent", "BUY") != "BUY"):
            orders.append(o)
            continue
        px = _d(o.get("price"))
        why = back_off(o.get("side"), book=book, prev_book=prev_book,
                       p_up=p_up, prev_p_up=prev_p_up)
        if px is None or why is None or px - TICK < TICK:
            orders.append(o)
            trace.append({"side": o.get("side"), "price": str(px), "why": why,
                          "changed": False})
            continue
        new = (px - TICK).quantize(TICK)
        raw = o.get("price")
        orders.append(dict(o, price=str(new) if isinstance(raw, str)
                           else float(new) if isinstance(raw, float) else new))
        trace.append({"side": o.get("side"), "price": str(px), "new": str(new),
                      "why": why, "changed": True})
    out = dict(res)
    out["orders"] = orders
    out["maker_adapt"] = {"on": True, "orders": trace}
    return out
