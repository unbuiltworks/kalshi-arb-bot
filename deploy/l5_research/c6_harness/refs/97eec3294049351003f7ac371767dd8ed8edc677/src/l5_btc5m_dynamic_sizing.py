"""Dynamic order sizing for the BTC5m controller (owner #251, 2026-12-09 15:47Z).

DEFAULT OFF (`L5_BTC5M_DYNAMIC_SIZING=ON` enables it). With the flag off
`apply` is never called and `decide` returns exactly what it did before.

Applied once per decision, after every existing gate, to the PLACE orders
the controller already constructed on all three paths (opening, completion,
same-side accumulation). It resizes an order's quantity BOTH WAYS (owner #251 16:37Z): down to
zero (dropped) on thin or absent robust edge, and up to `max_mult` x the
fixed clip only on a robust edge; it drops orders that lose the
competition for the shared live-order slots. It never changes a price, never adds an order, never makes an order
a taker, and never touches CANCEL operations. Every hard cap -- live-order
count, class budgets, campaign window count, authorization, the envelope --
is enforced downstream exactly as before; this layer can only add refusals.

Per order, with q = P(side wins) from p_up:
  edge/ct   = q - price - fee - adverse_allowance - uncertainty * sqrt(q(1-q))
  hedge/ct  = (worst_case_loss_before - worst_case_loss_if_filled) / qty,
              both on HELD inventory only (resting orders never credited)
              (positive for a completion: it lowers the settlement floor)
  score/ct  = edge/ct + risk_weight * max(0, hedge/ct)
  target    = fixed_qty * clamp(score / ref_edge, 0, max_mult)
              (above the clip only when edge/ct > 0 and score > ref_edge)
            * time factor (t_left / ramp, capped at 1; zero below min_t_left)
  capped by depth_frac * visible depth on our side, and by the remaining
  loss room (worst-case settlement loss incl. resting and this order must
  not exceed loss_room_usd), floored to the venue step; below min_qty -> 0.
Then the surviving orders are ranked by score * qty and only as many as
the free live-order slots (max_live minus resting orders not being
cancelled) are kept.

Stale or unreadable inputs (p_up missing, p_age_s above stale_s, book
unreadable, inventory/resting unreadable, loss room unreadable) size every
new PLACE to zero. The decision is recomputed every step, so fills,
cancels and book changes are reflected at the next step.

Taker sizing: evaluation and logging only (`taker_eval` in the trace).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Dict, List, Optional

FLAG_ENV = "L5_BTC5M_DYNAMIC_SIZING"
D = Decimal
ZERO, ONE = D("0"), D("1")


def mode(env: Optional[Dict[str, str]] = None) -> str:
    """OFF (unset/empty/OFF), ON, or INVALID (anything else: fail closed)."""
    e = os.environ if env is None else env
    raw = (e.get(FLAG_ENV) or "").strip().upper()
    if raw in ("", "OFF"):
        return "OFF"
    return "ON" if raw == "ON" else "INVALID"


def enabled(env: Optional[Dict[str, str]] = None) -> bool:
    return mode(env) != "OFF"


def fail_closed(res: Dict[str, Any], why: str) -> Dict[str, Any]:
    """Sizing unavailable: no PLACE leaves, cancels still do. Never a
    silent fallback to the fixed quantity."""
    return _zero_all(res, why)


TAKER_REASON = "STRADDLE_COMPLETION"


def taker_completion_qty(*, side: str, ask: Decimal, ask_shares: Any,
                         book_age_s: Any, inv: Dict[str, tuple],
                         rest_fills: List[tuple], fixed: Decimal,
                         q: Decimal, room: Decimal, fee_coef: Decimal,
                         min_margin: Decimal, max_usd: Decimal,
                         slippage: Decimal, haircut: Decimal,
                         maker_px: Optional[Decimal], step: Decimal,
                         min_qty: Decimal, max_book_age_s: float = 3.0
                         ) -> Dict[str, Any]:
    """Feasible crossing COMPLETION quantity, or 0 with a reason.

    Completes only held UNMATCHED quantity on the other side (never opens,
    never over-completes, never forces balance). Charges the ask plus
    slippage and the venue taker fee; requires the completed pair to lock
    at least `min_margin` per pair; believes only `haircut` of displayed
    depth; spends at most `max_usd`; must fit the loss room; and must beat
    the alternative of resting the maker completion at `maker_px` (its
    locked margin) by more than the taker's extra cost, i.e. the cross
    must have positive incremental value vs holding/resting.
    """
    other = "DOWN" if side == "UP" else "UP"
    held_q, held_c = inv[other]
    unmatched = held_q - inv[side][0] - sum(
        (f[2] for f in rest_fills if f[0] == side), ZERO)
    if unmatched <= 0:
        return {"qty": ZERO, "why": "NOTHING_UNMATCHED"}
    try:
        if book_age_s is None or float(book_age_s) > max_book_age_s:
            return {"qty": ZERO, "why": "BOOK_STALE"}
    except (TypeError, ValueError):
        return {"qty": ZERO, "why": "BOOK_STALE"}
    dep = _d(ask_shares)
    if dep is None or dep <= 0:
        return {"qty": ZERO, "why": "DEPTH_UNREADABLE"}
    if max_usd <= 0:
        return {"qty": ZERO, "why": "MAX_USD_ZERO"}
    px = ask + slippage
    if not (ZERO < px < ONE):
        return {"qty": ZERO, "why": "PRICE_OUT_OF_RANGE"}
    fee = fee_coef * px * (ONE - px)
    basis = held_c / held_q
    margin = ONE - basis - px - fee
    if margin < min_margin:
        return {"qty": ZERO, "why": "MARGIN_BELOW_MIN",
                "margin": str(margin.quantize(D("0.0001")))}
    # incremental value vs resting the maker completion instead: the maker
    # locks ONE - basis - maker_px only IF it fills; the residual's expected
    # value while unfilled is q - basis per share. The cross is worth it
    # only when its certain margin beats that expectation.
    q_held = ONE - q                  # q is P(completing side wins)
    hold_ev = (q_held - basis) if maker_px is None else max(
        q_held - basis, ONE - basis - maker_px - D("0.02"))
    if margin <= hold_ev:
        return {"qty": ZERO, "why": "HOLDING_DOMINATES",
                "margin": str(margin.quantize(D("0.0001"))),
                "hold_ev": str(hold_ev.quantize(D("0.0001")))}
    cap = min(unmatched, fixed, haircut * dep, max_usd / (px + fee))
    tq = _floor(cap, step)
    while tq > 0 and _worst(_add(inv, side, px + fee, tq), rest_fills) > room \
            and _worst(_add(inv, side, px + fee, tq), rest_fills) > \
            _worst(inv, rest_fills):
        tq = _floor(tq - step, step)
    if tq < min_qty:
        return {"qty": ZERO, "why": "BELOW_MIN_QTY"}
    return {"qty": tq, "why": None, "px": px, "fee_per_ct": fee,
            "margin": str(margin.quantize(D("0.0001")))}


@dataclass(frozen=True)
class SizingParams:
    ref_edge: Decimal = D("0.05")          # score at which the fixed size is used
    adverse_allowance: Decimal = D("0.02")
    uncertainty: Decimal = D("0.10")       # haircut multiplier on sqrt(q(1-q))
    risk_weight: Decimal = D("0.50")
    depth_frac: Decimal = D("0.10")
    ramp_s: float = 60.0                   # full size while t_left >= ramp_s
    min_t_left_s: float = 10.0
    stale_s: float = 10.0
    max_live: int = 2
    #: BIDIRECTIONAL (owner #251 16:37Z): the clip may grow up to this
    #: multiple, but ONLY when the robust score (after the uncertainty
    #: haircut and adverse allowance) exceeds ref_edge; a thinner score
    #: can only shrink it. Every hard cap still binds (loss room here;
    #: per-side/unmatched/window/account/campaign caps, order budgets and
    #: the 2-live-order limit in the executor, unchanged).
    max_mult: Decimal = D("2")
    #: INVENTORY: an add on the side we are already long unmatched is
    #: scaled by 1 / (1 + inventory_k * unmatched_same_side / clip), so a
    #: growing one-sided position takes smaller and smaller clips
    inventory_k: Decimal = D("0.5")
    maker_fee_per_ct: Decimal = ZERO
    taker_fee_rate: Decimal = D("0.07")


def _d(x: Any) -> Optional[Decimal]:
    try:
        return None if x is None or isinstance(x, bool) else D(str(x))
    except Exception:                                          # noqa: BLE001
        return None


def _floor(x: Decimal, step: Decimal) -> Decimal:
    if x <= 0:
        return ZERO
    return ((x / step).to_integral_value(rounding=ROUND_FLOOR) * step).quantize(step)


def _worst(inv: Dict[str, tuple], fills: List[tuple]) -> Decimal:
    from src.l5_btc5m_controller import worst_case_loss_usd
    return worst_case_loss_usd(inv, fills)


def _add(inv: Dict[str, tuple], side: str, px: Decimal, q: Decimal):
    out = dict(inv)
    out[side] = (inv[side][0] + q, inv[side][1] + px * q)
    return out


def _zero_all(res: Dict[str, Any], why: str) -> Dict[str, Any]:
    out = dict(res)
    out["orders"] = [o for o in res.get("orders") or [] if o.get("op") != "PLACE"]
    dropped = len(res.get("orders") or []) - len(out["orders"])
    out["dynamic_sizing"] = {"on": True, "why": why, "dropped": dropped,
                             "orders": [],
                             "fixed_counterfactual": fixed_counterfactual(res)}
    if dropped and not out["orders"]:
        out["why"] = "DYNAMIC_SIZING_ZERO:" + why
    return out


def fixed_counterfactual(res: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The PLACE orders the fixed controller constructed, before resizing
    (side, price, qty, reason, post_only). Observability only."""
    return [{"side": o.get("side"), "price": str(o.get("price")),
             "qty": str(o.get("qty")), "reason": o.get("reason"),
             "post_only": o.get("post_only")}
            for o in res.get("orders") or [] if o.get("op") == "PLACE"]


