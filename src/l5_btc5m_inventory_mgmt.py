"""BTC5m held-inventory management (DEFAULT OFF; research / disarmed only).

Runs LAST in `controller.decide()`, after the hybrid layer, so it sees the
orders every path produced (core straddle, DACC accumulation, recovery,
hybrid rungs). It never raises a price and never creates a heavy-side add.

Flag `L5_BTC5M_INVENTORY_MGMT`:
  unset   -> the decision is returned unchanged (byte-identical).
  "ON"    -> step 1 (pair-cost guard) + step 2 (held-inventory decision).
  other   -> fails closed to step 1 only (the guard can only lower/drop).

Step 1 -- PAIR-COST GUARD, on every completion path (meas 2340z / 0000z):
  a. A BUY on the LIGHTER side is lowered (or dropped when below one tick)
     so that, with it and every other live lighter-side buy counted as
     filled, the WHOLE inventory's pair cost (total cost / matched qty)
     stays <= cap. A resting lighter-side buy above that price is
     cancelled by exact id (the core requote keeps resting legs and never
     re-checks them after a same-side add fills).
  b. Any new BUY is lowered so that it plus the highest live opposite-side
     buy stays <= cap (marginal pair ceiling; covers balanced inventory).
  cap = straddle_max_completed_pair_cost, else trajectory pair cost.

Step 2 -- HELD-INVENTORY DECISION (ON only), scored on the settlement
payoff vector {UP: qU - C, DOWN: qD - C}, maker fee 0, fair value of a
side = min(model p_side, book mid_side):
  HOLD          default.
  REPRICE       no live completion: post-only BUY of the unmatched qty at
                the light-side bid when it is within the guard cap.
  ACCEPT_LOSS   same, priced above the cap, only when fair_L - bid >=
                MIN_EDGE, the post-fill floor beats the HOLD floor, and the
                floor >= -budget; budget = min(COMPLETION_LOSS_USD,
                straddle_max_window_loss_usd, loss_room_usd), default 0.
  STOP          heavy-side BUYs removed (places dropped, resting cancelled)
                when the heavy side is marked falling, or the order's price
                exceeds fair_H.
  QUEUE_KEEP    a resting order at or above a new place's price on the
                same side, still within its guard limit, is kept (its
                cancel and the duplicate place are dropped).
Trace: res["evaluation"]["inventory_mgmt"].
"""
from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Dict, List, Optional

ENV = "L5_BTC5M_INVENTORY_MGMT"
LOSS_ENV = "L5_BTC5M_INVMGMT_COMPLETION_LOSS_USD"
EDGE_ENV = "L5_BTC5M_INVMGMT_MIN_EDGE"
D = Decimal
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")
REPRICE_REASON = "INVMGMT_COMPLETION_REPRICE"
ACCEPT_REASON = "INVMGMT_COMPLETION_ACCEPT_LOSS"


def mode(env: Optional[Dict[str, str]] = None) -> str:
    raw = ((env if env is not None else os.environ).get(ENV) or "").strip()
    if not raw:
        return "OFF"
    return "ON" if raw.upper() == "ON" else "GUARD"


def _d(x: Any) -> Optional[Decimal]:
    try:
        v = D(str(x))
        return v if v.is_finite() else None
    except Exception:                                          # noqa: BLE001
        return None


def _env_d(env, key, default):
    v = _d((env if env is not None else os.environ).get(key))
    return default if v is None or v < 0 else v


def _floor(x: Decimal) -> Decimal:
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def _fmt(raw: Any, new: Decimal) -> Any:
    return str(new) if isinstance(raw, str) else float(new) \
        if isinstance(raw, float) else new


def _other(s):
    return "DOWN" if s == "UP" else "UP"


def payoff(inv) -> Dict[str, Decimal]:
    c = inv["UP"][1] + inv["DOWN"][1]
    return {"UP": inv["UP"][0] - c, "DOWN": inv["DOWN"][0] - c}


def light_cap_price(inv, light, extra_qty, extra_cost, qty, cap):
    """Highest price x for `qty` more of `light` such that, with
    (extra_qty, extra_cost) of other live light buys also filled, total
    cost / matched qty <= cap."""
    h = _other(light)
    ql = inv[light][0] + extra_qty + qty
    matched = min(inv[h][0], ql)
    if matched <= 0 or qty <= 0:
        return None
    tot = inv["UP"][1] + inv["DOWN"][1] + extra_cost
    return _floor((cap * matched - tot) / qty)


