"""BTC5m pure post-only maker hybrid: a decision function for the EXISTING executor.

DEFAULT OFF. Active only when BOTH the existing controller switch
(`L5_BTC5M_CONTROLLER=ON`) and `L5_BTC5M_MAKER_HYBRID=YES` are set. When it is
active, `Btc5mExecutor.step` calls `decide` here INSTEAD OF the straddle's
`C.decide`. It is either/or in one place, so there are never two controllers.
It adds no service, no thread and no new order path: every order it emits goes
through the executor's existing `_place`, with all of its caps, guards, the
arming chain and the account ceiling unchanged.

Policy: the offline `econ.py` MAKER_HYBRID arm (analysis/l5/btc5m_hybrid_act), unchanged:
  * lag-aware fair: fair_up = mid + beta * (p_up - mid), clamped to [0.01, 0.99];
    mid when p_up is absent;
  * post at the side's best bid only (post-only, joining, never crossing) when
    fair - bid - adverse > 0 (OPEN / same-side EXTEND), or when it completes the
    held opposite leg with bid + avg_cost(opposite) + adverse < 1 (COMPLETE);
  * inventory skew: never extend a side already >= 2 clips heavier;
  * per-side cap: `cap_clips` clips; no new orders after `entry_cutoff_s`.
  * no taker, no sells, no forced rebalance: residual is held to settlement.

Queue: an order already resting on a side at the wanted price is LEFT RESTING
(not cancelled and reposted). Offline, whether this beats per-step churn depends on an
unmeasured queue hazard (analysis/l5/btc5m_hybrid_act/VARIANTS.md).

TAKER IS HARD-OFF. Every order is post_only=True, which `_place` can never send as a
taker. The separate `L5_BTC5M_MAKER_HYBRID_TAKER` flag is NOT implemented in this
release. If it is set to anything, this function HOLDS and cancels all orders (fail
closed) rather than silently ignoring an operator's request for a taker.
"""
from __future__ import annotations

import os
from decimal import ROUND_FLOOR, Decimal as D
from typing import Any, Dict, List, Optional

from src import l5_btc5m_controller as C

ENABLE_ENV = "L5_BTC5M_MAKER_HYBRID"
TAKER_ENV = "L5_BTC5M_MAKER_HYBRID_TAKER"
CLIP_ENV = "L5_BTC5M_MAKER_HYBRID_CLIP_SHARES"
REASON_LEG = "MAKER_HYBRID_LEG"
REASON_COMPLETION = "MAKER_HYBRID_COMPLETION"
STRATEGY = "MAKER_HYBRID"

#: offline-fit constants (analysis/l5/btc5m_hybrid_act/econ_result.json "fit")
BETA = D("0.0426")
ADVERSE = D("0.0233")
CAP_CLIPS = 6
SKEW_CLIPS = 2
ENTRY_CUTOFF_S = 270.0
DEFAULT_CLIP = D("0.05")
MAX_CLIP = D("1.00")
ZERO, ONE = D("0"), D("1")


def enabled() -> bool:
    return os.environ.get(ENABLE_ENV) == "YES"


def taker_requested() -> bool:
    return os.environ.get(TAKER_ENV) not in (None, "")


def clip_shares() -> Optional[D]:
    raw = os.environ.get(CLIP_ENV)
    if raw is None or raw.strip() == "":
        return DEFAULT_CLIP
    v = C._dec(raw)
    if v is None or not (ZERO < v <= MAX_CLIP):
        return None
    return v


def _fair_up(mid: D, p_up: Any) -> D:
    p = C._dec(p_up)
    if p is None or not (ZERO <= p <= ONE):
        return mid
    return min(D("0.99"), max(D("0.01"), mid + BETA * (p - mid)))


