"""BTC5m maker-execution A/B candidate (2026-12-11). DEFAULT OFF.

`L5_BTC5M_MAKER_EXEC` = OFF (unset/empty) | PLACEMENT | REPRICE | FACTORIAL.
Any other value is reported as INVALID and runs the CONTROL cell everywhere
(no order is changed): the experiment can only ever fall back to the
unchanged rule. Unset, the executor does not import this module.

Motivation (OFFLINE, NOT established): analysis/l5/btc5m/fill_capture/
RESULT.md -- bids joining the best bid earned +0.12..0.15/ct in both
chronological halves, below-best bids lost, and winning-side bids sat below a
rising book and were cancelled late (median 33 s). The CI crosses zero and
placement was not randomised. This module randomises the two factors so
they are not confounded:

  Factor A, PLACEMENT.  CONTROL: the controller's price as decided (the
     current below-best / ladder rule).  JOIN: a post-only BUY the
     controller priced BELOW its side's best bid is raised to the best bid,
     only when the economics at the new price pass (see `econ_ok`).
  Factor B, REPRICING.  CONTROL: a resting bid is left to the existing
     cancel rules (requote / age / payoff retention).  FAST: a resting BUY
     of ours that the book has moved above (own best bid > our price) is
     cancelled by exact id at once -- again only when the economics at the
     best bid pass -- and its replacement is the controller's NEXT place on
     that side, sent at the best bid (economics re-checked), and only after
     the cancel is terminal. While the cancel is in flight every PLACE on
     that side is withheld, so no duplicate exposure can exist.

ASSIGNMENT is per (window, role), never per order -- an order's arm cannot
depend on what the previous order did. Role is OPEN (flat both sides),
EXTEND (adding to the heavier or equal side) or COMPLETE (adding to the
lighter side). Within each role the cells are permuted in blocks of
consecutive 5-minute windows (2 cells: blocks of 2; FACTORIAL: 4 cells,
blocks of 4) by a seeded SHA-256, so every block of windows is exactly
balanced per role: stratified by window block and role, reproducible from
the slug alone, and restart-proof. An unparseable slug is CONTROL.

What this layer never does: change a quantity (sizing, SEG_SIZING and every
sizing layer are identical across arms), add an order the controller did
not ask for, touch a non-post-only order, produce a price at or above the
side's ask (taker unreachable), or touch a CANCEL. Every downstream guard
-- post-only re-check, live-order limit, caps, preflight, watchdog,
reconciliation, exact-id cancel -- runs unchanged on what it returns.
"""
from __future__ import annotations

import hashlib
import os
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

FLAG_ENV = "L5_BTC5M_MAKER_EXEC"
MODES = ("PLACEMENT", "REPRICE", "FACTORIAL")
D = Decimal
ZERO, ONE = D("0"), D("1")
TICK = D("0.01")
PRICE_MAX = D("0.99")

#: PRE-REGISTERED, NOT FITTED.
SEED = "l5-btc5m-maker-exec-ab-v1"
ROLES = ("OPEN", "EXTEND", "COMPLETE")
#: adverse drift charged to a fill at the touch: the hybrid layer's
#: pre-registered JOIN figure (src/l5_btc5m_hybrid_exec.ADVERSE["JOIN"])
JOIN_ADVERSE = D("0.019")
#: FAST reprices per side per window; past it the side reverts to CONTROL
#: behaviour so the cancel rate is bounded
MAX_REPRICES_PER_SIDE = 6
#: resting reasons FAST may reprice (our post-only maker buys); anything
#: else, unknown included, is never touched
REPRICE_REASONS = ("STRADDLE_LEG", "ACCUMULATE_EXTEND", "STRADDLE_COMPLETION")


def mode(env: Optional[Dict[str, str]] = None) -> str:
    e = os.environ if env is None else env
    raw = (e.get(FLAG_ENV) or "").strip().upper()
    if raw in ("", "OFF"):
        return "OFF"
    return raw if raw in MODES else "INVALID"


