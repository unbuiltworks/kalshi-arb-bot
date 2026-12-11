"""BTC5m acquisition-quality review of an OPEN/EXTEND add (default OFF).

NO ORDERS, NO NETWORK: a pure function applied inside the existing
opportunity sizer (src/l5_btc5m_opp_sizing.py) to an add that has already
passed every existing cap.  It can only make an add SMALLER (back to its
fixed quantity) or drop it; it never enlarges, never places, never touches
COMPLETE orders, OPEN orders, caps or the pair-cost target.

Mechanism it addresses (analysis/l5/btc5m/acquisition_quality/DIAGNOSIS.md):
the controller prices the completion of unmatched inventory off the
WHOLE-SIDE average cost (sizing.completion.maker.held_avg ->
cap_price = 1 - min_lock - fee - held_avg).  A directional EXTEND that
grows the unmatched side therefore only gets completed if the other side's
price comes back to that blended cap.  When the blended cap is already
below the other side's bid at placement, the add is a pure directional
bet whose maker fill is itself adverse-selected (lone maker bids marked
-0.037/share at fill, ONE_SIDED_VALUE_RESULT.txt).  The review:

  1. RESERVATION: an EXTEND enlarged above its fixed qty (e.g. the
     segmented-sizing ext_hedge 5x class) keeps the enlargement only if the
     blended completion cap after the enlarged fill is still within `tol`
     of the other side's current bid; else it is cut back to the fixed qty.
  2. ADMISSION: an EXTEND that grows unmatched inventory is dropped when
     its blended completion cap is unreachable now (cap < other bid - tol)
     AND its fill-adjusted marginal value is not positive:
        ev_fill = side_mid - px - adverse   (MODELLED, per contract)
     Asymmetric inventory is allowed: adds whose completion stays
     reachable, or whose fill-adjusted EV is positive, are untouched, and
     nothing forces pairing.

Env: L5_BTC5M_ACQ_QUALITY=ON enables it; L5_BTC5M_ACQ_QUALITY_PARAMS =
"adverse=0.037,tol=0.01,admission=1" (any subset; admission=0 keeps only
the reservation cut of enlargements, part 1).  Unset / not ON / unparsable /
out of bounds -> OFF (the sizer is byte-identical).
"""
from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Dict, Optional, Tuple

D = Decimal
ZERO, ONE = D("0"), D("1")
ENV = "L5_BTC5M_ACQ_QUALITY"
PARAMS_ENV = "L5_BTC5M_ACQ_QUALITY_PARAMS"
DEFAULTS = {"adverse": D("0.037"), "tol": D("0.01"), "admission": ONE}
BOUNDS = {"adverse": (ZERO, D("0.20")), "tol": (ZERO, D("0.10")),
          "admission": (ZERO, ONE)}


def _d(x: Any) -> Optional[Decimal]:
    try:
        v = D(str(x))
    except Exception:                                          # noqa: BLE001
        return None
    return v if v.is_finite() else None


def config(env: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Decimal]]:
    e = os.environ if env is None else env
    if (e.get(ENV) or "").strip().upper() != "ON":
        return None
    cfg = dict(DEFAULTS)
    for part in [x for x in (e.get(PARAMS_ENV) or "").split(",") if x.strip()]:
        if "=" not in part:
            return None
        k, v = (y.strip() for y in part.split("=", 1))
        val = _d(v)
        if k not in cfg or val is None:
            return None
        lo, hi = BOUNDS[k]
        if not lo <= val <= hi:
            return None
        cfg[k] = val
    return cfg


def side_quotes(side: str, bid: Decimal, ask: Decimal) -> Tuple[Decimal, Decimal]:
    """(own-side mid, other-side bid) from the UP-leg book."""
    mid_up = (bid + ask) / 2
    if side == "UP":
        return mid_up, ONE - ask          # DOWN bid = 1 - UP ask
    return ONE - mid_up, bid              # UP bid


def blended_cap(*, held_q: Decimal, held_cost: Decimal, rest_q: Decimal,
                rest_cost: Decimal, px: Decimal, qty: Decimal,
                min_lock: Decimal, fee: Decimal) -> Optional[Decimal]:
    """Completion cap price the controller would quote for this side's
    unmatched inventory after `qty` more fills at `px` (resting same-side
    orders counted as filled: worst case for the cap)."""
    q = held_q + rest_q + qty
    if q <= 0:
        return None
    avg = (held_cost + rest_cost + px * qty) / q
    return ONE - min_lock - fee - avg


def review(*, kind: str, side: str, px: Decimal, q0: Decimal, qty: Decimal,
           held: Dict[str, Tuple[Decimal, Decimal]], same_side_resting:
           Tuple[Decimal, Decimal], bid: Decimal, ask: Decimal,
           min_lock: Decimal, fee: Decimal, cfg: Dict[str, Decimal]
           ) -> Tuple[Optional[Decimal], Dict[str, Any]]:
    """Return (qty to place or None to drop, trace).  `held` maps side ->
    (qty, cost) of FILLED inventory; `same_side_resting` = (qty, cost) of
    this side's live + queued orders.  Never returns more than `qty`."""
    tr: Dict[str, Any] = {"label": "MODELLED acquisition review; not a fill"}
    if kind != "EXTEND":
        tr["why"] = "NOT_EXTEND"
        return qty, tr
    other = "DOWN" if side == "UP" else "UP"
    hq, hc = held[side]
    rq, rc = same_side_resting
    oq = held[other][0]
    if hq + rq + qty - oq <= 0:
        tr["why"] = "DOES_NOT_GROW_UNMATCHED"
        return qty, tr
    mid, other_bid = side_quotes(side, bid, ask)
    ev = mid - px - cfg["adverse"]

    def reach(x: Decimal) -> Tuple[bool, Optional[Decimal]]:
        cap = blended_cap(held_q=hq, held_cost=hc, rest_q=rq, rest_cost=rc,
                          px=px, qty=x, min_lock=min_lock, fee=fee)
        return (cap is not None and cap >= other_bid - cfg["tol"]), cap

    ok_q, cap_q = reach(qty)
    tr.update(ev_fill=str(ev.quantize(D("0.0001"))), other_bid=str(other_bid),
              cap_after=None if cap_q is None else str(cap_q.quantize(D("0.0001"))))
    if ok_q:
        tr["why"] = "COMPLETION_REACHABLE"
        return qty, tr
    new = qty
    if qty > q0:
        ok0, cap0 = reach(q0)
        new = q0
        tr["why"] = "ACQ_RESERVATION_CUT"
        tr["cap_after_fixed"] = None if cap0 is None else str(cap0.quantize(D("0.0001")))
        if ok0:
            return q0, tr
    if cfg.get("admission", ONE) >= ONE and ev <= 0:
        tr["why"] = "ACQ_REFUSE_UNREACHABLE_NEG_EV"
        return None, tr
    tr.setdefault("why", "UNREACHABLE_POSITIVE_EV_KEPT")
    return new, tr
