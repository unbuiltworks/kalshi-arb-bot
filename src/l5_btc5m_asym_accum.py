"""CONTROLLED ASYMMETRIC ACCUMULATION for the Win-Win seed cheap ladder (offline candidate, 2026-12-20).

DEFAULT OFF. Only the exact value ``L5_BTC5M_ASYM_ACCUM=ON`` enables it; unset/empty/OFF is off and the
cheap ladder returns exactly what it did before (one environment read, nothing else). Any other value is
INVALID: the ladder's result is returned unchanged with a trace saying so (fail closed = no growth).

What it does (and only this): after the existing cheap ladder (``l5_btc5m_winwin_seed._cheap_ladder_base``)
has built its rung set and that set has passed the caller's whole-set check ``fits`` (exposure cap,
any-subset window-loss / unmatched / per-side limits, reserve / dynamic-inventory set check, extend profit
guard), it may GROW the quantity of the ladder's TOP rung (the rung nearest the touch) on the cheap side,
up to ``max_mult`` x the rung quantity the ladder chose. It never adds an order, never changes a side or a
price, never shrinks anything, never makes an order a taker and never touches a cancel. The grown set must
pass the SAME ``fits`` call, so every existing limit (unmatched_usd, window_loss_usd, side_usd, cumulative /
campaign caps, live-order bound) still binds; this layer can only be more conservative than those limits.

The admission rule is the Win-Win payoff vector, net of all-in cost (price + fee per contract), with NO
predictive edge (no probability is read; ``p_edge_validated`` is untouched) and NO reward or rebate credit:

  floor(q) = worst settlement outcome with the rung filled at q, every other outstanding order reserved at
             its worst (``wpr_worst``);
  best(q)  = best settlement outcome with the rung filled at q and every outstanding order filled;
  q0       = the ladder's own quantity (the baseline, already admitted by the existing controller).

  A larger q is admitted when, in addition to ``fits``:
    (a) FLOOR_IMPROVED : floor(q) >= floor(q0)                 (e.g. a complement on the light side); or
    (b) FLOOR_IN_BUDGET: floor(q) >= floor(q0) - floor_budget_usd and best(q) > best(q0)
        and floor(q) >= -min(window_loss_usd, unmatched_usd)   (heavier side, bounded floor give-up);
  and the asymmetry ratio (heavier side / lighter side, filled + outstanding, after the add) stays
  <= max_ratio, and the window's heavy-side reversal count is <= max_reversals.

The largest q on the 0.01 grid meeting all of that is chosen; if none above q0 qualifies the set is
returned unchanged. Every evaluation writes a trace (``asym``) with the reversal counter, asymmetry ratio,
floor and best before/after, the sizing decision and its reason; the runner copies it to the STEP line.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

FLAG_ENV = "L5_BTC5M_ASYM_ACCUM"
PARAMS_ENV = "L5_BTC5M_ASYM_ACCUM_PARAMS"
D = Decimal
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")
UP, DOWN = "UP", "DOWN"
INVALID = "INVALID"

#: defaults and hard bounds; a parameter outside its bound makes the whole config INVALID (no growth)
DEFAULTS = {"max_mult": D("2"), "max_ratio": D("3"), "floor_budget_usd": D("0.05"), "max_reversals": D("3"),
            "window_floor_budget_usd": D("0.05")}
BOUNDS = {"max_mult": (ONE, D("3")), "max_ratio": (ONE, D("4")), "floor_budget_usd": (ZERO, D("0.20")),
          "max_reversals": (ZERO, D("10")), "window_floor_budget_usd": (ZERO, D("0.20"))}

#: per-window heavy-side tracking (flat inventory = new window)
#: plus the cumulative floor given up by FLOOR_IN_BUDGET growth in the current market (reset per market only)
STATE: Dict[str, Any] = {"heavy": None, "reversals": 0, "market": None, "floor_spent": ZERO}


def mode(env: Optional[Dict[str, str]] = None) -> str:
    e = os.environ if env is None else env
    raw = (e.get(FLAG_ENV) or "").strip().upper()
    if raw in ("", "OFF"):
        return "OFF"
    return "ON" if raw == "ON" else INVALID


def params(env: Optional[Dict[str, str]] = None):
    e = os.environ if env is None else env
    raw = (e.get(PARAMS_ENV) or "").strip()
    out = dict(DEFAULTS)
    #: the cumulative per-window cap defaults to the per-evaluation budget when not given explicitly
    if not raw:
        return out
    try:
        js = json.loads(raw)
        if not isinstance(js, dict) or set(js) - set(DEFAULTS):
            return INVALID
        for k, v in js.items():
            if isinstance(v, bool):
                return INVALID
            x = D(str(v))
            lo, hi = BOUNDS[k]
            if not x.is_finite() or not lo <= x <= hi:
                return INVALID
            out[k] = x
        if "window_floor_budget_usd" not in js:
            out["window_floor_budget_usd"] = out["floor_budget_usd"]
    except (ValueError, InvalidOperation, TypeError):
        return INVALID
    return out


def reset() -> None:
    STATE.update(heavy=None, reversals=0, market=None, floor_spent=ZERO)


def note_market(market: Any) -> Decimal:
    """New market => fresh window (heavy side, reversals and floor spent all reset). Returns floor spent."""
    if market != STATE.get("market"):
        reset()
        STATE["market"] = market
    spent = STATE["floor_spent"]
    if not isinstance(spent, Decimal) or not spent.is_finite() or spent < ZERO:
        raise ValueError("floor_spent corrupt")                   # caller fails closed (no growth)
    return spent


def note_heavy(tot: Dict[str, Decimal]) -> int:
    """Heavy-side flips of (filled + outstanding) quantity; flat resets the window counter."""
    if tot[UP] == ZERO and tot[DOWN] == ZERO:
        #: flat: the reversal counter restarts; the per-market floor spent does NOT (only a new market resets it)
        STATE.update(heavy=None, reversals=0)
        return 0
    if tot[UP] != tot[DOWN]:
        h = UP if tot[UP] > tot[DOWN] else DOWN
        if STATE["heavy"] is not None and h != STATE["heavy"]:
            STATE["reversals"] += 1
        STATE["heavy"] = h
    return STATE["reversals"]


def _q4(x: Any) -> Optional[str]:
    try:
        return str(D(str(x)).quantize(D("0.0001")))
    except Exception:                                          # noqa: BLE001
        return None


def _tot(qty, pending) -> Dict[str, Decimal]:
    t = {UP: qty[UP], DOWN: qty[DOWN]}
    for s, q, _, _ in pending:
        if s in t:
            t[s] += q
    return t


def ratio(tot: Dict[str, Decimal]) -> Optional[Decimal]:
    lo, hi = min(tot[UP], tot[DOWN]), max(tot[UP], tot[DOWN])
    return None if lo <= ZERO else hi / lo


def _vector(WW, qty, cost, others, side, px, q, fee):
    """(floor, best) with the target rung FILLED at q, all-in (price + fee/ct)."""
    q1 = dict(qty, **{side: qty[side] + q})
    c1 = dict(cost, **{side: cost[side] + q * (px + fee)})
    fl = WW.wpr_worst(q1, c1, others)
    best = max(WW.all_fill(q1, c1, others).values())
    return fl, best


def extend(out: List[Dict[str, Any]], *, qty, cost, pending, fee, fits, limits=None,
           env: Optional[Dict[str, str]] = None, market: Any = None) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """(orders, trace). `out` is the ladder's admitted set; `pending` every outstanding order NOT of this
    mode [(side, q_left, px, fee_total)]. Returns `out` itself whenever nothing is grown."""
    from src import l5_btc5m_winwin_seed as WW
    tr: Dict[str, Any] = {"on": True, "label": "MODELED sizing decision; not a fill"}
    prm = params(env)
    pend = [tuple(x) for x in (pending or [])]
    allp = pend + [(o["side"], o["qty"], o["price"], o["qty"] * fee) for o in out]
    tot = _tot(qty, allp)
    spent = note_market(market)
    tr["reversals"] = note_heavy(tot)
    r0 = ratio(tot)
    tr["asym_ratio_before"] = _q4(r0)
    if prm == INVALID:
        tr["why"] = "PARAMS_INVALID_NO_GROWTH"
        return out, tr
    tr["params"] = {k: str(v) for k, v in prm.items()}
    wcap = prm["window_floor_budget_usd"]
    room = wcap - spent
    tr.update(window_floor_spent=_q4(spent), window_floor_budget=_q4(wcap))
    if tr["reversals"] > int(prm["max_reversals"]):
        tr["why"] = "REVERSAL_BOUND"
        return out, tr
    #: a rung re-quoted at an already RESTING price is never grown (that would cancel/replace it and lose
    #: its queue position); only a newly placed level is a candidate
    rungs = [i for i, o in enumerate(out) if o.get("kind") == "LADDER_RUNG" and o.get("margin") != "RESTING"]
    if not rungs:
        tr["why"] = "NO_NEW_RUNG"
        return out, tr
    i = max(rungs, key=lambda j: out[j]["price"])
    tgt = out[i]
    side, px, q0 = tgt["side"], tgt["price"], tgt["qty"]
    others = [a for j, a in enumerate(allp) if j != len(pend) + i]
    f0, b0 = _vector(WW, qty, cost, others, side, px, q0, fee)
    lim = WW.bound_limits(limits)
    loss_cap = min(lim["window_loss_usd"], lim["unmatched_usd"])
    tr.update(side=side, price=str(px), qty_base=str(q0), floor_before=_q4(f0), best_before=_q4(b0),
              loss_cap=_q4(loss_cap))
    hi = int((q0 * prm["max_mult"]) / TICK)
    last_why = "NO_LARGER_QTY"
    for k in range(hi, int(q0 / TICK), -1):
        q = TICK * k
        t1 = dict(tot, **{side: tot[side] + (q - q0)})
        r1 = ratio(t1)
        if r1 is None or r1 > prm["max_ratio"]:
            last_why = "ASYM_RATIO_BOUND"
            continue
        f1, b1 = _vector(WW, qty, cost, others, side, px, q, fee)
        if f1 >= f0:
            rule = "FLOOR_IMPROVED"
        elif f1 >= f0 - prm["floor_budget_usd"] and b1 > b0 and f1 >= -loss_cap:
            #: cumulative per-window cap on floor given up by asym growth
            if room <= ZERO:
                last_why = "WINDOW_FLOOR_BUDGET_SPENT"
                continue
            if (f0 - f1) > room:
                last_why = "WINDOW_FLOOR_BUDGET_EXCEEDED"
                continue
            rule = "FLOOR_IN_BUDGET_BEST_IMPROVED"
        else:
            last_why = "FLOOR_BUDGET_EXCEEDED"
            continue
        cand = list(out)
        cand[i] = dict(tgt, qty=q, asym=rule)
        if not fits(cand):
            last_why = "DOES_NOT_FIT_LIMITS"
            continue
        if rule == "FLOOR_IN_BUDGET_BEST_IMPROVED":
            STATE["floor_spent"] = spent + (f0 - f1)
        tr["window_floor_spent_after"] = _q4(STATE["floor_spent"])
        tr.update(why=rule, decision="GROW", qty=str(q), floor_after=_q4(f1), best_after=_q4(b1),
                  asym_ratio_after=_q4(r1))
        return cand, tr
    tr.update(why=last_why, decision="KEEP", qty=str(q0), floor_after=_q4(f0), best_after=_q4(b0),
              asym_ratio_after=_q4(r0))
    return out, tr