def _d(x: Any) -> Optional[Decimal]:
    try:
        v = None if x is None or isinstance(x, bool) else D(str(x))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return v if v is not None and v.is_finite() else None


def window_key(market: Any) -> Optional[Tuple[str, int]]:
    """(YYYY-MM-DD, 5-minute index since 00:00Z) from `...-YYYY-MM-DD-HHMMz`."""
    if not isinstance(market, str) or len(market) < 17:
        return None
    t = market[-17:]
    if t[0] != "-" or t[5] != "-" or t[8] != "-" or t[11] != "-" or t[-1] != "z":
        return None
    digits = t[1:5] + t[6:8] + t[9:11] + t[12:16]
    if not (digits.isascii() and digits.isdigit()):
        return None
    hh, mm = int(t[12:14]), int(t[14:16])
    if hh > 23 or mm > 59:
        return None
    return t[1:11], (hh * 60 + mm) // 5


def _cells(m: str) -> List[Tuple[str, str]]:
    if m == "PLACEMENT":
        return [("CONTROL", "CONTROL"), ("JOIN", "CONTROL")]
    if m == "REPRICE":
        return [("CONTROL", "CONTROL"), ("CONTROL", "FAST")]
    if m == "FACTORIAL":
        return [("CONTROL", "CONTROL"), ("CONTROL", "FAST"),
                ("JOIN", "CONTROL"), ("JOIN", "FAST")]
    return [("CONTROL", "CONTROL")]


def _h(*parts: Any) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()


def assign(market: Any, role: str, m: Optional[str] = None) -> Dict[str, Any]:
    """The (A, B) cell of `role` in this window. Pure function of the slug,
    role and mode: blocked permutation, exactly balanced per role over each
    block of len(cells) consecutive windows."""
    m = mode() if m is None else m
    if m not in MODES or role not in ROLES:
        return {"A": "CONTROL", "B": "CONTROL", "why": "NOT_ASSIGNED"}
    wk = window_key(market)
    if wk is None:
        return {"A": "CONTROL", "B": "CONTROL", "why": "SLUG_UNPARSEABLE"}
    day, idx = wk
    cells = _cells(m)
    k = len(cells)
    block = idx // k
    perm = sorted(cells, key=lambda c: _h(SEED, m, day, block, role, c[0], c[1]))
    a, b = perm[idx % k]
    return {"A": a, "B": b, "block": block, "window_index": idx}


def role_of(side: str, inv: Dict[str, tuple]) -> str:
    other = "DOWN" if side == "UP" else "UP"
    if inv["UP"][0] == 0 and inv["DOWN"][0] == 0:
        return "OPEN"
    return "COMPLETE" if inv[side][0] < inv[other][0] else "EXTEND"


def side_book(side: str, bid: Decimal, ask: Decimal) -> Tuple[Decimal, Decimal]:
    return (bid, ask) if side == "UP" else (ONE - ask, ONE - bid)


