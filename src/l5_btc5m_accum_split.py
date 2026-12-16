"""ACCUMULATION SPLIT -- log only (L5_BTC5M_ACCUM_SPLIT_LOG=ON; unset = never called, no key anywhere).

One window's booked fills split into five lines that add up once, with nothing counted twice:

    opening matched       the first `open_qty` contracts of each side (in order of order creation), paired
    opening residual      what is left of those opening contracts when the other side never reached open_qty
    accumulation matched  every later contract that is in a pair (FIFO in the same order)
    accumulation residual every later contract that is in no pair
    fees                  the booked fee of every filled order, once (the four lines above are before fees)

    net = sum of the four lines - fees = redemption - cost - fees

Plus the two questions asked of the accumulation controller: how much matched inventory was added after the
opening relative to the opening (quantity and dollars), and how much of the matched profit (opening +
accumulation) the residual positions gave back at settlement.

Arithmetic from booked fills only. With `up_won` None (not settled) every outcome-dependent figure is None and
the record is PROVISIONAL. It is never a realized result by itself: realized is the venue's own credit.
"""
from __future__ import annotations

from decimal import Decimal as D, InvalidOperation
from typing import Any, Dict, Iterable, Optional

UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
ZERO = D("0")
RULE = "OPENING_FIRST_QTY_THEN_FIFO_BY_ORDER"


def _d(x: Any) -> Optional[D]:
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def _s(x: Any) -> Any:
    return None if x is None else str(x.quantize(D("0.0001")))


def split(lots: Iterable[Dict[str, Any]], up_won: Any, open_qty: Any) -> Dict[str, Any]:
    """`lots`: filled orders [{id, side, qty, cost (fills only, no fee), fee, t}]; `open_qty`: the opening
    quantity per side. Strings out (JSON)."""
    if up_won is not None and not isinstance(up_won, bool):
        return {"ok": False, "reason": "OUTCOME_UNREADABLE"}
    oq = _d(open_qty)
    if oq is None or oq <= 0:
        return {"ok": False, "reason": "OPEN_QTY_UNREADABLE"}
    seg: Dict[str, list] = {UP: [], DOWN: []}
    fees = ZERO
    rows = sorted((dict(l_) for l_ in lots if l_.get("side") in SIDES),
                  key=lambda l_: (str(l_.get("t") or ""), str(l_.get("id") or "")))
    took = {UP: ZERO, DOWN: ZERO}
    for r in rows:
        q, c, fee = _d(r.get("qty")), _d(r.get("cost")), _d(r.get("fee"))
        if q is None or q <= 0:
            continue
        if c is None or c < 0 or fee is None or fee < 0:
            return {"ok": False, "reason": "LOT_UNREADABLE"}
        fees += fee
        unit = c / q
        s = r["side"]
        o_part = min(q, max(ZERO, oq - took[s]))
        took[s] += o_part
        if o_part > 0:
            seg[s].append([o_part, unit, True])
        if q - o_part > 0:
            seg[s].append([q - o_part, unit, False])
    line = {k: {"qty": ZERO, "cost": ZERO} for k in ("opening_matched", "accumulation_matched")}
    i = j = 0
    while i < len(seg[UP]) and j < len(seg[DOWN]):
        u, d = seg[UP][i], seg[DOWN][j]
        m = min(u[0], d[0])
        k = "opening_matched" if (u[2] and d[2]) else "accumulation_matched"
        line[k]["qty"] += m
        line[k]["cost"] += m * (u[1] + d[1])
        u[0] -= m
        d[0] -= m
        i += u[0] <= 0
        j += d[0] <= 0
    res = {k: {s: {"qty": ZERO, "cost": ZERO} for s in SIDES} for k in ("opening_residual", "accumulation_residual")}
    for s in SIDES:
        for left, unit, is_open in seg[s]:
            if left > 0:
                k = "opening_residual" if is_open else "accumulation_residual"
                res[k][s]["qty"] += left
                res[k][s]["cost"] += left * unit
    win = None if up_won is None else (UP if up_won else DOWN)
    out: Dict[str, Any] = {"ok": True, "rule": RULE, "open_qty": str(oq), "provisional": up_won is None,
                           "fees_scope": "BOOKED_FEES_OF_FILLED_ORDERS_COUNTED_ONCE",
                           "label": "settlement arithmetic from booked fills; not a realized result"}
    pnl = {}
    for k, v in line.items():
        pnl[k] = v["qty"] - v["cost"]                    # a pair pays 1 whatever the outcome
        out[k] = {"qty": str(v["qty"]), "cost_usd": _s(v["cost"]), "pnl_usd": _s(pnl[k])}
    for k, v in res.items():
        q_ = sum((v[s]["qty"] for s in SIDES), ZERO)
        c_ = sum((v[s]["cost"] for s in SIDES), ZERO)
        pnl[k] = None if win is None else v[win]["qty"] - c_
        out[k] = {"qty": str(q_), "cost_usd": _s(c_), "pnl_usd": _s(pnl[k]),
                  "by_side": {s: {"qty": str(v[s]["qty"]), "cost_usd": _s(v[s]["cost"])} for s in SIDES}}
    out["fees_usd"] = _s(fees)
    matched = pnl["opening_matched"] + pnl["accumulation_matched"]
    out["matched_profit_usd"] = _s(matched)
    oqty, aqty = line["opening_matched"]["qty"], line["accumulation_matched"]["qty"]
    out["accumulation_vs_opening"] = {
        "matched_qty_ratio": None if oqty <= 0 else _s(aqty / oqty),
        "matched_pnl_minus_opening_usd": _s(pnl["accumulation_matched"] - pnl["opening_matched"]),
        "accumulation_pair_cost": None if aqty <= 0 else _s(line["accumulation_matched"]["cost"] / aqty),
        "opening_pair_cost": None if oqty <= 0 else _s(line["opening_matched"]["cost"] / oqty)}
    if win is None:
        out.update(residual_pnl_usd=None, matched_profit_lost_to_residual_usd=None,
                   matched_profit_lost_share=None, net_usd=None)
        return out
    resid = pnl["opening_residual"] + pnl["accumulation_residual"]
    lost = min(max(matched, ZERO), max(-resid, ZERO))
    out.update(residual_pnl_usd=_s(resid), matched_profit_lost_to_residual_usd=_s(lost),
               matched_profit_lost_share=None if matched <= 0 else _s(lost / matched),
               net_usd=_s(matched + resid - fees))
    return out
