"""BTC5m hybrid execution layer (owner #251 19:39-19:44Z). DEFAULT OFF.

`L5_BTC5M_HYBRID_EXEC` = OFF (unset/empty) | A | B | C. Anything else is
INVALID and fails closed (no PLACE leaves; CANCELs still do).

  A  competitive post-only maker. For every post-only BUY the controller
     built, choose the price among
       PASSIVE  one tick behind the side's best bid,
       JOIN     the side's best bid,
       IMPROVE  one tick inside the spread (only when the spread is at
                least two ticks, so it can never touch the ask),
     by marginal economics:  P(fill | rung) * (q - price - fee - adverse(rung)).
     Replenishment orders go through the same choice. A price at or above
     the side's ask would be TAKER; it is never produced here and the
     executor's post-only guard re-checks it.
  B  A plus selective taker completion of ACTUALLY FILLED stranded
     inventory only (see `taker_completion`). Two policies,
     `L5_BTC5M_HYBRID_TAKER_POLICY` = LOCK (default; positive locked
     margin >= the existing min margin AND beating holding) or EV (cross
     when the conservative locked value beats the conservative hold EV;
     the executor's existing 1c min-margin floor still applies live, so
     EV can only cross where LOCK's margin floor is also met unless that
     executor rule is changed -- it is NOT changed here).
  C  the execution ladder, per potential pair: PASSIVE -> COMPETITIVE
     (JOIN/IMPROVE) -> TAKER COMPLETION, reassessed every step from
     marginal economics with no timers. A resting order is kept (queue
     priority preserved) unless the new rung beats it by more than the
     queue-reset cost. Taker completion is reached only for filled,
     unmatched inventory, only under the same grant as B, and never
     while our own order is working on the completing side: C first
     cancels that order and crosses on a later step after the cancel is
     reconciled (no cancel/fill race can over-complete).

Taker crossing (B, C) needs `params.taker_completion_only`, which the
executor sets only when ALL THREE existing owner switches grant it
(probe PAYOFF_AWARE_BOUNDED, envelope taker_allowed, and
L5_BTC5M_TAKER_COMPLETION=YES); without it B and C are maker-only. The
order is a STRADDLE_COMPLETION BUY that the executor re-checks with
`completion_taker_fault` (held qty, dearest basis, working qty, depth,
book age, 1c floor) and `may_submit`. No default of any switch changes.

The layer never changes quantity of a maker order, never adds a maker
order, never raises a completion (pair-ceiling) price, and never raises
any price when doing so would push the window's worst case past the
loss room. Every downstream cap, the watchdog, reconciliation and exact
order cancel are untouched.
"""
from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Dict, List, Optional

FLAG_ENV = "L5_BTC5M_HYBRID_EXEC"
POLICY_ENV = "L5_BTC5M_HYBRID_TAKER_POLICY"
D = Decimal
ZERO, ONE = D("0"), D("1")
TICK = D("0.01")
TAKER_REASON = "STRADDLE_COMPLETION"

#: PRE-REGISTERED, NOT FITTED. Relative fill probability per rung and the
#: adverse drift charged to a fill there. The 2026-12-04 fill lifecycle
#: (analysis/l5/btc5m/fill_lifecycle) shows a +1.5c edge at fill decaying
#: to -0.4c by 30 s (about 1.9c of adverse drift) and QUEUE_SELECT (fills
#: at the touch) as 55% of adverse value; a tick inside is first in line
#: for informed flow and pays more, a tick behind pays less.
RUNGS = ("PASSIVE", "JOIN", "IMPROVE")
P_FILL = {"PASSIVE": D("0.35"), "JOIN": D("0.60"), "IMPROVE": D("0.85")}
ADVERSE = {"PASSIVE": D("0.010"), "JOIN": D("0.019"), "IMPROVE": D("0.024")}
MAKER_FEE = ZERO
#: expected value given up by cancelling a resting order to reprice: its
#: queue position (time priority) resets. Charged per contract in C.
QUEUE_RESET_COST = D("0.003")
#: EV policy: holding is credited this much extra per share before a cross
#: may be preferred (model uncertainty, against crossing)
EV_UNCERTAINTY = D("0.02")
#: all-in taker fee coefficient observed on our account (#251); never less
OBSERVED_FEE_COEF = D("0.11")


def mode(env: Optional[Dict[str, str]] = None) -> str:
    e = os.environ if env is None else env
    raw = (e.get(FLAG_ENV) or "").strip().upper()
    if raw in ("", "OFF"):
        return "OFF"
    return raw if raw in ("A", "B", "C") else "INVALID"


