#!/usr/bin/env python3
"""Read-only per-step opportunity audit of live BTC5m windows.

For every L5_BTC5M_STEP of every window it reconstructs, from the lane's own
records only:
  * inventory (qty, cost per side) from the STEP `fills` lines,
  * the executable book (UP bid/ask and top-of-book shares; DOWN = 1 - UP),
  * the whole-position payoffs (payoff_if_up = qty_up - total cost, ...),
  * what the controller did per side (placed / refused + reason).

It then asks, at that exact state and book:
  LOCK  -- could buying the SHORT side (the worse outcome) at its actual
           ask, inside the actual depth (x 0.75 haircut), the $0.10 taker
           cap and the step's remaining room, have made the worst outcome
           >= 0 (locked)?  Evaluated at fee coefficient 0.11 (the executor's
           floor) and 0 (what the venue actually charged on every taker so
           far). The partial version reports the best worst-after reachable.
  QUOTE -- for each side, the share of the window it had no resting order
           and the controller's per-side reason.
For losing windows it adds the HINDSIGHT figure (labelled as such): the
settled result had the best ex-ante LOCK been taken at the earliest step it
existed. Hindsight is never a policy result.

Labels: everything here is a counterfactual on recorded books; nothing is
realized. Maker fills are NOT assumed (only taker-executable prices count).

Usage: l5_btc5m_opportunity_audit.py LOGS.jsonl [LOGS2.jsonl ...]
           --windows 1505z-1700z,1800z-1955z --date 2026-12-04 [--json out]
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from decimal import Decimal as D
from typing import Any, Dict, List, Optional, Tuple

ZERO, ONE = D(0), D(1)
TAKER_CAP = D("0.10")
HAIRCUT = D("0.75")
STEP_Q = D("0.01")
MRE = re.compile(r"cpc-btc-updown-5m-(\d{4}-\d{2}-\d{2})-(\d{4})z$")


def _d(x, default=None):
    try:
        return D(str(x))
    except Exception:
        return default


def fee(p: D, coef: D) -> D:
    return coef * p * (ONE - p)


def floor_q(x: D) -> D:
    if x <= 0:
        return ZERO
    return (x / STEP_Q).to_integral_value(rounding="ROUND_FLOOR") * STEP_Q


def payoffs(inv) -> Tuple[D, D]:
    c = inv["UP"][1] + inv["DOWN"][1]
    return inv["UP"][0] - c, inv["DOWN"][0] - c


def best_lock(inv, book, coef: D, room: Optional[D]) -> Dict[str, Any]:
    """Best worst-after from ONE taker buy of the short side, inside depth,
    the $0.10 taker cap and room. Returns the record (lock = worst >= 0)."""
    pu, pd = payoffs(inv)
    if pu == pd:
        return {"short": None}
    short = "UP" if pu < pd else "DOWN"
    if short == "UP":
        a, depth = book["ask"], book["ask_shares"]
    else:
        a, depth = ONE - book["bid"], book["bid_shares"]
    if a is None or depth is None or not (ZERO < a < ONE):
        return {"short": short, "why": "NO_BOOK"}
    f = fee(a, coef)
    k = a + f
    gap = abs(inv["UP"][0] - inv["DOWN"][0])
    lim = [gap, floor_q(depth * HAIRCUT), floor_q(TAKER_CAP / a)]
    if room is not None:
        lim.append(floor_q(room / a))
    x = floor_q(min(lim))
    ws, wo = (pu, pd) if short == "UP" else (pd, pu)
    before = min(pu, pd)
    if x <= 0:
        return {"short": short, "ask": str(a), "qty": "0", "worst_before":
                str(before), "worst_after": str(before), "lock": before >= 0,
                "limit": "ZERO_QTY"}
    after = min(ws + x * (ONE - k), wo - x * k)
    binding = ["gap", "depth", "taker_cap", "room"][lim.index(min(lim))]
    return {"short": short, "ask": str(a), "fee_pc": str(round(f, 6)),
            "qty": str(x), "gap": str(gap), "limit": binding,
            "worst_before": str(round(before, 6)),
            "worst_after": str(round(after, 6)),
            "lock": after >= 0, "improves": after > before,
            "pair_cost_vs_heavy_avg": None}


def load(paths: List[str]):
    steps: Dict[str, List[Dict[str, Any]]] = collections.defaultdict(list)
    reports: Dict[str, Dict[str, Any]] = {}
    settle: Dict[str, Dict[str, Any]] = {}
    seen = set()
    for path in paths:
        for line in open(path):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            m = r.get("message") or ""
            i = m.find("{")
            if i < 0:
                continue
            label = m[:i].strip()
            if label not in ("L5_BTC5M_STEP", "L5_BTC5M_SESSION_REPORT",
                             "L5_LIVE_SETTLED", "L5_BTC5M_MIDWINDOW_SETTLEMENT"):
                continue
            key = (label, r.get("timestamp"), m[:200])
            if key in seen:
                continue
            seen.add(key)
            try:
                b = json.loads(m[i:])
            except ValueError:
                continue
            if label == "L5_BTC5M_STEP":
                steps[b.get("market")].append(b)
            elif label == "L5_BTC5M_SESSION_REPORT":
                mk = b.get("market")
                if mk and (mk not in reports or (b.get("utc") or "") >=
                           (reports[mk].get("utc") or "")):
                    reports[mk] = b
            elif label == "L5_LIVE_SETTLED":
                settle.setdefault(b.get("market"), {}).update(
                    yes=_d(b.get("yes_value")), pnl=_d(b.get("settlement_pnl")))
            else:
                for s in (b.get("settlement") or {}).get("settled") or []:
                    settle.setdefault(s.get("market"), {})["mid_pnl"] = \
                        _d(s.get("settlement_pnl"))
    for k in steps:
        steps[k].sort(key=lambda b: b.get("utc") or "")
    return steps, reports, settle


def final_inventory(st):
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    seen = set()
    for b in st:
        for f in b.get("fills") or []:
            try:
                s, q, p, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            except Exception:
                continue
            if (oid, str(q), str(p)) in seen or s not in inv:
                continue
            seen.add((oid, str(q), str(p)))
            inv[s][0] += q
            inv[s][1] += q * p
    return inv


def infer_yes(st, pnl) -> Optional[D]:
    """Winner from the settled pnl when no LIVE_SETTLED yes_value was logged:
    the outcome whose whole-position payoff equals the settled pnl (fees 0).
    None when ambiguous (both equal) or neither matches within 1e-4."""
    if pnl is None:
        return None
    pu, pd = payoffs(final_inventory(st))
    mu, md = abs(pu - pnl) <= D("0.0001"), abs(pd - pnl) <= D("0.0001")
    if mu and not md:
        return ONE
    if md and not mu:
        return ZERO
    return None


def in_windows(mkt: str, spans, date: Optional[str] = None) -> bool:
    m = MRE.match(mkt or "")
    if not m or (date and m.group(1) != date):
        return False
    hhmm = m.group(2)
    return any(a <= hhmm <= b for a, b in spans)


def audit_window(mkt, st, rep, se, coefs) -> Dict[str, Any]:
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    seen_fill = set()
    first_lock = {str(c): None for c in coefs}
    best_any = {str(c): None for c in coefs}
    lock_steps = {str(c): 0 for c in coefs}
    lock_acted = {str(c): collections.Counter() for c in coefs}
    side_reason = {"UP": collections.Counter(), "DOWN": collections.Counter()}
    n_unl = 0
    for b in st:
        t = float(b.get("t_in_window_s") or 0)
        for f in b.get("fills") or []:
            try:
                s, q, p, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            except Exception:
                continue
            k = (oid, str(q), str(p))
            if k in seen_fill:
                continue
            seen_fill.add(k)
            if s in inv:
                inv[s][0] += q
                inv[s][1] += q * p
        dd = b.get("depth_at_decision") or {}
        book = {"bid": _d(b.get("bid")), "ask": _d(b.get("ask")),
                "bid_shares": _d(dd.get("bid_shares")),
                "ask_shares": _d(dd.get("ask_shares"))}
        room = _d((b.get("entry") or {}).get("room_usd"))
        sr = (b.get("sizing") or {}).get("side_refusals") or {}
        placed_sides = {p[0] for p in (b.get("placed") or []) if p}
        for s in ("UP", "DOWN"):
            if s in placed_sides:
                side_reason[s]["PLACED"] += 1
            else:
                side_reason[s][str(sr.get(s) or b.get("why") or "?")[:60]] += 1
        held = inv["UP"][0] > 0 or inv["DOWN"][0] > 0
        if not held or book["bid"] is None:
            continue
        n_unl += 1
        for c in coefs:
            r = best_lock(inv, book, c, room)
            if r.get("short") is None or "worst_after" not in r:
                continue
            key = str(c)
            if r["lock"] and D(r["worst_before"]) < 0:
                lock_steps[key] += 1
                act = "CROSSED" if b.get("why") == "STRADDLE_COMPLETING_CROSS" \
                    else ("REFUSED:" + ",".join(str(x) for x in b.get("refused") or [])
                          if b.get("refused") else "NO_TAKER_ATTEMPT:" + str(b.get("why")))
                lock_acted[key][act[:70]] += 1
                if first_lock[key] is None:
                    first_lock[key] = dict(r, t=t, utc=b.get("utc"),
                                           inv={s: [str(v[0]), str(v[1])] for s, v in inv.items()})
            if r.get("improves") and (best_any[key] is None or
                                      D(r["worst_after"]) > D(best_any[key]["worst_after"])):
                best_any[key] = dict(r, t=t)
    pnl = se.get("pnl") if se.get("pnl") is not None else se.get("mid_pnl")
    yes = se.get("yes")
    if yes is None:
        yes = infer_yes(st, pnl)
    out = {"window": mkt[-5:], "winner": None if yes is None else ("UP" if yes == 1 else "DOWN"),
           "settled": None if pnl is None else str(pnl),
           "final_inv": {s: [str(v[0]), str(round(v[1], 6))] for s, v in inv.items()},
           "steps_held": n_unl, "lock_steps": lock_steps,
           "lock_action": {k: dict(v) for k, v in lock_acted.items()},
           "first_lock": first_lock, "best_improvement": best_any,
           "side_reason": {s: dict(v.most_common(6)) for s, v in side_reason.items()}}
    # HINDSIGHT (lock-and-stop): had the first lock been taken
    hs = {}
    for c in coefs:
        fl = first_lock[str(c)]
        if fl is None or yes is None:
            continue
        q, a = D(fl["qty"]), D(fl["ask"])
        k_ = a + fee(a, c)
        #: lock-and-stop: the position AT the lock step plus the lock fill,
        #: no later fills (later fills were made under a different policy).
        inv2 = {s: [D(v[0]), D(v[1])] for s, v in fl["inv"].items()}
        inv2[fl["short"]][0] += q
        inv2[fl["short"]][1] += q * k_
        pu, pd = payoffs(inv2)
        hs[str(c)] = str(round(pu if yes == 1 else pd, 6))
    out["hindsight_settled_with_first_lock"] = hs
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--windows", required=True)
    ap.add_argument("--date")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    spans = []
    for part in a.windows.split(","):
        x, y = part.replace("z", "").split("-")
        spans.append((x, y))
    steps, reports, settle = load(a.logs)
    coefs = [D("0.11"), D("0")]
    res = [audit_window(m, steps[m], reports.get(m) or {}, settle.get(m) or {}, coefs)
           for m in sorted(steps) if in_windows(m, spans, a.date)]
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1, default=str)
    for r in res:
        fl = r["first_lock"]["0.11"]
        print(r["window"], r["winner"], r["settled"], "lock_steps", r["lock_steps"],
              "first@0.11", None if not fl else (round(fl["t"]), fl["short"], fl["ask"],
                                               fl["qty"], fl["worst_before"], fl["worst_after"]),
              "hs", r["hindsight_settled_with_first_lock"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