def _q4(x: Any) -> Optional[str]:
    try:
        return str(D(str(x)).quantize(D("0.0001")))
    except Exception:                                          # noqa: BLE001
        return None


def _binding(stages: List[tuple]) -> Optional[str]:
    """Name of the stage that removed the most quantity (first on ties)."""
    best, name = ZERO, None
    for i in range(1, len(stages)):
        drop = stages[i - 1][1] - stages[i][1]
        if drop > best:
            best, name = drop, stages[i][0]
    return name


def apply(res: Dict[str, Any], *, book: Any, t_in_window_s: Any,
          inventory: Any, resting: Any, p_up: Any, p_age_s: Any = None,
          loss_room_usd: Any = None, window_s: float = 300.0,
          step: Decimal = D("0.01"), min_qty: Decimal = D("0.01"),
          sp: SizingParams = SizingParams(),
          taker_completion: bool = False,
          taker: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from src import l5_btc5m_controller as C
    places = [o for o in res.get("orders") or [] if o.get("op") == "PLACE"]
    if not places:
        return res
    p = _d(p_up)
    if p is None or not (ZERO < p < ONE):
        return _zero_all(res, "P_UNREADABLE")
    try:
        age = None if p_age_s is None else float(p_age_s)
    except (TypeError, ValueError):
        age = None
    if age is None or age > sp.stale_s:
        return _zero_all(res, "P_STALE")
    inv = C._read_inventory(inventory)                         # noqa: SLF001
    rest = C._read_resting(resting)                            # noqa: SLF001
    if inv is None or rest is None:
        return _zero_all(res, "STATE_UNREADABLE")
    room = _d(loss_room_usd)
    if room is None:
        return _zero_all(res, "LOSS_ROOM_UNREADABLE")
    try:
        t_left = float(window_s) - float(t_in_window_s)
    except (TypeError, ValueError):
        return _zero_all(res, "TIME_UNREADABLE")
    if t_left < sp.min_t_left_s:
        return _zero_all(res, "TOO_LATE")
    bk = book if isinstance(book, dict) else {}
    bid, ask = _d(bk.get("bid")), _d(bk.get("ask"))
    if bid is None or ask is None:
        return _zero_all(res, "BOOK_UNREADABLE")
    tfac = min(D("1"), D(str(t_left / sp.ramp_s))) if sp.ramp_s > 0 else ONE

    cancelled = {o.get("id") for o in res.get("orders") or []
                 if o.get("op") == "CANCEL"}
    live_rest = [r for r in rest if r["id"] not in cancelled]
    rest_fills = [(r["side"], r["price"], r["qty"]) for r in live_rest]
    slots = max(0, int(sp.max_live) - len(live_rest))

    traces, sized = [], []
    for o in places:
        side, px, fixed = o["side"], _d(o["price"]), _d(o["qty"])
        tr = {"side": side, "price": str(px), "fixed_qty": str(fixed),
              "reason": o.get("reason")}
        if px is None or fixed is None or fixed <= 0:
            tr.update(qty="0", why="UNREADABLE")
            traces.append(tr)
            continue
        if o.get("post_only") is False:
            # the ONLY crossing order this layer can pass: a selective
            # taker COMPLETION, and only with the completion-only grant
            # (three owner switches, attached by the executor) and the
            # taker config. Everything else that crosses is dropped.
            tk = taker or {}
            if not (taker_completion and o.get("reason") == TAKER_REASON
                    and o.get("intent") == "BUY"):
                tr.update(qty="0", why="CROSSING_NOT_GRANTED")
                traces.append(tr)
                continue
            q_ = p if side == C.UP else ONE - p
            ask_ = ask if side == C.UP else ONE - bid
            shares = bk.get("ask_shares") if side == C.UP else bk.get("bid_shares")
            v = taker_completion_qty(
                side=side, ask=ask_, ask_shares=shares,
                book_age_s=bk.get("age_s"), inv=inv, rest_fills=rest_fills,
                fixed=fixed, q=q_, room=room,
                fee_coef=_d(tk.get("fee_coef")) or D("0.095"),
                min_margin=_d(tk.get("min_margin")) or D("0.01"),
                max_usd=_d(tk.get("max_usd")) or ZERO,
                slippage=_d(tk.get("slippage")) or D("0.01"),
                haircut=_d(tk.get("haircut")) or D("0.25"),
                maker_px=_d(tk.get("maker_px")), step=step, min_qty=min_qty)
            tr.update(taker=True, qty=str(v["qty"]), why=v["why"],
                      margin=v.get("margin"))
            traces.append(tr)
            if v["qty"] > 0:
                sized.append((ONE * v["qty"] * 100, v["qty"], o, tr))
            continue
        q = p if side == C.UP else ONE - p
        unc = sp.uncertainty * D(str(float(q * (ONE - q)) ** 0.5))
        _ratio_raw = None
        edge = q - px - sp.maker_fee_per_ct - sp.adverse_allowance - unc
        w0 = _worst(inv, rest_fills)
        # SAFETY (#251 19:22Z): hedge credit from HELD inventory only. A
        # resting order is never owned and never protection; it enters
        # only the loss-room worst case below, where it can only add loss.
        w0h = _worst(inv, [])
        w1 = _worst(_add(inv, side, px, fixed), [])
        hedge = (w0h - w1) / fixed
        # credit only a floor improvement; a floor that worsens is bounded
        # by the loss-room cap below rather than penalised twice
        score = edge + sp.risk_weight * max(ZERO, hedge)
        _ratio_raw = score / sp.ref_edge
        ratio = max(ZERO, min(sp.max_mult, score / sp.ref_edge))
        if edge <= ZERO and ratio > ONE:
            # a completion's floor credit may keep it at the clip, never
            # grow it: growth needs positive robust edge of its own
            ratio = ONE
        same = inv[side][0] - inv[C.DOWN if side == C.UP else C.UP][0] + sum(
            (f[2] for f in rest_fills if f[0] == side), ZERO)
        ifac = ONE / (ONE + sp.inventory_k * max(ZERO, same) / fixed)
        tq = fixed * ratio * tfac * ifac
        _q_mult = tq
        _dep_cap = None
        # depth: our own side's resting depth at the touch
        dep = _d(bk.get("bid_shares") if side == C.UP else bk.get("ask_shares"))
        if dep is not None and dep > 0:
            _dep_cap = sp.depth_frac * dep
            tq = min(tq, sp.depth_frac * dep)
        _q_depth = tq
        # loss room: shrink until the worst case fits
        tq = _floor(tq, step)
        _q_floor = tq
        while tq > 0 and _worst(inv, rest_fills + [(side, px, tq)]) > room \
                and _worst(inv, rest_fills + [(side, px, tq)]) > w0:
            tq = _floor(tq - step, step)
        _q_room = tq
        _min_ok = not (tq < min_qty)
        if tq < min_qty:
            tq = ZERO
        # ---- observability only: nothing below feeds back into tq ----
        _r1 = fixed * ratio
        _stages = [("fixed", fixed), ("edge_ratio", _r1),
                   ("time_factor", _r1 * tfac),
                   ("inventory_factor", _q_mult), ("depth_cap", _q_depth),
                   ("step_floor", _q_floor), ("loss_room", _q_room),
                   ("min_qty", tq)]
        _w_after = _worst(inv, rest_fills + [(side, px, _q_room)]) \
            if _q_room > 0 else w0
        tr.update(components={
            "q": _q4(q), "raw_edge": _q4(q - px),
            "maker_fee": _q4(sp.maker_fee_per_ct),
            "adverse_allowance": _q4(sp.adverse_allowance),
            "uncertainty_penalty": _q4(unc), "robust_edge": _q4(edge),
            "hedge_per_ct": _q4(hedge), "score": _q4(score),
            "ratio_pre_clamp": _q4(_ratio_raw), "ratio": _q4(ratio),
            "time_factor": _q4(tfac), "inventory_factor": _q4(ifac),
            "qty_after_multipliers": _q4(_q_mult),
            "depth_visible": None if dep is None else str(dep),
            "depth_cap": None if _dep_cap is None else _q4(_dep_cap),
            "qty_after_depth": _q4(_q_depth),
            "qty_after_floor": str(_q_floor), "loss_room": str(room),
            "worst_before": _q4(w0), "worst_after": _q4(_w_after),
            "worst_if_fixed_filled": _q4(w1),
            "qty_after_loss_room": str(_q_room),
            "min_qty": str(min_qty), "min_qty_ok": _min_ok,
            "qty_pre_slots": str(tq)},
            binding=_binding(_stages))
        tpx = ask if side == C.UP else ONE - bid
        tfee = sp.taker_fee_rate * tpx * (ONE - tpx)
        tr.update(q=str(q.quantize(D("0.0001"))),
                  edge_per_ct=str(edge.quantize(D("0.0001"))),
                  hedge_per_ct=str(hedge.quantize(D("0.0001"))),
                  score_per_ct=str(score.quantize(D("0.0001"))),
                  qty=str(tq), time_factor=str(tfac.quantize(D("0.01"))),
                  inventory_factor=str(ifac.quantize(D("0.01"))),
                  taker_eval={"label": "EVALUATION_ONLY_NOT_SENT",
                              "px": str(tpx),
                              "ev_per_ct": str((q - tpx - tfee - sp.adverse_allowance)
                                               .quantize(D("0.0001")))})
        traces.append(tr)
        if tq > 0:
            sized.append((score * tq, tq, o, tr))
    sized.sort(key=lambda x: x[0], reverse=True)
    keep = sized[:slots]
    for _, _, _, tr in sized[slots:]:
        tr["why"] = "SLOT_COMPETITION"
        tr["qty"] = "0"
        tr["slot_result"] = "LOST"
        tr["binding"] = "slot_competition"
    for _, _, _, tr in keep:
        tr["slot_result"] = "KEPT"
    kept_ids = {id(o) for _, _, o, _ in keep}
    new_orders = []
    for o in res.get("orders") or []:
        if o.get("op") != "PLACE":
            new_orders.append(o)
        elif id(o) in kept_ids:
            tq = next(t for _, t, oo, _ in keep if oo is o)
            new_orders.append(dict(o, qty=tq))
    out = dict(res)
    out["orders"] = new_orders
    out["dynamic_sizing"] = {"on": True, "why": None, "slots_free": slots,
                             "orders": traces,
                             "fixed_counterfactual": fixed_counterfactual(res)}
    if not any(o.get("op") == "PLACE" for o in new_orders):
        out["why"] = "DYNAMIC_SIZING_ZERO:NO_POSITIVE_FEASIBLE_QTY"
    return out


def taker_config(params: Any) -> Dict[str, Any]:
    """The EXISTING taker completion config (L5_BTC5M_TAKER_COMPLETION_*,
    read through the executor's own clamped readers) plus the controller
    fee coefficient. Only consulted when the completion-only grant is on."""
    if not getattr(params, "taker_completion_only", False):
        return {}
    from src import l5_btc5m_execution as X
    return {"fee_coef": getattr(params, "taker_fee_coef", D("0.095")),
            "min_margin": X.taker_min_margin(),
            "max_usd": X.taker_completion_max_usd(),
            "slippage": D(X.taker_slippage_ticks()) * getattr(params, "tick", D("0.01")),
            "haircut": X.TAKER_DEPTH_HAIRCUT}


# ===================================================================
# CORRECTED SIZER (offline candidate; owner #251 19:07Z). Reached only
# with L5_BTC5M_DYNAMIC_SIZING=ON *and* L5_BTC5M_SIZING_MODEL=CORRECTED.
# Unset/CURRENT leaves `apply` (above) as the sizer, byte-identical.
# Nothing here is deployed or approved.
# ===================================================================
MODEL_ENV = "L5_BTC5M_SIZING_MODEL"
OPEN, EXTEND, COMPLETE = "OPEN", "EXTEND", "COMPLETE"


def model(env: Optional[Dict[str, str]] = None) -> str:
    """CURRENT (unset/empty/CURRENT), CORRECTED, or INVALID (fail closed)."""
    e = os.environ if env is None else env
    raw = (e.get(MODEL_ENV) or "").strip().upper()
    if raw in ("", "CURRENT"):
        return "CURRENT"
    return "CORRECTED" if raw == "CORRECTED" else "INVALID"


@dataclass(frozen=True)
class CorrectedParams:
    ref_edge: Decimal = D("0.05")          # marginal value at which the clip is used
    adverse_allowance: Decimal = D("0.02")  # charged ONCE per order
    uncertainty: Decimal = D("0.10")       # on the RESIDUAL branch only
    #: conservative P(the opposite leg completes at maker | this leg fills).
    #: Must come from settled/measured evidence; the default is a guess
    #: chosen low on purpose and is calibrated offline per run.
    p_complete: Decimal = D("0.30")
    #: required locked margin per pair for a COMPLETE (1 - basis - px)
    min_lock_margin: Decimal = D("0.00")
    depth_frac: Decimal = D("0.10")
    ramp_s: float = 60.0
    min_t_left_s: float = 10.0
    stale_s: float = 10.0
    max_live: int = 2
    max_mult: Decimal = D("2")
    inventory_k: Decimal = D("0.5")
    maker_fee_per_ct: Decimal = ZERO


def classify(side: str, inv: Dict[str, tuple], rest_fills: List[tuple]) -> tuple:
    """(kind, unmatched_other): COMPLETE when the OTHER side holds quantity
    this side (held + resting) does not yet match; OPEN when nothing is held
    on either side (resting legs of a straddle included); else EXTEND."""
    other = "DOWN" if side == "UP" else "UP"
    mine = inv[side][0] + sum((f[2] for f in rest_fills if f[0] == side), ZERO)
    unm = inv[other][0] - mine
    if unm > 0:
        return COMPLETE, unm
    flat = inv[side][0] == 0 and inv[other][0] == 0   # nothing HELD
    return (OPEN if flat else EXTEND), ZERO


def marginal_value(kind: str, *, q: Decimal, px: Decimal, other_px: Decimal,
                   basis_other: Optional[Decimal], cp: CorrectedParams) -> Dict[str, Decimal]:
    """Per-contract marginal settlement value of one add, net of costs.

    COMPLETE: the fill converts held residual into a locked pair; the value
    is the locked margin 1 - basis_other - px - fee - adverse. No
    uncertainty haircut (it reduces risk) and no separate hedge credit
    (that would count the same floor improvement twice).
    OPEN/EXTEND: pi * pair margin (completed later at the opposite side's
    current maker price, no price improvement assumed) + (1 - pi) *
    robust directional residual (q - px - uncertainty), minus fee and
    adverse once. Pairing is NOT assumed: pi is conservative."""
    fee = cp.maker_fee_per_ct
    if kind == COMPLETE:
        lock = ONE - (basis_other or ONE) - px - fee
        return {"lock_margin": lock, "value": lock - cp.adverse_allowance}
    unc = cp.uncertainty * D(str(float(q * (ONE - q)) ** 0.5))
    pair = ONE - px - other_px - 2 * fee
    resid = q - px - fee - unc
    v = cp.p_complete * pair + (ONE - cp.p_complete) * resid - cp.adverse_allowance
    return {"pair_margin": pair, "residual_edge": resid,
            "uncertainty_penalty": unc, "value": v}


def apply_corrected(res: Dict[str, Any], *, book: Any, t_in_window_s: Any,
                    inventory: Any, resting: Any, p_up: Any, p_age_s: Any = None,
                    loss_room_usd: Any = None, window_s: float = 300.0,
                    step: Decimal = D("0.01"), min_qty: Decimal = D("0.01"),
                    cp: CorrectedParams = CorrectedParams()) -> Dict[str, Any]:
    """Same contract as `apply`: never changes a price, never adds an order,
    maker-only (any crossing PLACE is dropped), every hard cap downstream
    unchanged; here: depth cap, loss room, min qty, time ramp, inventory
    factor and the live-order slots are all kept."""
    from src import l5_btc5m_controller as C
    places = [o for o in res.get("orders") or [] if o.get("op") == "PLACE"]
    if not places:
        return res
    p = _d(p_up)
    if p is None or not (ZERO < p < ONE):
        return _zero_all(res, "P_UNREADABLE")
    try:
        age = None if p_age_s is None else float(p_age_s)
    except (TypeError, ValueError):
        age = None
    if age is None or age > cp.stale_s:
        return _zero_all(res, "P_STALE")
    inv = C._read_inventory(inventory)                         # noqa: SLF001
    rest = C._read_resting(resting)                            # noqa: SLF001
    if inv is None or rest is None:
        return _zero_all(res, "STATE_UNREADABLE")
    room = _d(loss_room_usd)
    if room is None:
        return _zero_all(res, "LOSS_ROOM_UNREADABLE")
    try:
        t_left = float(window_s) - float(t_in_window_s)
    except (TypeError, ValueError):
        return _zero_all(res, "TIME_UNREADABLE")
    if t_left < cp.min_t_left_s:
        return _zero_all(res, "TOO_LATE")
    bk = book if isinstance(book, dict) else {}
    bid, ask = _d(bk.get("bid")), _d(bk.get("ask"))
    if bid is None or ask is None:
        return _zero_all(res, "BOOK_UNREADABLE")
    tfac = min(ONE, D(str(t_left / cp.ramp_s))) if cp.ramp_s > 0 else ONE
    cancelled = {o.get("id") for o in res.get("orders") or [] if o.get("op") == "CANCEL"}
    live_rest = [r for r in rest if r["id"] not in cancelled]
    rest_fills = [(r["side"], r["price"], r["qty"]) for r in live_rest]
    slots = max(0, int(cp.max_live) - len(live_rest))
    traces, sized = [], []
    for o in places:
        side, px, fixed = o["side"], _d(o["price"]), _d(o["qty"])
        tr = {"side": side, "price": str(px), "fixed_qty": str(fixed),
              "reason": o.get("reason"), "model": "CORRECTED"}
        if px is None or fixed is None or fixed <= 0:
            tr.update(qty="0", why="UNREADABLE")
            traces.append(tr)
            continue
        if o.get("post_only") is False:
            tr.update(qty="0", why="CROSSING_NOT_SIZED")    # maker-only
            traces.append(tr)
            continue
        other = C.DOWN if side == C.UP else C.UP
        q = p if side == C.UP else ONE - p
        other_px = (ONE - ask) if side == C.UP else bid       # opposite maker bid
        kind, unm = classify(side, inv, rest_fills)
        basis = (inv[other][1] / inv[other][0]) if inv[other][0] > 0 else None
        mv = marginal_value(kind, q=q, px=px, other_px=other_px,
                            basis_other=basis, cp=cp)
        v = mv["value"]
        if kind == COMPLETE:
            ok = mv["lock_margin"] >= cp.min_lock_margin and v > 0
            ratio = min(cp.max_mult, v / cp.ref_edge) if ok else ZERO
            ratio = max(ratio, ONE) if ok else ZERO   # a fee-safe lock keeps the clip
            tq = min(fixed * ratio, unm)              # never over-complete
            ifac = ONE
        else:
            ratio = max(ZERO, min(cp.max_mult, v / cp.ref_edge))
            same = inv[side][0] - inv[other][0] + sum(
                (f[2] for f in rest_fills if f[0] == side), ZERO)
            ifac = ONE / (ONE + cp.inventory_k * max(ZERO, same) / fixed)
            tq = fixed * ratio * ifac
        tq = tq * tfac
        q_mult = tq
        dep = _d(bk.get("bid_shares") if side == C.UP else bk.get("ask_shares"))
        dcap = cp.depth_frac * dep if dep is not None and dep > 0 else None
        if dcap is not None:
            tq = min(tq, dcap)
        q_depth = tq
        w0 = _worst(inv, rest_fills)
        tq = _floor(tq, step)
        q_floor = tq
        while tq > 0 and _worst(inv, rest_fills + [(side, px, tq)]) > room \
                and _worst(inv, rest_fills + [(side, px, tq)]) > w0:
            tq = _floor(tq - step, step)
        q_room = tq
        if tq < min_qty:
            tq = ZERO
        stages = [("fixed", fixed), ("value_ratio", fixed * ratio * ifac),
                  ("time_factor", q_mult), ("depth_cap", q_depth),
                  ("step_floor", q_floor), ("loss_room", q_room), ("min_qty", tq)]
        tr.update(kind=kind, qty=str(tq), binding=_binding(stages),
                  components={k: _q4(x) for k, x in mv.items()} | {
                      "q": _q4(q), "other_px": _q4(other_px),
                      "p_complete": _q4(cp.p_complete), "ratio": _q4(ratio),
                      "time_factor": _q4(tfac), "inventory_factor": _q4(ifac),
                      "unmatched_other": str(unm),
                      "depth_visible": None if dep is None else str(dep),
                      "depth_cap": None if dcap is None else _q4(dcap),
                      "qty_after_depth": _q4(q_depth), "qty_after_floor": str(q_floor),
                      "qty_after_loss_room": str(q_room), "loss_room": str(room),
                      "worst_before": _q4(w0)})
        traces.append(tr)
        if tq > 0:
            sized.append((v * tq, tq, o, tr))
    sized.sort(key=lambda x: x[0], reverse=True)
    keep = sized[:slots]
    for _, _, _, tr in sized[slots:]:
        tr.update(why="SLOT_COMPETITION", qty="0", slot_result="LOST",
                  binding="slot_competition")
    for _, _, _, tr in keep:
        tr["slot_result"] = "KEPT"
    new_orders = []
    for o in res.get("orders") or []:
        if o.get("op") != "PLACE":
            new_orders.append(o)
        else:
            hit = next((t for _, t, oo, _ in keep if oo is o), None)
            if hit is not None:
                new_orders.append(dict(o, qty=hit))
    out = dict(res)
    out["orders"] = new_orders
    out["dynamic_sizing"] = {"on": True, "model": "CORRECTED", "why": None,
                             "slots_free": slots, "orders": traces,
                             "fixed_counterfactual": fixed_counterfactual(res)}
    if not any(o.get("op") == "PLACE" for o in new_orders):
        out["why"] = "DYNAMIC_SIZING_ZERO:NO_POSITIVE_FEASIBLE_QTY"
    return out