def taker_policy(env: Optional[Dict[str, str]] = None) -> str:
    e = os.environ if env is None else env
    raw = (e.get(POLICY_ENV) or "").strip().upper()
    return "EV" if raw == "EV" else "LOCK"


def _d(x: Any) -> Optional[Decimal]:
    try:
        return None if x is None or isinstance(x, bool) else D(str(x))
    except Exception:                                          # noqa: BLE001
        return None


def side_book(side: str, bid: Decimal, ask: Decimal) -> tuple:
    """(best bid, best ask) in the side's own price space."""
    return (bid, ask) if side == "UP" else (ONE - ask, ONE - bid)


def rung_price(rung: str, sbid: Decimal, sask: Decimal,
               intent: str = "BUY") -> Optional[Decimal]:
    """The post-only price of `rung`, or None when it does not exist.
    SELL mirrors at the ask. Never returns a crossing price."""
    if intent == "SELL":
        px = {"PASSIVE": sask + TICK, "JOIN": sask, "IMPROVE": sask - TICK}[rung]
        ok = px > sbid and TICK <= px <= ONE - TICK
    else:
        px = {"PASSIVE": sbid - TICK, "JOIN": sbid, "IMPROVE": sbid + TICK}[rung]
        ok = px < sask and TICK <= px <= ONE - TICK
    return px.quantize(TICK) if ok else None


def is_taker(intent: str, price: Decimal, sbid: Decimal, sask: Decimal) -> bool:
    """A BUY at or above the ask (SELL at or below the bid) takes."""
    return price >= sask if intent != "SELL" else price <= sbid


def rung_value(rung: str, px: Decimal, q: Decimal) -> Decimal:
    return P_FILL[rung] * (q - px - MAKER_FEE - ADVERSE[rung])


def choose_rung(side: str, *, bid: Decimal, ask: Decimal, q: Decimal,
                cap_px: Optional[Decimal]) -> Dict[str, Any]:
    """Best post-only rung by marginal economics. `cap_px` is the highest
    price allowed (controller ceiling for a completion, or the loss-room
    bound); rungs above it are skipped. Ties go to the cheaper rung."""
    sbid, sask = side_book(side, bid, ask)
    cands = []
    for r in RUNGS:
        px = rung_price(r, sbid, sask)
        if px is None or (cap_px is not None and px > cap_px):
            continue
        assert not is_taker("BUY", px, sbid, sask)
        cands.append((rung_value(r, px, q), -px, r, px))
    if not cands:
        return {"rung": None, "price": None, "value": None}
    v, _, r, px = max(cands)
    return {"rung": r, "price": px, "value": v}


def taker_completion(side: str, *, book: Dict[str, Any], inv: Dict[str, tuple],
                     working_same_side: Decimal, q: Decimal, room: Decimal,
                     cfg: Dict[str, Any], policy: str,
                     maker_px: Optional[Decimal],
                     maker_pfill: Optional[Decimal] = None) -> Dict[str, Any]:
    """Crossing completion quantity for `side`, reusing
    `l5_btc5m_dynamic_sizing.taker_completion_qty` (unmatched FILLED qty,
    depth haircut, fee, slippage, max usd, loss room, hold comparison).
    Our own working qty on the completing side is subtracted first, so a
    maker fill racing the cross can never over-complete."""
    from src import l5_btc5m_dynamic_sizing as DS
    bid, ask = _d(book.get("bid")), _d(book.get("ask"))
    if bid is None or ask is None:
        return {"qty": ZERO, "why": "BOOK_UNREADABLE"}
    s_ask = ask if side == "UP" else ONE - bid
    shares = book.get("ask_shares") if side == "UP" else book.get("bid_shares")
    other = "DOWN" if side == "UP" else "UP"
    unmatched = inv[other][0] - inv[side][0] - working_same_side
    if unmatched <= 0:
        return {"qty": ZERO, "why": "NOTHING_UNMATCHED_NET_OF_WORKING"}
    if policy == "EV":
        min_margin, q_eff = D("-1"), q - EV_UNCERTAINTY
    else:
        min_margin, q_eff = _d(cfg.get("min_margin")) or D("0.01"), q
    v = DS.taker_completion_qty(
        side=side, ask=s_ask, ask_shares=shares, book_age_s=book.get("age_s"),
        inv=inv, rest_fills=[(side, ZERO, working_same_side)] if working_same_side > 0 else [],
        fixed=unmatched, q=q_eff, room=room,
        fee_coef=max(_d(cfg.get("fee_coef")) or ZERO, OBSERVED_FEE_COEF), min_margin=min_margin,
        max_usd=_d(cfg.get("max_usd")) or ZERO,
        slippage=_d(cfg.get("slippage")) or TICK,
        haircut=_d(cfg.get("haircut")) or D("0.25"),
        maker_px=None if maker_pfill is not None else maker_px,
        step=TICK, min_qty=TICK)
    if v["qty"] > 0 and maker_pfill is not None and maker_px is not None:
        # LADDER: the resting maker alternative is worth its lock only if
        # it fills (P_FILL of its rung), else the residual is held
        basis = inv[other][1] / inv[other][0]
        alt = maker_pfill * (ONE - basis - maker_px) + \
            (ONE - maker_pfill) * ((ONE - q_eff) - basis)
        if D(v["margin"]) <= alt:
            return {"qty": ZERO, "why": "MAKER_RUNG_DOMINATES",
                    "margin": v["margin"], "maker_alt": str(alt.quantize(D("0.0001")))}
    if v["qty"] > unmatched:                       # belt and braces
        v = dict(v, qty=unmatched)
    return v


