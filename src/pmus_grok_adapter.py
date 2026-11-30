"""Engine adapter for the Grok decision step (PMUS_GROK_ENGINE=1).

Builds the controller's decision context from the ENGINE's own state: the
durable book (position, cost, resting orders), the reservation ledger
(in-flight and uncertain submissions), the independent fair band
(rn1_directional_prob: live fair / intl guard / Kalshi pregame) and the
public book. It returns proposals only; the engine's gates decide.

Any state it cannot read makes the context unreadable, and the controller
then refuses new exposure (never "flat by default").
"""
from __future__ import annotations

import os
from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional

from src import pmus_grok_controller as G


def _env_d(name: str, default: str) -> D:
    try:
        v = D(os.getenv(name, default))
        return v if v.is_finite() and v >= 0 else D(default)
    except Exception:                                    # noqa: BLE001
        return D(default)


#: hurdle rate for capital resting on the venue ($ per $ per hour)
CAPITAL_COST = _env_d("PMUS_GROK_CAPITAL_COST_USD_PER_USD_H", "0.001")
#: quadratic inventory aversion ($ per contract^2)
INV_AVERSION = _env_d("PMUS_GROK_INV_AVERSION", "0.002")
#: decision horizon: how long a proposal is expected to rest (s)
RESTING_S = float(_env_d("PMUS_GROK_RESTING_S", "120"))


def inventory(book: Any, slug: str) -> Optional[Dict[str, Any]]:
    """pos/cost/resting from the durable book, or None when unreadable."""
    try:
        if getattr(book, "load_failed", False):
            return None              # the durable file was unreadable
        d = book.d if hasattr(book, "d") else book
        mk = d["markets"].get(slug)
        if not isinstance(mk, dict):
            return None              # never "flat by default"
        pos = {s: D(str(mk["pos"][s])) for s in ("YES", "NO")}
        cost = {s: D(str(mk["cost"][s])) for s in ("YES", "NO")}
        rest = []
        for o in (mk.get("orders") or {}).values():
            if not o.get("open"):
                continue
            left = D(str(o["qty"])) - D(str(o.get("filled") or "0"))
            if left > 0:
                rest.append({"side": o["side"], "px": o["px"], "qty": left})
        if not all(v.is_finite() for v in list(pos.values()) +
                   list(cost.values())):
            return None
        return {"pos": pos, "cost": cost, "resting": rest}
    except Exception:                                    # noqa: BLE001
        return None


def context(*, inv: Optional[Mapping[str, Any]],
            reserved: Optional[List[Mapping[str, Any]]],
            bbo: Mapping[str, Any], tick: Any, prob: Optional[Mapping],
            phase: str, max_new_usd: Any, max_unpaired_usd: Any,
            min_qty: Any, max_qty: Any, fixed: Any = (),
            depth: Optional[Mapping[str, Any]] = None,
            flow_300s: Any = None, reward: Optional[Mapping] = None,
            sides: Any = ("YES", "NO"),
            min_ticks: Optional[Mapping[str, int]] = None) -> Dict[str, Any]:
    ctx: Dict[str, Any] = {
        "yes_bid": bbo.get("bid") if bbo else None,
        "yes_ask": bbo.get("ask") if bbo else None,
        "tick": tick, "phase": phase,
        "fair": None if prob is None else {"lo": prob.get("lo"),
                                           "p": prob.get("p"),
                                           "hi": prob.get("hi")},
        "resting_s": RESTING_S, "max_new_usd": max_new_usd,
        "max_unpaired_usd": max_unpaired_usd, "min_qty": min_qty,
        "max_qty": max_qty, "inventory_aversion": INV_AVERSION,
        "capital_cost_usd_per_usd_h": CAPITAL_COST,
        "fixed": list(fixed or ()), "sides": tuple(sides),
        "reserved": reserved, "rebate_verified": False,
        "flow_300s": flow_300s, "reward": reward,
        "min_ticks": dict(min_ticks or {})}
    if inv is not None:
        ctx.update(pos=inv["pos"], cost=inv["cost"], resting=inv["resting"])
    else:
        ctx.update(pos=None, cost=None, resting=None)
    if depth:
        # top-of-book queue: the displayed size at each side's touch
        q = {}
        if depth.get("bid") is not None and depth.get("bid_qty") is not None:
            q["YES"] = {D(str(depth["bid"])): D(str(depth["bid_qty"]))}
        if depth.get("ask") is not None and depth.get("ask_qty") is not None:
            q["NO"] = {D(1) - D(str(depth["ask"])): D(str(depth["ask_qty"]))}
        ctx["queue_ahead"] = q
    return ctx


class GrokAdapter:
    def __init__(self, model: Optional[G.FillModel] = None):
        self.ctrl = G.GrokController(model)

    def propose(self, ctx: Mapping[str, Any]) -> Dict[str, Any]:
        return self.ctrl.propose(ctx)
