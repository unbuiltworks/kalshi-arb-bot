"""PROFIT KEEP (L5_BTC5M_WW_PROFIT_KEEP, default OFF).

WHAT WAS MEASURED (11 traded windows, 2026-12-22, actual fills). Every
accumulation purchase first spends the locked profit (qty x price) and gets it
back only if the other side then fills. The controller caps that completion at
the price which restores the locked profit, i.e. about a $1.00 pair: when it
filled, the round trip earned +$0.0308 in total; when the market ran past the
cap it never filled and the whole purchase was lost, -$0.0867 in total.

TWO RULES, once the opening pair is established with a positive floor. HW is
the highest worst-case payoff the filled inventory has reached (fees included).
  1. KEEP: no new exposure may take the worst case (every outstanding order
     filled where that hurts) below `retain` x HW. A purchase too large for the
     remaining budget is cut to fit, or dropped below the minimum size. The
     budget grows as completed round trips raise HW. Completions are exempt.
  2. RECOVER: once the same filled, uneven position has stood `wait_s` and the
     light side's bid is above the strict cap, the completion may be priced at
     the bid, as long as the filled floor still ends at or above `retain` x HW
     and above what it is now. It
     stays post-only. The extra pair may then cost more than $1; the market's
     whole position still settles at a profit on either outcome.

"ON" = the defaults; else JSON with any of the same keys. Set but unreadable:
no new exposure at all, and no recovery.

It creates no order, raises no size or limit, and does not show that
accumulation is profitable: it bounds what accumulation can give back.
"""
from __future__ import annotations

import json
import os
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from src import l5_btc5m_completion_priority as CP

ENV = "L5_BTC5M_WW_PROFIT_KEEP"
D = Decimal
ZERO = D(0)
INVALID = "INVALID"
DEFAULT = {"retain": D("0.75"), "wait_s": D("20"), "recover": True}
BOUNDS = {"retain": (D("0.50"), D("1")), "wait_s": (D("5"), D("120"))}
REFUSAL = "PROFIT_KEEP:BELOW_RETAINED_PROFIT"
UNREADABLE = "PROFIT_KEEP:UNREADABLE"
#: a purchase cut below this is dropped: the ladder's own configured minimum
MIN_QTY = D("0.05")
#: the filled position last seen and the window time it was first seen at.
#: In memory only: a restart, a fill or a new window starts the wait again.
_SEEN: Dict[str, Any] = {"key": None, "t": None}


def waited(key: Any, t: Any) -> Decimal:
    """Seconds this exact filled position has stood unchanged."""
    try:
        t = D(str(t))
    except (InvalidOperation, TypeError, ValueError):
        return ZERO
    if not t.is_finite():
        return ZERO
    if _SEEN["key"] != key or t < _SEEN["t"]:
        _SEEN.update(key=key, t=t)
    return t - _SEEN["t"]


def config(env: Optional[Mapping[str, str]] = None) -> Any:
    """None (off), INVALID, or the parameters."""
    raw = ((os.environ if env is None else env).get(ENV) or "").strip()
    if not raw:
        return None
    if raw == "ON":
        return dict(DEFAULT)
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict) or set(doc) - set(DEFAULT):
            return INVALID
        out = dict(DEFAULT)
        for k, v in doc.items():
            if k == "recover":
                if not isinstance(v, bool):
                    return INVALID
                out[k] = v
                continue
            if isinstance(v, bool):
                return INVALID
            v = D(str(v))
            if not v.is_finite() or not BOUNDS[k][0] <= v <= BOUNDS[k][1]:
                return INVALID
            out[k] = v
        return out
    except (ValueError, TypeError, InvalidOperation):
        return INVALID


def verdict(cfg: Any, *, established: bool, hw: Optional[Decimal],
            qty: Mapping[str, Any], cost: Mapping[str, Any],
            pending: Sequence[Any], cand: Sequence[Any]) -> Dict[str, Any]:
    """May `cand` [(side, qty, price, fee)] be placed beside `pending`?"""
    det: Dict[str, Any] = {"high_water": None if hw is None else str(hw)}
    if cfg is None or not established or hw is None or hw <= ZERO:
        return {"ok": True, "reason": None, "detail": dict(det, applies=False)}
    c = CP.classify(qty, cost, pending, cand)
    det.update(applies=True, kind=c["kind"], worst_before=str(c["worst_before"]),
               worst_after=str(c["worst_after"]))
    if c["kind"] == CP.COMPLETION or c["worst_after"] >= c["worst_before"]:
        return {"ok": True, "reason": None, "detail": det}
    if cfg == INVALID:
        return {"ok": False, "reason": UNREADABLE, "detail": det}
    need = cfg["retain"] * hw
    det["required"] = str(need)
    ok = c["worst_after"] >= need
    return {"ok": ok, "reason": None if ok else REFUSAL, "detail": det}


def shape(cfg: Any, orders: Sequence[Mapping[str, Any]], *, established: bool,
          hw: Optional[Decimal], qty: Mapping[str, Any],
          cost: Mapping[str, Any], pending: Sequence[Any], fee: Decimal,
          min_qty: Decimal) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """The proposed set with every order that breaks rule 1 cut to the
    remaining budget, or dropped. Orders are taken in the order proposed."""
    out: List[Dict[str, Any]] = []
    rest = list(pending)
    changed = []
    for w in orders:
        side, q, px = w["side"], w["qty"], w["price"]

        def ok(n: Decimal) -> Dict[str, Any]:
            return verdict(cfg, established=established, hw=hw, qty=qty,
                           cost=cost, pending=rest,
                           cand=[(side, n, px, n * fee)])
        v = ok(q)
        if not v["ok"]:
            n = ZERO
            if cfg != INVALID:
                other = "DOWN" if side == "UP" else "UP"
                room = CP.worst_vector(qty, cost, rest)[other] \
                    - cfg["retain"] * hw
                if room > ZERO:
                    n = min(q, (room / (px + fee)).quantize(
                        D("0.01"), rounding=ROUND_DOWN))
            keep = n >= min_qty and ok(n)["ok"]
            changed.append({"side": side, "price": str(px), "qty": str(q),
                            "to": str(n) if keep else "0",
                            "why": v["reason"]})
            if not keep:
                continue
            w, q = dict(w, qty=n, profit_keep_cut=True), n
        out.append(dict(w))
        rest.append((side, q, px, q * fee))
    return out, {"why": "CHANGED" if changed else "UNCHANGED",
                 "high_water": None if hw is None else str(hw),
                 "changed": changed}


def completion_lock(cfg: Any, *, established: bool, hw: Optional[Decimal],
                    strict_cap: Optional[Decimal], bid: Optional[Decimal],
                    rest_px: Optional[Decimal], waited_s: Decimal
                    ) -> Optional[Decimal]:
    """The floor a completion must restore: HW (the existing rule), or
    `retain` x HW once rule 2 applies."""
    if not isinstance(cfg, dict) or not cfg["recover"] or not established \
            or hw is None or hw <= ZERO or bid is None or strict_cap is None:
        return hw
    if rest_px is not None and rest_px > strict_cap:
        return cfg["retain"] * hw       # already recovering: do not withdraw
    if waited_s >= cfg["wait_s"] and bid > strict_cap:
        return cfg["retain"] * hw
    return hw