def decide(*, book: Any, t_in_window_s: Any, inventory: Any, resting: Any,
           params: Any = C.Params(), p_up: Any = None, **_ignored: Any) -> Dict[str, Any]:
    exp = C.exposure(inventory, resting)
    cancel_all = C._cancel_all(resting)

    def hold(why: str, cancel: bool = True, ev: Optional[dict] = None) -> Dict[str, Any]:
        return C._result(C.HOLD_OR_SKIP, why, list(cancel_all) if cancel else [],
                         dict(ev or {}, strategy=STRATEGY), exp)

    if not C.enabled():
        return C._result(C.DISABLED, "CONTROLLER_OFF", [], {"strategy": STRATEGY}, exp)
    if taker_requested():
        return hold("MAKER_HYBRID_TAKER_NOT_IMPLEMENTED")
    q = clip_shares()
    tick, min_qty = C._dec(params.tick), C._dec(params.min_qty)
    if q is None or tick is None or tick <= 0 or min_qty is None or q < min_qty:
        return hold("PARAMS_UNREADABLE")
    if not isinstance(book, dict):
        return hold("BOOK_UNUSABLE")
    bid, ask, age = C._dec(book.get("bid")), C._dec(book.get("ask")), C._num(book.get("age_s"))
    if bid is None or ask is None or age is None or age < 0:
        return hold("BOOK_UNUSABLE")
    if age > params.stale_book_s:
        return hold("BOOK_STALE")
    if bid <= 0 or ask <= bid or ask >= 1:
        return hold("BOOK_UNUSABLE")
    t = C._num(t_in_window_s)
    if t is None or t < 0:
        return hold("TIME_UNREADABLE")
    inv, rest = C._read_inventory(inventory), C._read_resting(resting)
    if inv is None:
        return hold("INVENTORY_UNREADABLE")
    if rest is None:
        return hold("RESTING_UNREADABLE")
    if t >= ENTRY_CUTOFF_S:
        return hold("ENTRY_WINDOW_CLOSED")
    mid = (bid + ask) / 2
    fu = _fair_up(mid, p_up)
    fair = {C.UP: fu, C.DOWN: ONE - fu}
    side_bid = {C.UP: bid, C.DOWN: ONE - ask}
    n = {s: inv[s][0] for s in C.SIDES}
    avg = {s: (inv[s][1] / n[s]) if n[s] > 0 else None for s in C.SIDES}
    want: Dict[str, str] = {}
    ev: Dict[str, Any] = {"fair_up": str(fu), "clip": str(q), "per_side": {}}
    for x in C.SIDES:
        y = C.DOWN if x == C.UP else C.UP
        b = side_bid[x]
        why = None
        if b <= 0:
            why = "NO_BID"
        elif n[x] >= CAP_CLIPS * q:
            why = "SIDE_CAP"
        elif n[x] - n[y] >= SKEW_CLIPS * q:
            why = "SKEW_HEAVY_SIDE"
        else:
            completes = n[y] > n[x] and avg[y] is not None and b + avg[y] + ADVERSE < ONE
            if completes:
                want[x] = REASON_COMPLETION
            elif fair[x] - b - ADVERSE > 0:
                want[x] = REASON_LEG
            else:
                why = "NO_EDGE"
        ev["per_side"][x] = {"bid": str(b), "fair": str(fair[x]),
                             "want": want.get(x), "why": why}
    orders: List[Dict[str, Any]] = []
    keep = set()
    for o in rest:
        x = o["side"]
        if o.get("cancel_pending"):
            continue
        if x in want and o["price"] == side_bid[x] and x not in keep \
                and str(o.get("reason") or "").startswith("MAKER_HYBRID"):
            keep.add(x)                        # preserve queue position
        else:
            orders.append({"op": "CANCEL", "id": o["id"]})
    if any(o.get("cancel_pending") for o in rest):
        return C._result(C.HOLD_OR_SKIP, "CANCEL_PENDING", orders,
                         dict(ev, strategy=STRATEGY), exp)
    for x in C.SIDES:
        if x in want and x not in keep:
            qty = (q / min_qty).to_integral_value(rounding=ROUND_FLOOR) * min_qty
            orders.append(C._place(x, side_bid[x], qty, want[x], post_only=True))
    ev["kept_resting"] = sorted(keep)
    act = "MAKER_HYBRID" if want else C.HOLD_OR_SKIP
    return C._result(act, "MAKER_HYBRID" if want else "NO_ACTION", orders,
                     dict(ev, strategy=STRATEGY), exp, p_up=p_up)