def _pfill(side: str, px: Optional[Decimal], bid: Decimal, ask: Decimal) -> Optional[Decimal]:
    if px is None:
        return None
    sbid, _ = side_book(side, bid, ask)
    r = "IMPROVE" if px > sbid else "JOIN" if px == sbid else "PASSIVE"
    return P_FILL[r]


def _fill_prob(side: str, px: Decimal, bk: Dict[str, Any], bid: Decimal,
               ask: Decimal) -> Dict[str, Any]:
    """PASSIVE/COMPETITIVE class and P(fill within 30 s) for a maker BUY
    (src/l5_btc5m_fill_prob.py). Annotation only; failures are logged as
    an error field, never raised."""
    from src import l5_btc5m_fill_prob as FP
    try:
        tl = bk.get("time_left_s")
        if tl is None and bk.get("t_in_window_s") is not None:
            tl = 300.0 - float(bk["t_in_window_s"])
        return FP.estimate(side, px, bid=bid, ask=ask,
                           queue_ahead=bk.get("bid_shares") if side == "UP" else bk.get("ask_shares"),
                           time_left_s=tl, touch_change_rate=bk.get("touch_change_rate"))
    except Exception as exc:                                   # noqa: BLE001
        return {"error": type(exc).__name__}


def _fail(res: Dict[str, Any], why: str) -> Dict[str, Any]:
    out = dict(res)
    out["orders"] = [o for o in res.get("orders") or [] if o.get("op") != "PLACE"]
    out["hybrid_exec"] = {"on": True, "why": why}
    return out


def _fmt(raw: Any, new: Decimal) -> Any:
    return str(new) if isinstance(raw, str) else float(new) if isinstance(raw, float) else new


