"""BTC5m C7: initial acquisition + continuous replenishment, scored on PAIR ECONOMICS (pure; no I/O). DEFAULT OFF.

`L5_BTC5M_C7_PARAMS` unset/empty: `config()` returns None and the C6 engine never calls this module (byte-identical
behaviour). Unparseable or out-of-bounds params: INVALID, and the engine treats C7 as OFF (fail closed: no new
candidate source). Only used under L5_BTC5M_C6_INTEGRATED=ON.

DIAGNOSIS (why C6 `replenish: ON` produced zero incremental fills, E_D_rep == D on 24 windows): every non-BASE
engine candidate must pass `choose()`'s gate EV > ev_margin * q with
    EV = P_fill * q * (mid - adverse_haircut(0.02) - fill_adverse_ticks(1)*0.01 - bid - fee).
At the bid, mid - bid is half the spread (0.005-0.01 on a 1-2 tick book), so edge_if_filled is about -0.02 on
every step: the gate is a DIRECTIONAL-edge test and can never pass for a maker bid at the touch. In addition the
replenish proposer (`DI.propose`, speculative OFF) only admits RISK_REDUCING single-side buys, so on balanced
post-pair inventory every candidate is SPECULATIVE_OFF (and often RETENTION). The C6 break-even completion
candidate dies at the same EV gate. Measured in tests/test_l5_btc5m_c7.py::test_c6_replenish_gate_never_passes.

C7 values these actions by what they lock, never by a BTC direction forecast:

INITIAL ACQUISITION (`acq_complete`: "BE", default "OFF"): while the initial pair is incomplete (exactly one side
  has ever filled), the light side gets a post-only maker COMPLETE at
      px = min(floor_cent(1 - heavy_avg - fee - acq_margin), light_ask - 1 tick)
  for the whole gap, re-evaluated every step (no one-tick ladder), as src/l5_btc5m_be_completion.price.
  Evidence: c4 ONE_SIDED_7 (1335/1350/1400/1435: complement rested 0.07-0.11 below an executable break-even
  price). Value = locked pair profit of the gap (>= 0 by construction), so it is admitted without a directional
  edge; the executor's every limit/subset/reserve check still runs.
  `acq_first_leg_max` (shares, default None): caps the opening two-sided SET's per-leg size until a complement
  has filled (bounded first leg).

CONTINUOUS REPLENISHMENT (`replenish`: "PAIR", default "OFF"): only after the initial pair exists (both sides
  filled) and before `rep_cutoff_s`:
    balanced (|imbalance| < min_qty): a two-sided pair add, `rep_qty` at BOTH bids, iff
        bid_up + bid_down + 2*fee <= 1 - rep_margin   (fee-safe pair below $1)
      the two legs are ATOMIC: never placed as a lone leg (a lone leg is speculative);
    imbalanced: a light-side top-up for the gap (capped at rep_qty) at
        min(floor_cent(1 - heavy_avg - fee - rep_margin), light_ask - 1 tick).
  Value = locked pair profit if filled.
Every candidate still passes the engine's any-subset limits and retention (unchanged limits), and the executor's
post-only / cap / reservation / cancel-confirmed-before-replace checks. No taker path, no reward/rebate.
No accumulation rule is established by settled evidence; offline development only.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal as D, InvalidOperation

ENV = "L5_BTC5M_C7_PARAMS"
INVALID = "INVALID"
UP, DOWN, SIDES = "UP", "DOWN", ("UP", "DOWN")
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")
ACQ_SRC, REP_SRC = "C7_ACQ", "C7_REP"

DEFAULTS = {"acq_complete": "OFF", "acq_margin": D("0.00"), "acq_first_leg_max": None,
            "replenish": "OFF", "rep_margin": D("0.02"), "rep_qty": D("0.15"), "rep_cutoff_s": D("270")}
ENUMS = {"acq_complete": ("OFF", "BE"), "replenish": ("OFF", "PAIR")}
BOUNDS = {"acq_margin": (ZERO, D("0.10")), "acq_first_leg_max": (TICK, D("2")),
          "rep_margin": (ZERO, D("0.20")), "rep_qty": (TICK, D("0.5")), "rep_cutoff_s": (ZERO, D("295"))}


def config(env=None):
    """None (OFF), INVALID, or the params dict."""
    env = os.environ if env is None else env
    raw = (env.get(ENV) or "").strip()
    if not raw:
        return None
    out = dict(DEFAULTS)
    try:
        doc = json.loads(raw)
        if not isinstance(doc, dict):
            return INVALID
        for k, v in doc.items():
            if k not in DEFAULTS or isinstance(v, bool):
                return INVALID
            if k in ENUMS:
                if v not in ENUMS[k]:
                    return INVALID
                out[k] = v
                continue
            x = D(str(v))
            lo, hi = BOUNDS[k]
            if not x.is_finite() or not lo <= x <= hi:
                return INVALID
            out[k] = x
    except (ValueError, InvalidOperation, TypeError):
        return INVALID
    return out


def _d(x):
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def _floor_cent(x):
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def _q(x):
    return (x / TICK).to_integral_value(rounding="ROUND_FLOOR") * TICK


def quote(side, book):
    if not isinstance(book, dict):
        return None, None
    b, a = _d(book.get("bid")), _d(book.get("ask"))
    if b is None or a is None or not ZERO < b < a < ONE:
        return None, None
    return (b, a) if side == UP else (ONE - a, ONE - b)


def complete_price(light, book, heavy_avg, fee, margin):
    """min(floor_cent(1 - heavy_avg - fee - margin), light_ask - 1 tick); None if unpriceable / < 1 tick."""
    bid, ask = quote(light, book)
    if bid is None or heavy_avg is None:
        return None
    px = min(_floor_cent(ONE - heavy_avg - fee - margin), _floor_cent(ask - TICK))
    return px if TICK <= px < ask else None


def sides_ever_filled(fills):
    out = set()
    for f in fills or []:
        s = f.get("side") if isinstance(f, dict) else (f[0] if isinstance(f, (list, tuple)) and f else None)
        if s in SIDES:
            out.add(s)
    return out


def candidates(*, qty, cost, pending, fills, book, t_in_window_s, fee, c7, min_qty=D("0.01")):
    """(cands, trace). Each cand: {side, price, qty, kind, state, src, ev, atomic?}. ev = locked pair profit if
    every share of the candidate fills (>= 0 by construction; never a directional estimate)."""
    tr = {"c7": True}
    t = _d(t_in_window_s)
    if t is None or quote(UP, book)[0] is None:
        tr["why"] = "BOOK_OR_TIME_UNREADABLE"
        return [], tr
    fee = _d(fee) or ZERO
    q = {s: _d(qty.get(s)) or ZERO for s in SIDES}
    c = {s: _d(cost.get(s)) or ZERO for s in SIDES}
    pend = {s: sum((_d(p[1]) or ZERO) for p in (pending or []) if p[0] == s) for s in SIDES}
    ever = sides_ever_filled(fills) | {s for s in SIDES if q[s] > 0}
    out = []
    if len(ever) == 1:
        # ------------------------------------------------ INITIAL ACQUISITION: complete the first pair
        tr["stage"] = "ACQUISITION"
        if c7["acq_complete"] == "BE":
            h = next(iter(ever))
            lt = DOWN if h == UP else UP
            gap = _q(q[h] - q[lt] - pend[lt])
            avg = c[h] / q[h] if q[h] > 0 else None
            px = complete_price(lt, book, avg, fee, c7["acq_margin"])
            tr["acq"] = {"heavy": h, "gap": str(gap), "heavy_avg": None if avg is None else str(avg),
                         "price": None if px is None else str(px)}
            if px is not None and gap >= min_qty:
                out.append({"side": lt, "price": px, "qty": gap, "post_only": True, "kind": "COMPLEMENT",
                            "state": "C7_ACQ_COMPLETE", "phase": "C7", "class": ACQ_SRC, "src": ACQ_SRC,
                            "ev": gap * (ONE - avg - px - fee)})
    elif len(ever) == 2:
        # ------------------------------------------------ CONTINUOUS REPLENISHMENT (after the initial pair)
        tr["stage"] = "REPLENISHMENT"
        if c7["replenish"] == "PAIR" and t < c7["rep_cutoff_s"]:
            Q = {s: q[s] + pend[s] for s in SIDES}
            imb = Q[UP] - Q[DOWN]
            rq = c7["rep_qty"]
            if abs(imb) < min_qty:
                b = {s: quote(s, book)[0] for s in SIDES}
                pair = b[UP] + b[DOWN] + 2 * fee
                tr["rep"] = {"mode": "PAIR_ADD", "pair_cost": str(pair), "max": str(ONE - c7["rep_margin"])}
                if pair <= ONE - c7["rep_margin"]:
                    for s in SIDES:
                        out.append({"side": s, "price": b[s], "qty": rq, "post_only": True,
                                    "kind": "C7_REPLENISH_PAIR", "state": "C7_REPLENISH", "phase": "C7",
                                    "class": REP_SRC, "src": REP_SRC, "atomic": True,
                                    "ev": rq * (ONE - pair) / 2})
            else:
                h = UP if imb > 0 else DOWN
                lt = DOWN if h == UP else UP
                gap = _q(min(abs(imb), rq))
                avg = c[h] / q[h] if q[h] > 0 else None
                px = complete_price(lt, book, avg, fee, c7["rep_margin"])
                tr["rep"] = {"mode": "TOP_UP", "light": lt, "gap": str(gap),
                             "price": None if px is None else str(px)}
                if px is not None and gap >= min_qty:
                    out.append({"side": lt, "price": px, "qty": gap, "post_only": True, "kind": "COMPLEMENT",
                                "state": "C7_REPLENISH_TOPUP", "phase": "C7", "class": REP_SRC, "src": REP_SRC,
                                "ev": gap * (ONE - avg - px - fee)})
    else:
        tr["stage"] = "FLAT"
    tr["n"] = len(out)
    return out, tr


def cap_opening(orders, fills, c7):
    """bounded first leg: while flat (no fill yet), cap every opening leg's qty at acq_first_leg_max."""
    m = c7.get("acq_first_leg_max") if c7 else None
    if m is None or fills:
        return orders
    return [dict(o, qty=min(o["qty"], m)) for o in orders]
