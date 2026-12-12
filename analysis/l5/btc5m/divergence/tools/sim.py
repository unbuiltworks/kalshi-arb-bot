"""Divergence-accumulation tape simulator (OFFLINE, MODELLED; no orders, no network).

Input: cache of public Polymarket-international BTC5m trade tapes (1 s timestamps) and the
official gamma outcome per window (built by build_cache.py from the session's ext_raw/aux pages,
sha256 in analysis/l5/btc5m/bosona/RAW_MANIFEST_EXTENDED.json).  There are NO order books in this
input: "price now" is the last public trade of that token.

Fill model (pre-declared, the cef0ab41 rule carried to trade prints):
  * a resting maker BUY at px on token X becomes active `lat` seconds after the decision;
  * it fills ONLY from prints on token X strictly THROUGH it (print price <= px - 0.01): a touch
    never fills;
  * each through-print fills at most `qshare` x its size (queue/competition share), so fills
    are partial and accumulate across prints;
  * a cancel takes effect `lat` seconds after it is decided (fills can race it);
  * fill price = our limit (maker, fee 0; no rebate or reward is added).
Taker comparison (replay-only): buys at last print + 1 tick, fee = coef*q*p*(1-p), coef 0.07
(sensitivity 0.11), capped by the size printed in that second.
One outstanding order at a time (the live one-order rule).
Everything here is SIMULATED.  Nothing is a fill, a settlement on our account or realized P&L.
"""
from __future__ import annotations

import math
from collections import defaultdict

TICK = 0.01
OPP = {"U": "D", "D": "U"}


def bucket(trades):
    sec = defaultdict(list)
    for t, tok, px, sz, _side in trades:
        sec[t].append((tok, px, sz))
    return sec


class Book:
    def __init__(s):
        s.last = {"U": None, "D": None}