def _is_buy_place(o):
    return o.get("op") == "PLACE" and o.get("intent", "BUY") == "BUY" \
        and o.get("side") in ("UP", "DOWN")


def apply(res: Dict[str, Any], *, book: Any, inventory: Any, resting: Any,
          params: Any, p_up: Any = None, loss_room_usd: Any = None,
          accumulation: Any = None,
          env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    m = mode(env)
    if m == "OFF":
        return res
    from src import l5_btc5m_controller as C
    tr: Dict[str, Any] = {"mode": m, "actions": []}
    out = dict(res)
    ev = dict(out.get("evaluation") or {})
    ev["inventory_mgmt"] = tr
    out["evaluation"] = ev
    cap = C._recovery_pair_cap(params)                         # noqa: SLF001
    inv = C._read_inventory(inventory)                         # noqa: SLF001
    rest = C._read_resting(resting)                            # noqa: SLF001
    orders = list(res.get("orders") or [])
    if inv is None or rest is None:
        # unreadable state: keep cancels only (fail closed)
        out["orders"] = [o for o in orders if not _is_buy_place(o)]
        tr["why"] = "STATE_UNREADABLE"
        return out
    if cap <= 0:
        tr["why"] = "NO_PAIR_CAP"
        return out
    tr["cap"] = str(cap)
    bk = book if isinstance(book, dict) else {}
    bid, ask = _d(bk.get("bid")), _d(bk.get("ask"))
    cancelled = {o.get("id") for o in orders if o.get("op") == "CANCEL"}
    acts = tr["actions"]

    def live_rest():
        return [r for r in rest if r["id"] not in cancelled]

    # ---- step 2 pre: QUEUE_KEEP (ON only), before the guard sees places
    if m == "ON":
        kept = []
        for o in orders:
            if not _is_buy_place(o) or o.get("post_only") is not True:
                kept.append(o)
                continue
            px = _d(o.get("price"))
            cand = [r for r in rest if r["id"] in cancelled
                    and r["side"] == o["side"] and px is not None
                    and r["price"] >= px and r["qty"] == _d(o.get("qty"))
                    and not r.get("cancel_pending")
                    and r["price"] <= px + TICK]
            if cand:
                r = cand[0]
                cancelled.discard(r["id"])
                orders = [x for x in orders if not (x.get("op") == "CANCEL"
                                                    and x.get("id") == r["id"])]
                acts.append({"act": "QUEUE_KEEP", "id": r["id"],
                             "side": r["side"], "price": str(r["price"])})
                continue
            kept.append(o)
        orders = [o for o in kept if o.get("op") != "CANCEL"
                  or o.get("id") in cancelled]

    # ---- step 2a: STOP heavy-side acquisition (ON only)
    q_up = _d(p_up)
    mid_up = (bid + ask) / 2 if bid is not None and ask is not None else None
    fair = None
    if q_up is not None and mid_up is not None and ZERO < q_up < ONE:
        fair = {"UP": min(q_up, mid_up), "DOWN": min(ONE - q_up, ONE - mid_up)}
    heavy = None
    if inv["UP"][0] != inv["DOWN"][0]:
        heavy = "UP" if inv["UP"][0] > inv["DOWN"][0] else "DOWN"
    if m == "ON" and heavy is not None:
        falling = {}
        if isinstance(accumulation, dict):
            falling = accumulation.get("falling") or {}
        stop_all = bool(falling.get(heavy)) if isinstance(falling, dict) else False
        new = []
        for o in orders:
            if _is_buy_place(o) and o["side"] == heavy:
                px = _d(o.get("price"))
                if stop_all or (fair is not None and px is not None
                                and px > fair[heavy]):
                    acts.append({"act": "STOP", "side": heavy,
                                 "price": o.get("price"),
                                 "why": "FALLING" if stop_all else "ABOVE_FAIR"})
                    continue
            new.append(o)
        orders = new
        for r in live_rest():
            if r["side"] == heavy and (stop_all or (
                    fair is not None and r["price"] > fair[heavy])):
                cancelled.add(r["id"])
                orders.append({"op": "CANCEL", "id": r["id"]})
                acts.append({"act": "STOP_CANCEL", "id": r["id"]})

    # ---- step 1: pair-cost guard over every BUY place, then resting
    def light_side(extra_up=ZERO, extra_dn=ZERO):
        u, d_ = inv["UP"][0] + extra_up, inv["DOWN"][0] + extra_dn
        return None if u == d_ else ("UP" if u < d_ else "DOWN")

    approved: List[Dict[str, Any]] = []
    guarded = []
    for o in orders:
        if not _is_buy_place(o):
            guarded.append(o)
            continue
        side, px, qty = o["side"], _d(o.get("price")), _d(o.get("qty"))
        if px is None or qty is None or qty <= 0:
            guarded.append(o)
            continue
        lim = px
        lt = light_side()
        if lt == side:
            oth = [(r["price"], r["qty"]) for r in live_rest() if r["side"] == side]
            oth += [(a["px"], a["qty"]) for a in approved if a["side"] == side]
            xq = sum((q for _, q in oth), ZERO)
            xc = sum((p * q for p, q in oth), ZERO)
            c = light_cap_price(inv, side, xq, xc, qty, cap)
            if c is not None:
                lim = min(lim, c)
        opp = [r["price"] for r in live_rest() if r["side"] == _other(side)]
        opp += [a["px"] for a in approved if a["side"] == _other(side)]
        if opp:
            lim = min(lim, _floor(cap - max(opp)))
        if lim < TICK:
            acts.append({"act": "GUARD_DROP", "side": side, "price": str(px)})
            continue
        if lim < px:
            acts.append({"act": "GUARD_LOWER", "side": side,
                         "from": str(px), "to": str(lim)})
            o = dict(o, price=_fmt(o.get("price"), lim))
        approved.append({"side": side, "px": lim, "qty": qty})
        guarded.append(o)
    orders = guarded
    lt = light_side()
    if lt is not None:
        # resting light-side buys, each checked as if all of them fill
        lr = sorted([r for r in live_rest() if r["side"] == lt],
                    key=lambda r: r["price"])
        acc_q, acc_c = ZERO, ZERO
        for r in lr:
            c = light_cap_price(inv, lt, acc_q, acc_c, r["qty"], cap)
            if c is not None and r["price"] > c:
                cancelled.add(r["id"])
                orders.append({"op": "CANCEL", "id": r["id"]})
                acts.append({"act": "GUARD_CANCEL", "id": r["id"],
                             "price": str(r["price"]), "cap_price": str(c)})
                continue
            acc_q += r["qty"]
            acc_c += r["price"] * r["qty"]

    # ---- step 2b: REPRICE / ACCEPT_LOSS / HOLD (ON only)
    if m == "ON" and heavy is not None and bid is not None and ask is not None:
        lt = _other(heavy)
        unm = inv[heavy][0] - inv[lt][0]
        sbid = bid if lt == "UP" else ONE - ask
        sask = ask if lt == "UP" else ONE - bid
        working = sum((r["qty"] for r in live_rest() if r["side"] == lt), ZERO)
        working += sum((a["qty"] for a in approved if a["side"] == lt), ZERO)
        decision = "HOLD"
        if working <= 0 and unm > 0 and ZERO < sbid < sask:
            c = light_cap_price(inv, lt, ZERO, ZERO, unm, cap)
            if c is not None and TICK <= sbid <= c:
                decision = "REPRICE"
                orders.append(C._place(lt, sbid, unm, REPRICE_REASON))  # noqa: SLF001
            elif fair is not None:
                budget = _env_d(env, LOSS_ENV, ZERO)
                for v in (getattr(params, "straddle_max_window_loss_usd", None),
                          loss_room_usd):
                    dv = _d(v)
                    if dv is not None and dv > 0:
                        budget = min(budget, dv)
                min_edge = _env_d(env, EDGE_ENV, D("0.02"))
                after = {k: (v[0], v[1]) for k, v in inv.items()}
                after[lt] = (after[lt][0] + unm, after[lt][1] + sbid * unm)
                f0, f1 = min(payoff(inv).values()), min(payoff(after).values())
                edge = fair[lt] - sbid
                tr["accept_eval"] = {"edge": str(edge), "floor_hold": str(f0),
                                     "floor_after": str(f1), "budget": str(budget)}
                if edge >= min_edge and f1 > f0 and f1 >= -budget:
                    decision = "ACCEPT_LOSS"
                    orders.append(C._place(lt, sbid, unm, ACCEPT_REASON))  # noqa: SLF001
        tr["decision"] = decision
        tr["payoff"] = {k: str(v) for k, v in payoff(inv).items()}
    out["orders"] = orders
    return out
