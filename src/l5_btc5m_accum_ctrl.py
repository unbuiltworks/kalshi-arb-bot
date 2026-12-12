"""BTC5m reward-aware ACCUMULATION CONTROLLER layer (owner #251, 2026-12-11).

DEFAULT OFF.  `L5_BTC5M_ACCUM_CTRL=ON` enables it; params in
`L5_BTC5M_ACCUM_CTRL_PARAMS` ("k=v,..." any subset of DEFAULTS; unparsable or
out of BOUNDS -> the layer is OFF, fail closed).  Unset/OFF: the executor
does not import this module and every decision is byte-identical.

NO NETWORK, NO SUBMISSION.  A pure function over the decision the existing
controller (+ opp sizing, adaptive completion, maker_exec) already built,
applied in the executor just before the exact-id cancel / place stage, so
every downstream guard (post-only re-check, live-order limit, window order
cap, exposure/room ceilings, account caps, authorization claim, watchdog,
reconciliation, preflight, headroom gate) runs unchanged on its output.

Objective (MODELLED; labels only, never realized P&L).  For a maker BUY of
`qty` of side s at `px`, with fair probability f_s (mean of p_up model and
book mid; book mid alone when p_up is unreadable):

    score = p_fill(px) * [ qty*(f_s - px - adverse)
                           + lam      * dF_completable
                           + kappa(t) * dF_actual ]

  F_actual       worst settlement outcome of the whole inventory (min side
                 qty - total cost);
  F_completable  the same after completing every unmatched contract at the
                 other side's current maker bid (what the inventory is worth
                 as a hedgeable book NOW);
  kappa(t)       kappa0 * (elapsed fraction of the window): time-to-close
                 aware -- late in the window the unhedged floor dominates.

Capabilities:
 1. QUOTE REFRESH.  A resting maker BUY of ours whose touch moved or whose
    age >= max_age_s is re-quoted toward argmax score over the post-only
    price grid, when the gain >= min_gain, within max_reprices per side per
    window and min_reprice_s between reprices.  Exact-id CANCEL now; every
    PLACE on that side is withheld while the cancel is in flight; the
    replacement is sent on a LATER step only once the id is gone from the
    resting list (terminal), at a freshly recomputed price and size.
 2. REPLENISHMENT.  With inventory held (never from flat: openings stay
    with the controller), a side with no resting/queued/pending order gets
    an add when its best score > min_score per contract -- the falling side
    included whenever its completion is reachable (dF_completable >= 0).
    COMPLETION is priced off the MARGINAL cost: the heavy side's unmatched
    lots cheapest-first, each completed only while lot_px + px <= pair cap
    (1 - min_lock, from straddle_max_completed_pair_cost when set), so
    individually hedgeable lots complete even when the blended average
    would not.  Lots unreadable -> blended average (existing basis).
    Per-lot pricing applies only with lot_completion=1 (default 0: the
    window-average basis; offline evaluation only, see LOT_VS_AVG.md).
 3. DYNAMIC SIZING.  qty = base * clamp(score_per_ct / ref_edge, min_mult,
    max_mult), capped by depth_frac * visible touch depth, then reduced by
    qty_step until EVERY cap holds with all resting and queued orders:
    max_exposure_usd, straddle_max_side_usd, straddle_max_unmatched_usd,
    straddle_max_window_loss_usd (worst case over every fill subset), and
    the loss room (worst-case increase).  Enlargement requires the
    unmatched and window-loss caps configured (> 0), else max 1x.
    Controller orders are never dropped and never enlarged past caps; an
    add that cannot fit at min_qty is not sent.
 4. RESIDUAL POLICY.  With unmatched inventory: WORK_COMPLETION when the
    best completion score > hold_margin, else HOLD (asymmetric inventory
    kept when its own EV r*(f_heavy - marginal basis) is positive, logged
    HOLD_POSITIVE_EV, else HOLD_NO_EXECUTABLE_COMPLETION).  Loss room is
    reserved for every outstanding order (worst case over all subsets).

`state` is the executor's per-process memo (reprice counts, pending
replacements, last touch per order).  It is keyed by market and reset on a
new window; losing it (restart) only reverts to placing what the
controller decides.  No order id ever enters the trace.
"""
from __future__ import annotations

import os
from decimal import Decimal, ROUND_FLOOR
from typing import Any, Dict, List, Optional, Tuple