def econ_ok(side: str, px: Decimal, qty: Decimal, *, inv, could, bid, ask,
            p_up: Decimal, room: Optional[Decimal], params: Any) -> Dict[str, Any]:
    """Do the marginal economics of buying `qty` of `side` at `px` still
    pass? ALL of: post-only (px < own ask, on grid, <= 0.99); edge
    q - px - JOIN_ADVERSE > max(0, straddle_min_ev_per_share); pair cost
    px + other side's average basis <= straddle_pair_ceiling whenever the
    other side is held (ceiling must be configured in (0, 1)); the
    window's worst-case settlement loss with this order AND everything else
    that could fill <= the loss room; and, when the payoff gate is on,
    `payoff_admission` at the new price. Any unreadable input refuses."""
    from src import l5_btc5m_controller as C
    sbid, sask = side_book(side, bid, ask)
    if px >= sask or px > PRICE_MAX or px < TICK or px != px.quantize(TICK):
        return {"ok": False, "why": "NOT_POST_ONLY"}
    q = p_up if side == "UP" else ONE - p_up
    min_ev = _d(getattr(params, "straddle_min_ev_per_share", ZERO)) or ZERO
    edge = q - px - JOIN_ADVERSE
    if not edge > max(ZERO, min_ev):
        return {"ok": False, "why": "EDGE", "edge": str(edge)}
    other = "DOWN" if side == "UP" else "UP"
    if inv[other][0] > 0:
        ceil = _d(getattr(params, "straddle_pair_ceiling", None))
        if ceil is None or not (ZERO < ceil < ONE):
            return {"ok": False, "why": "PAIR_CEILING_UNSET"}
        pair = px + inv[other][1] / inv[other][0]
        if pair > ceil:
            return {"ok": False, "why": "PAIR_COST", "pair": str(pair)}
    if room is None or room < 0:
        return {"ok": False, "why": "ROOM_UNREADABLE"}
    wc = C.worst_case_loss_usd(inv, list(could) + [(side, px, qty)])
    if wc > room:
        return {"ok": False, "why": "FLOOR", "worst": str(wc)}
    if getattr(params, "straddle_payoff_gate", False):
        pa = C.payoff_admission(side, px, qty, inv, bid, ask, params)
        if not pa.get("ok"):
            return {"ok": False, "why": "PAYOFF_GATE"}
    return {"ok": True, "why": None}


def _fmt(raw: Any, new: Decimal) -> Any:
    return str(new) if isinstance(raw, str) else float(new) \
        if isinstance(raw, float) else new


