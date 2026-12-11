"""Opportunity-based dynamic sizing for BTC5m maker orders.

DEFAULT OFF. `L5_BTC5M_DYN_SIZE=ON` (every window) or `=ALTERNATE`
(odd 5-minute slot since 00:00Z = arm B, as L5_BTC5M_WINWIN_FCV; run the
campaign with L5_BTC5M_WINWIN_FCV=ON so FCV is on in BOTH arms). Unset,
OFF or anything else: `apply` is never called and every decision is
byte-identical. Nothing here is deployed, armed or approved. The executor
reports the arm as `dyn_size_arm`; the runner logs it on every STEP.

Two parts (analysis/l5/btc5m/dyn_sizing/RESULT.md):

1. POST-LOCK REPLENISH (the part that changes orders). Once the window
   holds a locked pair (min(UP, DOWN) held > 0), a maker OPEN/EXTEND PLACE
   the controller already built is enlarged to up to `post_lock_mult` x
   its qty (default 5). Before any pair is locked the opening leg is never
   touched (the 07:40Z loser had no lock: it stays at 1x). The enlarged
   qty is then reduced until EVERY existing cap holds with everything
   resting and queued: max_exposure_usd, loss_room_usd (both the added
   cost and the added worst-case loss), the straddle side cap, the
   unmatched-dollar cap (straddle_max_unmatched_usd, every same-side
   order assumed filled) and the window worst-case-loss cap. Both of the
   last two must be configured (> 0) or nothing is enlarged.

2. COMPLETION sizing (the prior opp-sizing rule, kept; inert on the
   2026-12-10/11 tapes because the controller already sizes completions
   to the whole unmatched quantity):

Applied once per decision, last, to the PLACE orders the controller
already built (straddle, completion, accumulation, adaptive completion).
It only ever ENLARGES a maker order. A completion qualifies when:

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

3. OPPORTUNITY OPEN (default OFF; `L5_BTC5M_DYN_OPEN=ON`, and only in a
   window where part 1/2 is on, i.e. arm B). The FIRST leg of a window
   (no inventory on either side) is enlarged to up to `mult` x only when
   ALL hold: maker; px <= max_px (cheap side); FCV fill-conditioned edge
   fair(side, px) - px - fee >= min_edge (src/l5_btc5m_fcv.py, with the
   live FCV params; unreadable/INVALID -> 1x); time left in the window >=
   min_t_left_s. Then the same cap stack as part 1 cuts it (exposure,
   loss room, side cap, unmatched-dollar cap counting every resting,
   cancel-pending and same-step queued order, window worst-case loss).
   Thresholds: `L5_BTC5M_DYN_OPEN_PARAMS` =
   "mult=3,max_px=0.20,min_edge=0.03,min_t_left_s=150" (any subset; an
   unparsable or out-of-range value -> the rule is OFF, fail closed).
   Unset: nothing changes (byte-identical).

4. SEGMENTED SIZING (default OFF). `L5_BTC5M_SEG_SIZING=ON`: every window
   where opp sizing runs; `=ALTERNATE`: only odd 5-minute slots (the
   executor sets Params.seg_sizing), so with L5_BTC5M_DYN_SIZE=ON the even
   slots keep the part 1/3 sizing (A/B of segmented vs uniform sizing). Replaces the OPEN/EXTEND
   multipliers of parts 1 and 3 (and the base-clip override) with one
   multiplier per order class; COMPLETE handling (part 2) is unchanged:
     open      first leg of the window (no inventory either side)
     ext_pre   EXTEND before any pair is locked (directional)
     ext_hedge EXTEND after a pair is locked whose completion is
               executable now: px + other side's own bid <= 1 - min_lock
               - hedge_gap (an immediately hedgeable pair cluster)
     ext_dir   any other post-lock EXTEND (directional, grows unmatched)
   `L5_BTC5M_SEG_SIZING_PARAMS` =
   "open=3,ext_pre=1,ext_hedge=5,ext_dir=1,hedge_gap=0" (defaults; any
   subset; unparsable or out of bounds -> the rule is OFF, fail closed and
   the part 1/3 behaviour applies). The open class is additionally capped
   by the L5_BTC5M_DYN_OPEN gate: min(open, gate mult), i.e. 1x when that
   rule is off/invalid or the order fails max_px / min_t_left_s / min_edge.
   Every enlarged order is then cut by the
   same cap stack (_cut). Unset: nothing changes (byte-identical).
   analysis/l5/btc5m/seg_sizing/RESULT.md (MODELLED).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Dict, List, Optional

ENV = "L5_BTC5M_DYN_SIZE"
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


OPEN_ENV = "L5_BTC5M_DYN_OPEN"
OPEN_PARAMS_ENV = "L5_BTC5M_DYN_OPEN_PARAMS"
OPEN_DEFAULTS = {"mult": D("3"), "max_px": D("0.20"), "min_edge": D("0.03"),
                 "min_t_left_s": D("150")}
OPEN_BOUNDS = {"mult": (ONE, D("5")), "max_px": (D("0.01"), D("0.50")),
               "min_edge": (ZERO, D("0.5")), "min_t_left_s": (ZERO, D("300"))}
WINDOW_S = D("300")


def open_config(env: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Decimal]]:
    """Opportunity-OPEN config, or None (rule off: unset, not ON, or any
    parameter unparsable / out of bounds -> fail closed)."""
    e = os.environ if env is None else env
    if (e.get(OPEN_ENV) or "").strip().upper() != "ON":
        return None
    cfg = dict(OPEN_DEFAULTS)
    raw = (e.get(OPEN_PARAMS_ENV) or "").strip()
    for part in [x for x in raw.split(",") if x.strip()]:
        if "=" not in part:
            return None
        k, v = (y.strip() for y in part.split("=", 1))
        val = _d(v)
        if k not in cfg or val is None:
            return None
        lo, hi = OPEN_BOUNDS[k]
        if not lo <= val <= hi:
            return None
        cfg[k] = val
    return cfg


CLIP_ENV = "L5_BTC5M_DYN_CLIP_USD"


def base_mult(params: Any, env: Optional[Dict[str, str]] = None) -> Decimal:
    """Arm-B base-clip override: L5_BTC5M_DYN_CLIP_USD / params.clip_usd
    for every OPEN/EXTEND (then every cap cuts it). Unset, unparsable,
    <= the current clip or > 0.45 (the clip ceiling): 1 (off)."""
    e = os.environ if env is None else env
    raw = (e.get(CLIP_ENV) or "").strip()
    if not raw:
        return ONE
    want, cur = _d(raw), _d(getattr(params, "clip_usd", None))
    if want is None or cur is None or cur <= 0 or want > D("0.45"):
        return ONE
    return max(ONE, min(D("5"), want / cur))


SEG_ENV = "L5_BTC5M_SEG_SIZING"
SEG_PARAMS_ENV = "L5_BTC5M_SEG_SIZING_PARAMS"
SEG_DEFAULTS = {"open": D("3"), "ext_pre": D("1"), "ext_hedge": D("5"),
                "ext_dir": D("1"), "hedge_gap": D("0")}
SEG_BOUNDS = {"open": (ONE, D("5")), "ext_pre": (ONE, D("5")),
              "ext_hedge": (ONE, D("5")), "ext_dir": (ONE, D("5")),
              "hedge_gap": (ZERO, D("0.20"))}


def seg_config(env: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Decimal]]:
    """Segmented per-class sizing config, or None (off: unset, not ON, or
    any parameter unparsable / out of bounds -> fail closed)."""
    e = os.environ if env is None else env
    if (e.get(SEG_ENV) or "").strip().upper() not in ("ON", "ALTERNATE"):
        return None
    cfg = dict(SEG_DEFAULTS)
    raw = (e.get(SEG_PARAMS_ENV) or "").strip()
    for part in [x for x in raw.split(",") if x.strip()]:
        if "=" not in part:
            return None
        k, v = (y.strip() for y in part.split("=", 1))
        val = _d(v)
        if k not in cfg or val is None:
            return None
        lo, hi = SEG_BOUNDS[k]
        if not lo <= val <= hi:
            return None
        cfg[k] = val
    return cfg


def seg_arm(market_index: Optional[int], env=None) -> Dict[str, Any]:
    """Per-window segmented-sizing arm: ON -> on; ALTERNATE -> on for odd
    slot index; else OFF. An invalid config is reported as off."""
    e = os.environ if env is None else env
    raw = (e.get(SEG_ENV) or "").strip().upper()
    if raw not in ("ON", "ALTERNATE"):
        return {"mode": "OFF", "on": False}
    if seg_config(e) is None:
        return {"mode": raw, "on": False, "why": "PARAMS_INVALID"}
    if raw == "ON":
        return {"mode": "ON", "on": True}
    if market_index is None:
        return {"mode": "ALTERNATE", "on": False, "why": "SLUG_UNPARSEABLE"}
    return {"mode": "ALTERNATE", "on": market_index % 2 == 1,
            "window_index": market_index}


def seg_class(*, kind: str, side: str, px: Decimal, inv: Any, bid: Decimal,
              ask: Decimal, op: "OppParams", cfg: Dict[str, Decimal], C: Any) -> str:
    """open / ext_pre / ext_hedge / ext_dir for an OPEN/EXTEND PLACE."""
    if kind == "OPEN":
        return "open"
    if min(inv[C.UP][0], inv[C.DOWN][0]) <= 0:
        return "ext_pre"
    other_bid = (ONE - ask) if side == C.UP else bid
    if px + other_bid <= ONE - op.min_lock - cfg["hedge_gap"]:
        return "ext_hedge"
    return "ext_dir"


@dataclass(frozen=True)
class OppParams:
    max_mult: Decimal = D("5")
    min_lock: Decimal = D("0.04")       # pair cost <= 0.96
    adverse: Decimal = D("0.01")        # per-ct fill-conditioned haircut
    #: P(fill) of a maker completion: 73/124 completion orders filled in
    #: the 38 settled windows (2026-12-10/11). Measured, not a model.
    p_fill: Decimal = D("0.59")
    ref_edge: Decimal = D("0.01")       # EV/ct at which the multiplier is 1
    depth_frac: Decimal = D("0.10")
    max_orders_for_worst: int = 12
    #: OPEN/EXTEND multiplier once a pair is locked in the window. Owner
    #: 2026-12-11: arm B up to 5x for a bounded live A/B at larger size
    #: (offline, 2x was the smallest tested; RESULT.md). 1 disables it.
    post_lock_mult: Decimal = D("5")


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
          op: OppParams = OppParams(), p_up: Any = None,
          t_in_window_s: Any = None,
          env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    from src import l5_btc5m_controller as C
    ocfg = open_config(env)
    bmult = base_mult(params, env)
    scfg = seg_config(env)
    from src import l5_btc5m_acq_quality as ACQ
    acfg = ACQ.config(env)
    if scfg is not None and (
            (os.environ if env is None else env).get(SEG_ENV) or ""
    ).strip().upper() == "ALTERNATE" and not getattr(params, "seg_sizing",
                                                     False):
        scfg = None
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
                kind = "OPEN" if inv[side][0] == inv[other][0] == 0 \
                    else "EXTEND"
                tr["kind"] = kind
                if scfg is not None:
                    cls = seg_class(kind=kind, side=side, px=px, inv=inv,
                                    bid=bid, ask=ask, op=op, cfg=scfg, C=C)
                    tr.update(seg_class=cls, locked_pairs=str(
                        min(inv[C.UP][0], inv[C.DOWN][0])))
                    smult = scfg[cls]
                    if cls == "open":
                        # Never open larger than the gated DYN_OPEN rule
                        # permits: off/invalid -> 1x; else min(seg, gate).
                        gmult, gwhy = (ONE, "OPEN_GATE_OFF") if ocfg is None \
                            else _opp_open(tr, side=side, px=px, ocfg=ocfg,
                                           fee=fee, p_up=p_up,
                                           t_in=t_in_window_s, bid=bid,
                                           ask=ask)
                        tr["open_gate"] = gwhy
                        smult = min(smult, max(ONE, gmult))
                    qty = _cut(tr, mult=smult, why_ok="ENLARGED_SEG_%s"
                               % cls.upper(), side=side, px=px, q0=q0,
                               inv=inv, live=live, queued=queued, bk=bk,
                               room=room, step=step, cap=cap,
                               side_cap=side_cap, wl_cap=wl_cap,
                               params=params, op=op, C=C)
                    continue
                if ocfg is not None or bmult > ONE:
                    qty = _new_add(tr, kind=kind, side=side, px=px, q0=q0,
                                   inv=inv, live=live, queued=queued, bk=bk,
                                   room=room, step=step, cap=cap,
                                   side_cap=side_cap, wl_cap=wl_cap,
                                   params=params, op=op, C=C, ocfg=ocfg,
                                   bmult=bmult, fee=fee, p_up=p_up,
                                   t_in=t_in_window_s, bid=bid, ask=ask)
                    continue
                qty = _post_lock(tr, side=side, px=px, q0=q0, inv=inv,
                                 live=live, queued=queued, bk=bk, room=room,
                                 step=step, cap=cap, side_cap=side_cap,
                                 wl_cap=wl_cap, params=params, op=op, C=C)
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
            if acfg is not None and tr.get("kind") == "EXTEND" \
                    and qty is not None:
                qty = _acq_review(tr, side=side, px=px, q0=q0, qty=qty,
                                  inv=inv, live=live, queued=queued, bid=bid,
                                  ask=ask, op=op, fee=fee, cfg=acfg, C=C)
            if qty is not None and side in C.SIDES and px is not None:
                queued.append((side, px, qty))
            if qty is not None or tr.get("dropped") is not True:
                new_orders.append(o if qty == q0 else dict(o, qty=qty))
    out["orders"] = new_orders
    return out


def _acq_review(tr, *, side, px, q0, qty, inv, live, queued, bid, ask, op,
                fee, cfg, C) -> Optional[Decimal]:
    """L5_BTC5M_ACQ_QUALITY (default OFF): may only cut an EXTEND back to
    its fixed qty or drop it (src/l5_btc5m_acq_quality.py).  Any error ->
    the fixed qty (never larger)."""
    from src import l5_btc5m_acq_quality as ACQ
    try:
        same = [(p, q) for s, p, q in live + queued if s == side]
        new, atr = ACQ.review(
            kind="EXTEND", side=side, px=px, q0=q0, qty=qty,
            held={C.UP: (inv[C.UP][0], inv[C.UP][1]),
                  C.DOWN: (inv[C.DOWN][0], inv[C.DOWN][1])},
            same_side_resting=(sum((q for _, q in same), ZERO),
                               sum((p * q for p, q in same), ZERO)),
            bid=bid, ask=ask, min_lock=op.min_lock, fee=fee, cfg=cfg)
    except Exception as exc:                                   # noqa: BLE001
        tr["acq"] = {"why": "ACQ_ERROR:%s" % type(exc).__name__}
        return min(qty, q0)
    tr["acq"] = atr
    if new is None:
        tr["qty"] = "0"
        tr["dropped"] = True
    elif new != qty:
        tr["qty"] = str(new)
    return new


def _post_lock(tr: Dict[str, Any], *, side, px, q0, inv, live, queued, bk,
               room, step, cap, side_cap, wl_cap, params, op, C) -> Decimal:
    """Enlarge an OPEN/EXTEND only once a pair is locked; every cap binds.
    Returns the (possibly unchanged) qty and fills the trace row."""
    locked = min(inv[C.UP][0], inv[C.DOWN][0])
    tr.update(locked_pairs=str(locked))
    if op.post_lock_mult <= ONE:
        tr["why"] = "POST_LOCK_OFF"
        return q0
    if locked <= 0:
        tr["why"] = "NO_LOCKED_PAIR"
        return q0
    return _cut(tr, mult=op.post_lock_mult, why_ok="ENLARGED_POST_LOCK",
                side=side, px=px, q0=q0, inv=inv, live=live, queued=queued,
                bk=bk, room=room, step=step, cap=cap, side_cap=side_cap,
                wl_cap=wl_cap, params=params, op=op, C=C)


def _new_add(tr, *, kind, side, px, q0, inv, live, queued, bk, room, step,
             cap, side_cap, wl_cap, params, op, C, ocfg, bmult, fee, p_up,
             t_in, bid, ask) -> Decimal:
    """New modes (flags set). mult = base-clip mult x rule mult, where the
    rule mult is the post-lock mult once a pair is locked, else (with
    L5_BTC5M_DYN_OPEN) the opportunity mult for ANY pre-lock OPEN/EXTEND
    whose standalone economics qualify (no lock required). Then _cut."""
    locked = min(inv[C.UP][0], inv[C.DOWN][0])
    tr.update(locked_pairs=str(locked), base_mult=_q(bmult))
    if locked > 0:
        rmult, why = op.post_lock_mult, "POST_LOCK"
    elif ocfg is not None:
        rmult, why = _opp_open(tr, side=side, px=px, ocfg=ocfg, fee=fee,
                               p_up=p_up, t_in=t_in, bid=bid, ask=ask)
    else:
        rmult, why = ONE, "NO_LOCKED_PAIR"
    m = max(ONE, rmult) * bmult
    if m <= ONE:
        tr["why"] = why
        return q0
    return _cut(tr, mult=m, why_ok="ENLARGED_%s%s" % (
        why if rmult > ONE else "BASE", "+BASE" if bmult > ONE and
        rmult > ONE else ""), side=side, px=px, q0=q0, inv=inv, live=live,
        queued=queued, bk=bk, room=room, step=step, cap=cap,
        side_cap=side_cap, wl_cap=wl_cap, params=params, op=op, C=C)


def _opp_open(tr, *, side, px, ocfg, fee, p_up, t_in, bid, ask):
    """Opportunity mult for a pre-lock OPEN/EXTEND: cheap side, FCV edge,
    enough time left. Returns (mult, why)."""
    from src import l5_btc5m_fcv as FCV
    t = _d(t_in)
    t_left = None if t is None else WINDOW_S - t
    tr.update(open_rule={k: str(v) for k, v in ocfg.items()},
              t_left_s=_q(t_left))
    if px > ocfg["max_px"]:
        return ONE, "OPEN_NOT_CHEAP"
    if t_left is None or t_left < ocfg["min_t_left_s"]:
        return ONE, "OPEN_TOO_LATE"
    r = FCV.side_fair(side=side, px=px, p_up=p_up, bid=bid, ask=ask,
                      t_left_s=t_left, cfg=FCV.config())
    if r is None:
        return ONE, "OPEN_FCV_UNREADABLE"
    edge = r["fair"] - px - fee
    tr.update(fcv_fair=_q(r["fair"]), fcv_edge=_q(edge))
    if edge < ocfg["min_edge"]:
        return ONE, "OPEN_EDGE_BELOW_MIN"
    return ocfg["mult"], "OPEN"


def _cut(tr, *, mult, why_ok, side, px, q0, inv, live, queued, bk, room,
         step, cap, side_cap, wl_cap, params, op, C) -> Decimal:
    """Target q0*mult (and depth_frac of visible depth), reduced until every
    cap holds with everything resting (incl. cancel-pending) and queued."""
    um_cap = _d(getattr(params, "straddle_max_unmatched_usd", ZERO)) or ZERO
    if mult <= ONE:
        tr["why"] = "MULT_ONE"
        return q0
    if um_cap <= 0 or wl_cap <= 0:
        tr["why"] = "CAPS_NOT_CONFIGURED"          # fail closed: no enlarging
        return q0
    if room is None or room <= 0:
        tr["why"] = "NO_LOSS_ROOM"
        return q0
    stages = [("multiplier", q0 * mult)]
    dep = _d(bk.get("bid_shares") if side == C.UP else bk.get("ask_shares"))
    if dep is not None and dep > 0:
        stages.append(("depth", op.depth_frac * dep))
    tgt = min(v for _, v in stages)
    binding = min(stages, key=lambda s: s[1])[0]
    tgt = (tgt / step).to_integral_value(rounding=ROUND_FLOOR) * step
    base = live + queued
    rest_d = [{"side": s, "price": p, "qty": q} for s, p, q in base]
    w0 = C.worst_case_loss_usd(inv, base + [(side, px, q0)]) \
        if len(base) + 1 <= op.max_orders_for_worst else None

    def ok(x: Decimal) -> Optional[str]:
        if w0 is None:
            return "too_many_orders"
        tot = (inv[C.UP][1] + inv[C.DOWN][1]
               + sum((p * qq for _, p, qq in base), ZERO) + px * x)
        if cap is not None and tot > cap:
            return "max_exposure"
        if (x - q0) * px > room:
            return "loss_room"
        if side_cap > 0:
            sc = inv[side][1] + sum((p * qq for s, p, qq in base
                                     if s == side), ZERO) + px * x
            if sc > side_cap:
                return "side_cap"
        if C._prospective_unmatched_usd(side, px, x, inv,   # noqa: SLF001
                                        rest_d) > um_cap:
            return "unmatched_cap"
        w1 = C.worst_case_loss_usd(inv, base + [(side, px, x)])
        if w1 > wl_cap:
            return "window_loss_cap"
        if w1 - w0 > room:
            return "loss_room_worst"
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
        return q0
    tr.update(qty=str(tgt), mult=_q(mult), binding=binding,
              why=why_ok,
              unmatched_usd_after=_q(C._prospective_unmatched_usd(  # noqa: SLF001
                  side, px, tgt, inv, rest_d)),
              worst_before=_q(w0),
              worst_after=_q(C.worst_case_loss_usd(
                  inv, base + [(side, px, tgt)])))
    return tgt