ENV = "L5_BTC5M_ACCUM_CTRL"
PARAMS_ENV = "L5_BTC5M_ACCUM_CTRL_PARAMS"
D = Decimal
ZERO, ONE = D("0"), D("1")
TICK = D("0.01")
PX_MIN, PX_MAX = D("0.01"), D("0.99")
WINDOW_S = D("300")
UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
REASONS = ("STRADDLE_LEG", "ACCUMULATE_EXTEND", "STRADDLE_COMPLETION")
LEG, COMPLETION = "STRADDLE_LEG", "STRADDLE_COMPLETION"

DEFAULTS: Dict[str, Decimal] = {
    "adverse": D("0.037"),     # lone maker markout at fill (measured)
    "p_touch": D("0.59"),      # maker completion fill rate (measured)
    "p_inside": D("0.75"),     # one tick inside the spread (assumed)
    "decay": D("0.6"),         # per tick below the touch (assumed)
    "lam": D("1.0"), "kappa0": D("0.5"),
    "ref_edge": D("0.02"), "min_mult": D("0.5"), "max_mult": D("3"),
    "depth_frac": D("0.10"), "min_score": D("0.002"), "min_gain": D("0.002"),
    "hold_margin": D("0"), "max_reprices": D("6"), "min_reprice_s": D("5"),
    "max_age_s": D("20"), "max_adds": D("8"), "min_t_left_s": D("20"),
    "search_ticks": D("6"), "max_book_age_s": D("10"),
    # OFFLINE-EVALUATION FLAGS, both OFF by default (owner #251, 2026-12-11):
    # lot_completion=1  price COMPLETION per unmatched lot against the pair
    #                   cap; 0 (default) -> window-average (blended) basis;
    # open_from_flat=1  the layer may place ONE small maker OPEN from flat
    #                   (best-scoring side, clip-sized, same caps); 0
    #                   (default) -> openings stay with the controller.
    "lot_completion": D("0"), "open_from_flat": D("0"),
    # OFFLINE ABLATION SWITCHES (owner #251, 2026-12-12), default 1 = the
    # behaviour above unchanged; 0 disables one component:
    # refresh=0     no cancel/requote and no repricing of controller orders;
    # replenish=0   no layer-originated adds (extension or completion);
    # dynsize=0     sizes stay at the controller / clip / residual quantity.
    "refresh": D("1"), "replenish": D("1"), "dynsize": D("1"),
    # CANDIDATE (default OFF): inventory-aware RESIDUAL BUDGET with
    # side-specific replenishment.  resid_budget > 0 (USD) bounds the
    # prospective unmatched cost (C._prospective_unmatched_usd, every
    # resting and queued order counted) of any order that would ADD to the
    # heavy side or open a new imbalance, by
    #     budget(t) = resid_budget * max(resid_taper, t_left / 300).
    # The light (completing) side is never limited by it; heavy-side
    # layer adds are sent only within it; a controller order is shrunk to
    # fit (never below min_qty, never dropped, never enlarged).  It sits
    # inside straddle_max_unmatched_usd and every other cap.
    "resid_budget": D("0"), "resid_taper": D("0.25"),
}
BOUNDS: Dict[str, Tuple[Decimal, Decimal]] = {
    "adverse": (ZERO, D("0.2")), "p_touch": (D("0.01"), ONE),
    "p_inside": (D("0.01"), ONE), "decay": (D("0.01"), ONE),
    "lam": (ZERO, D("5")), "kappa0": (ZERO, D("5")),
    "ref_edge": (D("0.001"), D("0.5")), "min_mult": (D("0.1"), ONE),
    "max_mult": (ONE, D("5")), "depth_frac": (D("0.01"), ONE),
    "min_score": (ZERO, D("0.5")), "min_gain": (ZERO, D("0.5")),
    "hold_margin": (D("-0.5"), D("0.5")), "max_reprices": (ZERO, D("50")),
    "min_reprice_s": (ZERO, D("300")), "max_age_s": (ONE, D("300")),
    "max_adds": (ZERO, D("50")), "min_t_left_s": (ZERO, D("300")),
    "search_ticks": (ONE, D("30")), "max_book_age_s": (ONE, D("120")),
    "lot_completion": (ZERO, ONE), "open_from_flat": (ZERO, ONE),
    "refresh": (ZERO, ONE), "replenish": (ZERO, ONE), "dynsize": (ZERO, ONE),
    "resid_budget": (ZERO, D("0.40")), "resid_taper": (ZERO, ONE),
}


def _d(x: Any) -> Optional[Decimal]:
    try:
        v = None if x is None or isinstance(x, bool) else D(str(x))
    except Exception:                                          # noqa: BLE001
        return None
    return v if v is not None and v.is_finite() else None


def _q(x: Optional[Decimal]) -> Optional[str]:
    return None if x is None else str(x.quantize(D("0.0001")))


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