def apply(res: Dict[str, Any], *, book: Any, inventory: Any, resting: Any,
          p_up: Any, loss_room_usd: Any, params: Any = None,
          env: Optional[Dict[str, str]] = None,
          taker_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    m = mode(env)
    if m == "OFF":
        return res
    if m == "INVALID":
        return _fail(res, "FLAG_INVALID")
    from src import l5_btc5m_controller as C
    bk = book if isinstance(book, dict) else {}
    bid, ask = _d(bk.get("bid")), _d(bk.get("ask"))
    p = _d(p_up)
    inv = C._read_inventory(inventory)                         # noqa: SLF001
    rest = C._read_resting(resting)                            # noqa: SLF001
    room = _d(loss_room_usd)
    if None in (bid, ask, p, inv, rest, room) or not (ZERO < p < ONE):
        return _fail(res, "STATE_UNREADABLE")
    cancelled = {o.get("id") for o in res.get("orders") or [] if o.get("op") == "CANCEL"}
    live = [r for r in rest if r["id"] not in cancelled]
    could = [(r["side"], r["price"], r["qty"]) for r in live]
    orders, trace, extra = [], [], []
    granted = bool(getattr(params, "taker_completion_only", False))
    policy = taker_policy(env)
    from src import l5_btc5m_fill_prob as FP
    fill_log = FP.enabled(env)
    for o in res.get("orders") or []:
        if (o.get("op") != "PLACE" or o.get("post_only") is not True
                or o.get("intent", "BUY") != "BUY"):
            orders.append(o)
            continue
        side, px = o.get("side"), _d(o.get("price"))
        qty = _d(o.get("qty"))
        if side not in ("UP", "DOWN") or px is None or qty is None:
            orders.append(o)
            continue
        q = p if side == "UP" else ONE - p
        completion = "COMPLETION" in str(o.get("reason") or "")
        cap = px if completion else px + TICK
        w0 = C.worst_case_loss_usd(inv, could)
        # never raise into a loss-room breach
        while cap > px and C.worst_case_loss_usd(inv, could + [(side, cap, qty)]) > room \
                and C.worst_case_loss_usd(inv, could + [(side, cap, qty)]) > w0:
            cap -= TICK
        ch = choose_rung(side, bid=bid, ask=ask, q=q, cap_px=cap)
        tr = {"side": side, "price": str(px), "reason": o.get("reason"),
              "rung": ch["rung"], "new": None if ch["price"] is None else str(ch["price"])}
        if ch["price"] is None:
            orders.append(o)
            tr["kept"] = "NO_POST_ONLY_RUNG"
            trace.append(tr)
            continue
        new = ch["price"]
        if m == "C":
            # queue priority: a working order on this side that is still a
            # valid post-only rung is kept unless the new rung beats it by
            # more than the queue-reset cost
            w = [r for r in live if r["side"] == side]
            sbid, sask = side_book(side, bid, ask)
            if w and not is_taker("BUY", w[0]["price"], sbid, sask) and w[0]["price"] <= cap:
                cur = w[0]["price"]
                cur_r = "IMPROVE" if cur > sbid else "JOIN" if cur == sbid else "PASSIVE"
                gain = ch["value"] - rung_value(cur_r, cur, q)
                if gain <= QUEUE_RESET_COST:
                    new = cur
                    tr["queue_kept"] = True
        tr["changed"] = new != px
        if fill_log:
            # logging only (L5_BTC5M_FILL_PROB_LOG): never changes the order
            tr["fill_prob"] = _fill_prob(side, new, bk, bid, ask)
        trace.append(tr)
        orders.append(dict(o, price=_fmt(o.get("price"), new)))
    if m in ("B", "C"):
        tcfg = taker_cfg or {}
        for side in ("UP", "DOWN"):
            other = "DOWN" if side == "UP" else "UP"
            if inv[other][0] - inv[side][0] <= 0:
                continue
            if not granted:
                trace.append({"side": side, "taker": "NOT_GRANTED"})
                continue
            working = sum((r["qty"] for r in live if r["side"] == side), ZERO)
            q = p if side == "UP" else ONE - p
            mk = next((_d(x.get("price")) for x in orders
                       if x.get("op") == "PLACE" and x.get("side") == side), None)
            if m == "C" and working > 0:
                # ladder: evaluate as if the maker were withdrawn; if the
                # cross wins, cancel first and cross after reconciliation
                v = taker_completion(side, book=bk, inv=inv, working_same_side=ZERO,
                                     q=q, room=room, cfg=tcfg, policy=policy, maker_px=mk,
                                     maker_pfill=_pfill(side, mk, bid, ask))
                if v["qty"] > 0:
                    for r in live:
                        if r["side"] == side and r["id"] not in cancelled:
                            extra.append({"op": "CANCEL", "id": r["id"]})
                    orders = [x for x in orders if not (x.get("op") == "PLACE" and x.get("side") == side)]
                    trace.append({"side": side, "taker": "CANCEL_THEN_CROSS"})
                continue
            v = taker_completion(side, book=bk, inv=inv, working_same_side=working,
                                 q=q, room=room, cfg=tcfg, policy=policy, maker_px=mk,
                                 maker_pfill=_pfill(side, mk, bid, ask) if m == "C" else None)
            trace.append({"side": side, "taker": v.get("why") or "CROSS",
                          "qty": str(v["qty"]), "margin": v.get("margin")})
            if v["qty"] > 0:
                if m == "C":
                    orders = [x for x in orders if not (x.get("op") == "PLACE" and x.get("side") == side)]
                extra.append(C._place(side, v["px"].quantize(TICK), v["qty"],  # noqa: SLF001
                                      TAKER_REASON, post_only=False))
    out = dict(res)
    out["orders"] = orders + extra
    out["hybrid_exec"] = {"on": True, "mode": m, "policy": policy,
                          "granted": granted, "orders": trace}
    return out