def run(win, pol, idx, lat=2, qshare=0.5, taker_coef=0.07):
    """Simulate one window. Returns dict of results."""
    sec = win.get("_sec") or bucket(win["trades"])
    win["_sec"] = sec
    last = {"U": None, "D": None}
    q = {"U": 0.0, "D": 0.0}
    c = {"U": 0.0, "D": 0.0}
    fees = 0.0
    order = None          # dict tok, px, rem, active_t, cancel_t, kind
    open_side = None
    open_t = pol.get("open_t", 5)
    open_wait = pol.get("open_wait", 60)
    q0 = pol.get("q0", 10.0)
    levels = pol.get("levels", [0.80])        # combined pair-cost targets, highest first
    weights = pol.get("weights", [1.0] * len(levels))
    adapt_t = pol.get("adapt_t")              # None = never adapt
    adapt_cap = pol.get("adapt_cap", 0.96)
    adapt_ex = pol.get("adapt_exposure", 0.0)  # adapt only if unmatched $ >= this
    taker = pol.get("taker", False)
    repeat = pol.get("repeat", False)
    last_add = pol.get("last_add", 285)
    events = []
    pair_fills = []
    cycle = 0
    target_c = None       # remaining complement shares wanted this cycle
    rung = 0
    taken = False

    def unm():
        h = "U" if q["U"] >= q["D"] else "D"
        return h, q[h] - q[OPP[h]]

    def avg(s):
        return c[s] / q[s] if q[s] > 0 else None

    for t in range(0, 300):
        # 1. fills from prints in this second
        for tok, px, sz in sec.get(t, ()):
            if order and tok == order["tok"] and t >= order["active_t"] \
                    and (order["cancel_t"] is None or t < order["cancel_t"]) \
                    and px <= order["px"] - TICK + 1e-9 and order["rem"] > 1e-9:
                f = min(order["rem"], qshare * sz)
                order["rem"] -= f
                q[tok] += f
                c[tok] += f * order["px"]
                events.append((t, order["kind"], tok, order["px"], f))
            last[tok] = px
        if order and (order["rem"] <= 1e-9 or (order["cancel_t"] is not None and t >= order["cancel_t"])):
            order = None
        if last["U"] is None or last["D"] is None:
            continue
        # 2. decide (only when no order outstanding or to cancel)
        h, u = unm()
        if open_side is None:
            if t < open_t or t > open_t + open_wait or order:
                if order and order["kind"] == "OPEN" and t >= order["t0"] + open_wait and order["cancel_t"] is None:
                    order["cancel_t"] = t + lat
                continue
            rule = pol.get("side", "alt")
            if rule == "alt":
                s = "U" if idx % 2 == 0 else "D"
            elif rule == "cheap":
                s = "U" if last["U"] <= last["D"] else "D"
            else:
                s = "U" if last["U"] > last["D"] else "D"
            px = round(last[s] - pol.get("open_off", 0) * TICK, 2)
            lo, hi = pol.get("open_band", (0.05, 0.95))
            if not lo <= px <= hi:
                continue
            order = dict(tok=s, px=px, rem=q0, active_t=t + lat, cancel_t=None, kind="OPEN", t0=t)
            open_side = s
            continue
        if order and order["kind"] == "OPEN":
            if q[open_side] > 0 and order["cancel_t"] is None and pol.get("cancel_open_on_fill", False):
                order["cancel_t"] = t + lat
            if t >= order["t0"] + open_wait and order["cancel_t"] is None:
                order["cancel_t"] = t + lat
            continue
        if q[open_side] <= 0:
            continue            # open never filled -> flat window
        ho = open_side
        lo_s = OPP[ho]
        gap = q[ho] - q[lo_s]
        if gap <= 1e-6:
            # matched cycle complete
            if repeat and t < pol.get("repeat_until", 200) and order is None:
                pass  # simple variant: repeat not used in pre-registered grid
            continue
        a = avg(ho)
        late = adapt_t is not None and t >= adapt_t and gap * a >= adapt_ex
        if late and taker and not taken:
            px = round(min(0.99, last[lo_s] + TICK), 2)
            if px + a <= adapt_cap + 1e-9:
                avail = sum(sz for tk, p_, sz in sec.get(t, ()) if tk == lo_s) or 0.0
                f = min(gap, avail if avail > 0 else 0.0)
                if f > 0:
                    fee = taker_coef * f * px * (1 - px)
                    q[lo_s] += f; c[lo_s] += f * px; fees += fee
                    events.append((t, "TAKER", lo_s, px, f))
                    if order:
                        order["cancel_t"] = t + lat
                    continue
        if late and not taker:
            want = round(min(last[lo_s], adapt_cap - a), 2)
            kind = "ADAPT"
        else:
            if t > last_add:
                if order and order["cancel_t"] is None:
                    order["cancel_t"] = t + lat
                continue
            # highest rung not yet satisfied, by cumulative weight
            tot_w = sum(weights)
            filled = q[lo_s]
            cum = 0.0
            want = None
            for L, w in zip(levels, weights):
                cum += w / tot_w * q[ho] * pol.get("comp_mult", 1.0)
                if filled + 1e-6 < cum:
                    want = round(min(L - a, last[lo_s]), 2)
                    need = cum - filled
                    break
            kind = "LADDER"
            if want is None:
                continue
            if pol.get("floor_protect", True):
                # payoff-vector floor: never let an add take the worst outcome below
                # min(current floor, 0) -- an established lock is kept.
                f0 = min(q["U"] - c["U"] - c["D"], q["D"] - c["U"] - c["D"])
                nq = dict(q); nq[lo_s] += need
                f1 = min(nq["U"] - c["U"] - c["D"] - need * want, nq["D"] - c["U"] - c["D"] - need * want)
                if f1 < min(f0, 0.0) - 1e-9:
                    need = max(0.0, need - (min(f0, 0.0) - f1) / max(want, TICK))
                    if need <= 1e-6:
                        continue
        if want is None or want < TICK:
            continue
        if order:
            if abs(order["px"] - want) > 1e-9 and order["cancel_t"] is None:
                order["cancel_t"] = t + lat
            continue
        sz = gap if kind == "ADAPT" else need
        order = dict(tok=lo_s, px=want, rem=sz, active_t=t + lat, cancel_t=None, kind=kind, t0=t)
    w = win["win"]
    pay = q[w]
    cost = c["U"] + c["D"] + fees
    m = min(q["U"], q["D"])
    out = dict(net=pay - cost, cost=cost, fees=fees, qU=q["U"], qD=q["D"], matched=m,
               opened=q["U"] + q["D"] > 0, events=events)
    if m > 0:
        out["pair_cost"] = c["U"] / q["U"] + c["D"] / q["D"]
    if open_side and q[open_side] > 0:
        res = q[open_side] - q[OPP[open_side]]
        out["open_px"] = c[open_side] / q[open_side]
        out["unmatched_qty"] = max(0.0, res)
        # FIFO-style split: matched leg value and residual leg value
        pc = out.get("pair_cost")
        out["matched_pnl"] = m * (1 - pc) if pc is not None else 0.0
        out["residual_pnl"] = out["net"] + fees - out["matched_pnl"]
        out["open_side_won"] = open_side == w
    return out