def enabled(env: Optional[Dict[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (e.get(ENV) or "").strip().upper() not in ("", "OFF")


# ---------------------------------------------------------------- economics
def other(s: str) -> str:
    return DOWN if s == UP else UP


def side_book(side: str, bid: Decimal, ask: Decimal) -> Tuple[Decimal, Decimal]:
    """(own bid, own ask) from the UP-leg book."""
    return (bid, ask) if side == UP else (ONE - ask, ONE - bid)


def fair(side: str, p_up: Optional[Decimal], bid: Decimal, ask: Decimal) -> Decimal:
    mid = (bid + ask) / 2
    f_up = mid if p_up is None or not ZERO < p_up < ONE else (mid + p_up) / 2
    return f_up if side == UP else ONE - f_up


def fill_prob(px: Decimal, sbid: Decimal, sask: Decimal,
              cfg: Dict[str, Decimal]) -> Decimal:
    """MODELLED maker fill probability of a post-only bid at px."""
    if px >= sask:
        return ZERO
    if px > sbid:
        return cfg["p_inside"]
    ticks = int(((sbid - px) / TICK).to_integral_value())
    return cfg["p_touch"] * cfg["decay"] ** ticks


def floor_actual(inv: Dict[str, tuple]) -> Decimal:
    return min(inv[UP][0], inv[DOWN][0]) - inv[UP][1] - inv[DOWN][1]


def floor_completable(inv: Dict[str, tuple], obid: Dict[str, Decimal]) -> Decimal:
    qu, qd = inv[UP][0], inv[DOWN][0]
    cost = inv[UP][1] + inv[DOWN][1]
    if qu > qd:
        return qu - cost - (qu - qd) * obid[DOWN]
    return qd - cost - (qd - qu) * obid[UP]


def _add(inv, side, px, qty):
    out = dict(inv)
    q, c = inv[side]
    out[side] = (q + qty, c + px * qty)
    return out


def score(side: str, px: Decimal, qty: Decimal, *, inv, bid, ask, p_up,
          t_in: Optional[Decimal], cfg) -> Decimal:
    sbid, sask = side_book(side, bid, ask)
    ob = {s: side_book(s, bid, ask)[0] for s in SIDES}
    after = _add(inv, side, px, qty)
    late = ZERO if t_in is None else max(ZERO, min(ONE, t_in / WINDOW_S))
    ev = qty * (fair(side, p_up, bid, ask) - px - cfg["adverse"])
    dfc = floor_completable(after, ob) - floor_completable(inv, ob)
    dfa = floor_actual(after) - floor_actual(inv)
    return fill_prob(px, sbid, sask, cfg) * (
        ev + cfg["lam"] * dfc + cfg["kappa0"] * late * dfa)


def unmatched_lots(raw_inv: Any, inv, heavy: str) -> Optional[List[Tuple[Decimal, Decimal]]]:
    """Heavy side's unmatched contracts as [(qty, unit px)] cheapest first,
    or None when lots are absent/inconsistent.  Matched contracts are taken
    from the DEAREST lots, so what remains unmatched is the cheapest."""
    try:
        lots = [(_d(q), _d(c)) for q, c in (raw_inv.get(heavy) or {}).get("lots")]
    except Exception:                                          # noqa: BLE001
        return None
    if not lots or any(q is None or c is None or q <= 0 or c < 0 for q, c in lots):
        return None
    if sum(q for q, _ in lots) != inv[heavy][0]:
        return None
    units = sorted(((q, c / q) for q, c in lots), key=lambda x: x[1])
    skip = inv[other(heavy)][0]
    out: List[Tuple[Decimal, Decimal]] = []
    for q, u in reversed(units):                 # dearest absorbed by matches
        take = min(q, skip)
        skip -= take
        if q - take > 0:
            out.append((q - take, u))
    return sorted(out, key=lambda x: x[1])


def completion_plan(raw_inv, inv, light: str, px: Decimal, pair_cap: Decimal,
                    fee: Decimal, use_lots: bool = True
                    ) -> Tuple[Decimal, str, Optional[Decimal]]:
    """(completable qty at px, basis kind, marginal basis) using MARGINAL
    lots; blended average when lots are unreadable."""
    heavy = other(light)
    unm = inv[heavy][0] - inv[light][0]
    if unm <= 0:
        return ZERO, "NONE", None
    lots = unmatched_lots(raw_inv, inv, heavy) if use_lots else None
    if lots is None:
        avg = inv[heavy][1] / inv[heavy][0]
        return (unm if avg + px + fee <= pair_cap else ZERO), "BLENDED", avg
    q = sum((lq for lq, lu in lots if lu + px + fee <= pair_cap), ZERO)
    return q, "MARGINAL_LOTS", lots[0][1]


# ---------------------------------------------------------------- caps
def _floor_step(x: Decimal, step: Decimal) -> Decimal:
    return (x / step).to_integral_value(rounding=ROUND_FLOOR) * step


def fit_caps(side, px, qty, *, inv, base: List[tuple], room, params,
             C, w_ref: Optional[Decimal] = None, max_orders: int = 12) -> Tuple[Optional[Decimal], Optional[str]]:
    """Largest x <= qty (qty_step grid, >= min_qty) for which every cap holds
    with `base` (resting incl. cancel-pending, plus queued) outstanding, or
    (None, binding cap)."""
    step = _d(getattr(params, "qty_step", None)) or _d(getattr(params, "min_qty", None)) or TICK
    mn = _d(getattr(params, "min_qty", None)) or TICK
    cap = _d(getattr(params, "max_exposure_usd", None))
    side_cap = _d(getattr(params, "straddle_max_side_usd", ZERO)) or ZERO
    um_cap = _d(getattr(params, "straddle_max_unmatched_usd", ZERO)) or ZERO
    wl_cap = _d(getattr(params, "straddle_max_window_loss_usd", ZERO)) or ZERO
    if len(base) + 1 > max_orders:
        return None, "too_many_orders"
    if room is None or room < 0:
        return None, "loss_room_unreadable"
    rest_d = [{"side": s, "price": p, "qty": q} for s, p, q in base]
    #: loss room is reserved against the worst case of what was ALREADY
    #: outstanding (resting), so several orders queued this step share it
    w0 = C.worst_case_loss_usd(inv, base) if w_ref is None else w_ref

    def why(x):
        tot = inv[UP][1] + inv[DOWN][1] + sum((p * q for _, p, q in base), ZERO) + px * x
        if cap is None or tot > cap:
            return "max_exposure"
        if side_cap > 0 and inv[side][1] + sum((p * q for s, p, q in base if s == side),
                                               ZERO) + px * x > side_cap:
            return "side_cap"
        if um_cap > 0 and C._prospective_unmatched_usd(side, px, x, inv, rest_d) > um_cap:  # noqa: SLF001
            return "unmatched_cap"
        w1 = C.worst_case_loss_usd(inv, base + [(side, px, x)])
        if wl_cap > 0 and w1 > wl_cap and w1 > w0:
            return "window_loss_cap"
        if w1 - w0 > room:
            return "loss_room"
        return None
    x = _floor_step(qty, step)
    last = None
    while x >= mn:
        last = why(x)
        if last is None:
            return x, None
        x -= step
    return None, last


def resid_budget_usd(t_in: Decimal, cfg) -> Optional[Decimal]:
    """Residual budget at t_in (None = candidate OFF)."""
    b = cfg.get("resid_budget", ZERO)
    if b <= 0:
        return None
    left = max(ZERO, min(ONE, (WINDOW_S - t_in) / WINDOW_S))
    return b * max(cfg.get("resid_taper", ZERO), left)


def adds_residual(side: str, inv) -> bool:
    """True when a fill on `side` would increase (or open) the imbalance."""
    return inv[side][0] >= inv[other(side)][0]


def fit_budget(side, px, qty, *, inv, base, budget, C, mn) -> Decimal:
    """Largest x <= qty (step mn) whose prospective unmatched cost with
    `base` outstanding stays within budget; mn when nothing fits."""
    rd = [{"side": s, "price": p, "qty": q} for s, p, q in base]
    x = _floor_step(qty, mn)
    while x > mn and C._prospective_unmatched_usd(side, px, x, inv, rd) > budget:  # noqa: SLF001
        x -= mn
    return max(x, mn)


# ---------------------------------------------------------------- pricing
def best_price(side, qty, *, inv, raw_inv, bid, ask, p_up, t_in, cfg,
               pair_cap, fee, completing: bool, use_lots: bool = True):
    """argmax score over the post-only grid (own ask - tick down
    search_ticks below the touch).  Completion prices are bounded by the
    marginal-lot pair cap.  Returns (px, score, qty_completable|None)."""
    sbid, sask = side_book(side, bid, ask)
    hi = min(PX_MAX, sask - TICK)
    lo = max(PX_MIN, sbid - TICK * cfg["search_ticks"])
    best = None
    px = hi
    while px >= lo:
        q = qty
        cq = None
        if completing:
            cq, _, _ = completion_plan(raw_inv, inv, side, px, pair_cap, fee,
                                       use_lots=use_lots)
            q = min(qty, cq)
        if q > 0:
            sc = score(side, px, q, inv=inv, bid=bid, ask=ask, p_up=p_up,
                       t_in=t_in, cfg=cfg)
            if best is None or sc > best[1]:
                best = (px, sc, cq)
        px -= TICK
    return best


def size_mult(sc: Decimal, qty: Decimal, cfg) -> Decimal:
    per = sc / qty if qty > 0 else ZERO
    return max(cfg["min_mult"], min(cfg["max_mult"], per / cfg["ref_edge"]))


def _depth(side, bk) -> Optional[Decimal]:
    return _d(bk.get("bid_shares") if side == UP else bk.get("ask_shares"))


def _fmt(raw: Any, new: Decimal) -> Any:
    return str(new) if isinstance(raw, str) else float(new) \
        if isinstance(raw, float) else new


# ---------------------------------------------------------------- apply
def apply(decision: Dict[str, Any], *, market: str, book: Any, inventory: Any,
          resting: Any, p_up: Any, loss_room_usd: Any, params: Any,
          t_in_window_s: Any, state: Dict[str, Any],
          window_sent: Optional[int] = None, window_cap: Optional[int] = None,
          max_live: Optional[int] = None,
          env: Optional[Dict[str, str]] = None
          ) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """(decision, trace).  OFF -> the same decision object and None.  Any
    unreadable/stale input -> the decision unchanged plus a trace."""
    if not enabled(env):
        return decision, None
    cfg = config(env)
    tr: Dict[str, Any] = {"on": True, "label": "MODELLED fill-adjusted EV; not a fill",
                          "orders": [], "reprice": [], "adds": [], "residual": None}
    if cfg is None:
        tr["why"] = "PARAMS_INVALID_UNCHANGED"
        return decision, tr
    from src import l5_btc5m_controller as C
    bk = book if isinstance(book, dict) else {}
    bid, ask = _d(bk.get("bid")), _d(bk.get("ask"))
    inv = C._read_inventory(inventory)                         # noqa: SLF001
    rest = C._read_resting(resting)                            # noqa: SLF001
    room = _d(loss_room_usd)
    t_in = _d(t_in_window_s)
    pu = _d(p_up)
    age = _d(bk.get("age_s"))
    if None in (bid, ask, inv, rest, room, t_in) or not (ZERO < bid < ask < ONE):
        tr["why"] = "STATE_UNREADABLE_UNCHANGED"
        return decision, tr
    if age is not None and age > cfg["max_book_age_s"]:
        tr["why"] = "BOOK_STALE_UNCHANGED"
        return decision, tr
    try:
        return _apply(decision, tr, cfg=cfg, C=C, market=market, bk=bk,
                      bid=bid, ask=ask, inv=inv, raw_inv=inventory, rest=rest,
                      room=room, t_in=t_in, pu=pu, params=params, state=state,
                      window_sent=window_sent, window_cap=window_cap,
                      max_live=max_live)
    except Exception as exc:                                   # noqa: BLE001
        tr["why"] = "ACCUM_CTRL_ERROR_UNCHANGED:%s" % type(exc).__name__
        return decision, tr


def _apply(decision, tr, *, cfg, C, market, bk, bid, ask, inv, raw_inv, rest,
           room, t_in, pu, params, state, window_sent, window_cap, max_live):
    st = state.setdefault(market, {"count": {UP: 0, DOWN: 0}, "last_t": {},
                                   "pending": {}, "touch": {}, "adds": 0})
    for k in list(state):
        if k != market:
            del state[k]
    fee = _d(getattr(params, "completion_fee_per_share", ZERO)) or ZERO
    pcc = _d(getattr(params, "straddle_max_completed_pair_cost", ZERO)) or ZERO
    pair_cap = pcc if ZERO < pcc < ONE else D("0.96")
    ul = cfg["lot_completion"] == ONE
    ofl = cfg["open_from_flat"] == ONE
    tr.update(pair_cap=str(pair_cap), t_in=_q(t_in),
              completion_basis="LOTS" if ul else "BLENDED")
    orders = list(decision.get("orders") or [])
    live_ids = {r["id"] for r in rest}
    cancelled = {o.get("id") for o in orders if isinstance(o, dict) and o.get("op") == "CANCEL"}
    hold, replace = set(), {}
    for side, pend in list(st["pending"].items()):
        if pend["id"] in live_ids:
            hold.add(side)
        else:
            replace[side] = pend
            del st["pending"][side]
    touch = {s: side_book(s, bid, ask) for s in SIDES}

    def role(side):
        if inv[UP][0] == 0 and inv[DOWN][0] == 0:
            return "OPEN"
        return "COMPLETE" if inv[side][0] < inv[other(side)][0] else "EXTEND"

    # ---- 1. quote refresh
    new_cancels = []
    do_refresh = cfg["refresh"] == ONE
    do_repl = cfg["replenish"] == ONE
    do_size = cfg["dynsize"] == ONE
    budget = resid_budget_usd(t_in, cfg)
    if budget is not None:
        tr["resid_budget"] = _q(budget)
    for r in (rest if do_refresh else []):
        side, rid = r["side"], r["id"]
        prev = st["touch"].get(rid)
        st["touch"][rid] = touch[side]
        if rid in cancelled or r.get("cancel_pending") or side in hold \
                or r.get("reason") not in REASONS:
            continue
        moved = prev is not None and prev != touch[side]
        aged = D(str(r["age_s"])) >= cfg["max_age_s"]
        if not (moved or aged):
            continue
        rl = role(side)
        rec = {"side": side, "role": rl, "px": str(r["price"]),
               "qty": str(r["qty"]), "moved": moved, "aged": aged}
        if st["count"][side] >= int(cfg["max_reprices"]):
            tr["reprice"].append(dict(rec, act="REPRICE_BUDGET_SPENT"))
            continue
        lt = st["last_t"].get(side)
        if lt is not None and t_in - lt < cfg["min_reprice_s"]:
            tr["reprice"].append(dict(rec, act="REPRICE_RATE_BOUND"))
            continue
        cur = score(side, r["price"], r["qty"], inv=inv, bid=bid, ask=ask,
                    p_up=pu, t_in=t_in, cfg=cfg)
        bp = best_price(side, r["qty"], inv=inv, raw_inv=raw_inv, bid=bid,
                        ask=ask, p_up=pu, t_in=t_in, cfg=cfg,
                        pair_cap=pair_cap, fee=fee, completing=rl == "COMPLETE", use_lots=ul)
        if bp is None or bp[0] == r["price"] or bp[1] - cur < cfg["min_gain"]:
            tr["reprice"].append(dict(rec, act="KEEP", score=_q(cur)))
            continue
        new_cancels.append({"op": "CANCEL", "id": rid})
        cancelled.add(rid)
        hold.add(side)
        st["count"][side] += 1
        st["last_t"][side] = t_in
        st["pending"][side] = {"id": rid, "reason": r.get("reason"),
                               "qty": str(r["qty"])}
        tr["reprice"].append(dict(rec, act="CANCEL_FOR_REQUOTE", target=str(bp[0]),
                                  score=_q(cur), target_score=_q(bp[1])))
    for rid in list(st["touch"]):
        if rid not in live_ids:
            del st["touch"][rid]

    base_rest = [(r["side"], r["price"], r["qty"]) for r in rest]
    w_ref = C.worst_case_loss_usd(inv, base_rest) if len(base_rest) <= 12 else None
    queued: List[tuple] = []
    out: List[Any] = []

    # ---- 2/3. controller PLACEs: reprice + size; never dropped
    for o in orders:
        if not isinstance(o, dict) or o.get("op") != "PLACE":
            out.append(o)
            continue
        side, px, q0 = o.get("side"), _d(o.get("price")), _d(o.get("qty"))
        if side not in SIDES or px is None or q0 is None or q0 <= 0:
            out.append(o)
            continue
        rl = role(side)
        rec = {"side": side, "role": rl, "reason": o.get("reason"),
               "px": str(px), "qty": str(q0)}
        if side in hold:
            tr["orders"].append(dict(rec, act="WITHHELD_CANCEL_IN_FLIGHT"))
            continue
        if o.get("post_only") is not True or o.get("intent", "BUY") != "BUY":
            out.append(o)
            queued.append((side, px, q0))
            tr["orders"].append(dict(rec, act="UNTOUCHED_NOT_MAKER_BUY"))
            continue
        replace.pop(side, None)
        bp = best_price(side, q0, inv=inv, raw_inv=raw_inv, bid=bid, ask=ask,
                        p_up=pu, t_in=t_in, cfg=cfg, pair_cap=pair_cap,
                        fee=fee, completing=rl == "COMPLETE", use_lots=ul)
        cur = score(side, px, q0, inv=inv, bid=bid, ask=ask, p_up=pu,
                    t_in=t_in, cfg=cfg)
        npx, sc = px, cur
        if do_refresh and bp is not None and bp[1] - cur >= cfg["min_gain"]:
            npx, sc = bp[0], bp[1]
        mult = size_mult(sc, q0, cfg) if do_size else ONE
        tgt = q0 * mult
        dep = _depth(side, bk)
        if dep is not None and dep > 0 and mult > ONE:
            tgt = max(q0, min(tgt, cfg["depth_frac"] * dep))
        if rl == "COMPLETE":
            cq, kind, mb = completion_plan(raw_inv, inv, side, npx, pair_cap, fee,
                                           use_lots=ul)
            rec.update(basis_kind=kind, marginal_basis=_q(mb), completable=str(cq))
            if cq > 0:
                tgt = min(tgt, cq)
        um = _d(getattr(params, "straddle_max_unmatched_usd", ZERO)) or ZERO
        wl = _d(getattr(params, "straddle_max_window_loss_usd", ZERO)) or ZERO
        if (um <= 0 or wl <= 0) and tgt > q0:
            tgt = q0
        if budget is not None and adds_residual(side, inv):
            mnq = _d(getattr(params, "min_qty", None)) or TICK
            tgt = min(tgt, fit_budget(side, npx, min(tgt, q0), inv=inv,
                                      base=base_rest + queued, budget=budget,
                                      C=C, mn=mnq))
            rec["budget"] = _q(budget)
        x, why = fit_caps(side, npx, tgt, inv=inv, base=base_rest + queued,
                          room=room, params=params, C=C, w_ref=w_ref)
        if x is None:
            # nothing fits at the new price/size: the controller's own order
            # goes on unchanged (downstream guards decide)
            out.append(o)
            queued.append((side, px, q0))
            tr["orders"].append(dict(rec, act="UNCHANGED_NO_FIT", binding=why,
                                     score=_q(cur)))
            continue
        no = dict(o, price=_fmt(o.get("price"), npx), qty=_fmt(o.get("qty"), x))
        out.append(no if (npx != px or x != q0) else o)
        queued.append((side, npx, x))
        tr["orders"].append(dict(rec, act="REQUOTED" if npx != px else "SIZED",
                                 new_px=str(npx), new_qty=str(x),
                                 mult=_q(mult), score=_q(sc), binding=why))

    # ---- 4. residual policy + replenishment / replacement
    heavy = UP if inv[UP][0] > inv[DOWN][0] else (DOWN if inv[DOWN][0] > inv[UP][0] else None)
    if heavy is not None:
        light = other(heavy)
        r_q = inv[heavy][0] - inv[light][0]
        lots = unmatched_lots(raw_inv, inv, heavy) if ul else None
        mb = lots[0][1] if lots else inv[heavy][1] / inv[heavy][0]
        hold_ev = r_q * (fair(heavy, pu, bid, ask) - mb)
        bpc = best_price(light, r_q, inv=inv, raw_inv=raw_inv, bid=bid, ask=ask,
                         p_up=pu, t_in=t_in, cfg=cfg, pair_cap=pair_cap,
                         fee=fee, completing=True, use_lots=ul)
        if bpc is not None and bpc[1] > cfg["hold_margin"]:
            pol = "WORK_COMPLETION"
        elif hold_ev > 0:
            pol = "HOLD_POSITIVE_EV"
        else:
            pol = "HOLD_NO_EXECUTABLE_COMPLETION"
        tr["residual"] = {"heavy": heavy, "unmatched": str(r_q),
                          "marginal_basis": _q(mb), "hold_ev": _q(hold_ev),
                          "completion_px": None if bpc is None else str(bpc[0]),
                          "completion_score": None if bpc is None else _q(bpc[1]),
                          "policy": pol}
    t_left = WINDOW_S - t_in
    n_live = len(rest) - len(new_cancels)
    sides_busy = {s for s, _, _ in base_rest} | {s for s, _, _ in queued} | hold
    sent = (window_sent or 0) + sum(1 for o in out if isinstance(o, dict) and o.get("op") == "PLACE")
    open_side = None
    if ofl and inv[UP][0] == 0 and inv[DOWN][0] == 0 and not sides_busy \
            and not replace and st.get("opens", 0) < 1:
        clip0 = _d(getattr(params, "clip_usd", None)) or D("0.10")
        cands = []
        for s_ in SIDES:
            q_ = _floor_step(clip0 / max(touch[s_][0], TICK), TICK)
            b_ = best_price(s_, q_, inv=inv, raw_inv=raw_inv, bid=bid, ask=ask,
                            p_up=pu, t_in=t_in, cfg=cfg, pair_cap=pair_cap,
                            fee=fee, completing=False) if q_ > 0 else None
            if b_ is not None:
                cands.append((b_[1], s_))
        if cands:
            open_side = max(cands)[1]
    for side in SIDES:
        rl = role(side)
        if rl == "OPEN" and side not in replace and side != open_side:
            continue                              # openings stay with the controller
        why = None
        if not do_repl and side not in replace:
            why = "REPLENISH_OFF"
        elif side in sides_busy:
            why = "SIDE_BUSY"
        elif max_live is not None and n_live + sum(
                1 for o in out if isinstance(o, dict) and o.get("op") == "PLACE") >= max_live:
            why = "MAX_LIVE"
        elif window_cap is not None and sent >= window_cap and rl != "COMPLETE":
            why = "WINDOW_ORDER_CAP"
        elif side not in replace and rl != "COMPLETE" and st["adds"] >= int(cfg["max_adds"]):
            why = "ADD_BUDGET_SPENT"
        elif t_left < cfg["min_t_left_s"] and rl != "COMPLETE":
            why = "TOO_LATE"
        elif rl == "COMPLETE" and (tr["residual"] or {}).get("policy") != "WORK_COMPLETION" \
                and side not in replace:
            why = "RESIDUAL_HOLD"
        if why:
            if side in replace:
                tr["adds"].append({"side": side, "role": rl, "act": "REPLACEMENT_SKIPPED", "why": why})
            continue
        clip = _d(getattr(params, "clip_usd", None)) or D("0.10")
        sbid, _ = touch[side]
        if rl == "COMPLETE":
            q0 = inv[other(side)][0] - inv[side][0]
        elif side in replace:
            q0 = _d(replace[side]["qty"]) or TICK
        else:
            q0 = _floor_step(clip / max(sbid, TICK), TICK)
        if q0 <= 0:
            continue
        bp = best_price(side, q0, inv=inv, raw_inv=raw_inv, bid=bid, ask=ask,
                        p_up=pu, t_in=t_in, cfg=cfg, pair_cap=pair_cap,
                        fee=fee, completing=rl == "COMPLETE", use_lots=ul)
        rec = {"side": side, "role": rl, "replacement": side in replace}
        if bp is None or (bp[1] / q0 <= cfg["min_score"] and side not in replace):
            tr["adds"].append(dict(rec, act="NO_POSITIVE_SCORE",
                                   score=None if bp is None else _q(bp[1])))
            continue
        if bp[1] <= 0 and side in replace:
            tr["adds"].append(dict(rec, act="REPLACEMENT_DROPPED_NEG_SCORE", score=_q(bp[1])))
            continue
        npx, sc, cq = bp
        tgt = q0 * (size_mult(sc, q0, cfg) if do_size else ONE)
        if rl == "COMPLETE":
            tgt = min(tgt, cq or ZERO) if cq else ZERO
        dep = _depth(side, bk)
        if dep is not None and dep > 0:
            tgt = min(tgt, max(q0 if rl == "COMPLETE" else ZERO, cfg["depth_frac"] * dep))
        um = _d(getattr(params, "straddle_max_unmatched_usd", ZERO)) or ZERO
        wl = _d(getattr(params, "straddle_max_window_loss_usd", ZERO)) or ZERO
        if (um <= 0 or wl <= 0) and rl != "COMPLETE":
            tr["adds"].append(dict(rec, act="CAPS_NOT_CONFIGURED"))
            continue
        x, bwhy = fit_caps(side, npx, tgt, inv=inv, base=base_rest + queued,
                           room=room, params=params, C=C, w_ref=w_ref)
        if x is None:
            tr["adds"].append(dict(rec, act="NO_FIT", binding=bwhy, px=str(npx)))
            continue
        if budget is not None and rl != "COMPLETE" and adds_residual(side, inv):
            rd = [{"side": s, "price": p, "qty": q} for s, p, q in base_rest + queued]
            mnq = _d(getattr(params, "min_qty", None)) or TICK
            x = fit_budget(side, npx, x, inv=inv, base=base_rest + queued,
                           budget=budget, C=C, mn=mnq)
            if C._prospective_unmatched_usd(side, npx, x, inv, rd) > budget:  # noqa: SLF001
                tr["adds"].append(dict(rec, act="RESID_BUDGET", budget=_q(budget)))
                continue
        reason = (replace[side]["reason"] if side in replace
                  else COMPLETION if rl == "COMPLETE" else LEG)
        out.append({"op": "PLACE", "side": side, "price": npx, "qty": x,
                    "post_only": True, "intent": "BUY", "reason": reason,
                    "slot": 0})
        queued.append((side, npx, x))
        sides_busy.add(side)
        if side not in replace and rl != "COMPLETE":
            st["adds"] += 1
        if rl == "OPEN" and side not in replace:
            st["opens"] = st.get("opens", 0) + 1
        tr["adds"].append(dict(rec, act="REPLACE" if side in replace else "ADD",
                               px=str(npx), qty=str(x), score=_q(sc), binding=bwhy))
    res = dict(decision)
    res["orders"] = new_cancels + out
    return res, tr