def apply(decision: Dict[str, Any], *, market: str, book: Any, inventory: Any,
          resting: Any, p_up: Any, loss_room_usd: Any, params: Any,
          state: Dict[str, Any], env: Optional[Dict[str, str]] = None
          ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """Returns (decision, trace). OFF: the SAME decision object and None.
    `state` is the caller's per-process memo (reprice counts and pending
    replacements, keyed by market); losing it on restart only reverts to
    CONTROL behaviour. No order id ever enters the trace."""
    m = mode(env)
    if m == "OFF":
        return decision, None
    trace: Dict[str, Any] = {"mode": m, "orders": [], "reprice": []}
    if m == "INVALID":
        trace["why"] = "FLAG_INVALID_CONTROL_EVERYWHERE"
        return decision, trace
    from src import l5_btc5m_controller as C
    wk = window_key(market)
    trace["window"] = None if wk is None else {"day": wk[0], "index": wk[1]}
    trace["cells"] = {r: {k: v for k, v in assign(market, r, m).items()
                          if k in ("A", "B")} for r in ROLES}
    bk = book if isinstance(book, dict) else {}
    bid, ask, p = _d(bk.get("bid")), _d(bk.get("ask")), _d(p_up)
    inv = C._read_inventory(inventory)                         # noqa: SLF001
    rest = C._read_resting(resting)                            # noqa: SLF001
    room = _d(loss_room_usd)
    if None in (bid, ask, p, inv, rest) or not (ZERO < p < ONE) \
            or not (ZERO < bid < ask < ONE):
        trace["why"] = "STATE_UNREADABLE_CONTROL"
        return decision, trace
    st = state.setdefault(market, {"count": {"UP": 0, "DOWN": 0},
                                   "pending": {}})
    for k in list(state):
        if k != market:
            del state[k]                       # a new window starts clean
    orders = list(decision.get("orders") or [])
    cancelled = {o.get("id") for o in orders
                 if isinstance(o, dict) and o.get("op") == "CANCEL"}
    live_ids = {r["id"] for r in rest}
    #: sides whose FAST cancel is still in flight: every PLACE withheld
    hold_side = set()
    for side, pend in list(st["pending"].items()):
        if pend["id"] in live_ids:
            hold_side.add(side)
        else:
            pend["confirmed"] = True

    # ---- Factor B: FAST reprice of resting bids the book has moved above
    new_cancels = []
    for r in rest:
        side = r["side"]
        if r["id"] in cancelled or r.get("cancel_pending") \
                or r.get("reason") not in REPRICE_REASONS \
                or side in hold_side:
            continue
        role = role_of(side, inv)
        cell = assign(market, role, m)
        sbid, _ = side_book(side, bid, ask)
        if cell["B"] != "FAST" or not sbid > r["price"]:
            continue
        rec = {"side": side, "role": role, "A": cell["A"], "B": cell["B"],
               "px": str(r["price"]), "target": str(sbid),
               "age_s": round(float(r["age_s"]), 3)}
        if st["count"][side] >= MAX_REPRICES_PER_SIDE:
            trace["reprice"].append(dict(rec, act="CAP_REACHED"))
            continue
        could = [(x["side"], x["price"], x["qty"]) for x in rest
                 if x["id"] != r["id"]] + [
            (o["side"], _d(o["price"]), _d(o["qty"])) for o in orders
            if isinstance(o, dict) and o.get("op") == "PLACE"
            and _d(o.get("price")) is not None and _d(o.get("qty")) is not None]
        ev = econ_ok(side, sbid, r["qty"], inv=inv, could=could, bid=bid,
                     ask=ask, p_up=p, room=room, params=params)
        if not ev["ok"]:
            trace["reprice"].append(dict(rec, act="REFUSED_ECON", why=ev["why"]))
            continue
        new_cancels.append({"op": "CANCEL", "id": r["id"]})
        cancelled.add(r["id"])
        st["count"][side] += 1
        st["pending"][side] = {"id": r["id"], "role": role, "confirmed": False}
        hold_side.add(side)
        trace["reprice"].append(dict(rec, act="CANCEL_FOR_REPRICE"))

    # ---- PLACE orders: withhold on held sides, replacement / Factor A
    out: List[Any] = []
    for o in orders:
        if not isinstance(o, dict) or o.get("op") != "PLACE":
            out.append(o)
            continue
        side, px, qty = o.get("side"), _d(o.get("price")), _d(o.get("qty"))
        if side not in ("UP", "DOWN") or px is None or qty is None:
            out.append(o)
            continue
        role = role_of(side, inv)
        cell = assign(market, role, m)
        rec = {"side": side, "role": role, "A": cell["A"], "B": cell["B"],
               "reason": o.get("reason"), "px": str(px), "new": str(px)}
        if side in hold_side:
            trace["orders"].append(dict(rec, act="WITHHELD_CANCEL_IN_FLIGHT",
                                        new=None))
            continue
        if o.get("post_only") is not True or o.get("intent", "BUY") != "BUY":
            out.append(o)
            trace["orders"].append(dict(rec, act="UNTOUCHED_NOT_MAKER_BUY"))
            continue
        sbid, _ = side_book(side, bid, ask)
        pend = st["pending"].get(side)
        replacement = bool(pend and pend.get("confirmed"))
        if replacement:
            del st["pending"][side]
            rec["act"] = "REPLACE_KEEP"
        elif cell["A"] == "JOIN" and px < sbid:
            rec["act"] = "JOIN_KEEP"
        else:
            out.append(o)
            trace["orders"].append(dict(rec, act="CONTROL"))
            continue
        if px >= sbid:
            out.append(o)
            trace["orders"].append(rec)
            continue
        could = [(x["side"], x["price"], x["qty"]) for x in rest
                 if x["id"] not in {c["id"] for c in new_cancels}] + [
            (x["side"], _d(x["price"]), _d(x["qty"])) for x in out
            if isinstance(x, dict) and x.get("op") == "PLACE"]
        ev = econ_ok(side, sbid, qty, inv=inv, could=could, bid=bid, ask=ask,
                     p_up=p, room=room, params=params)
        if not ev["ok"]:
            out.append(o)
            trace["orders"].append(dict(rec, act=rec["act"].split("_")[0]
                                        + "_REFUSED_ECON", why=ev["why"]))
            continue
        out.append(dict(o, price=_fmt(o.get("price"), sbid)))
        trace["orders"].append(dict(rec, new=str(sbid),
                                    act=rec["act"].split("_")[0] + "_RAISED"))
    if new_cancels:
        out = new_cancels + out
    res = dict(decision)
    res["orders"] = out
    return res, trace
