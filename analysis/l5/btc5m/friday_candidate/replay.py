#!/usr/bin/env python3
"""Offline replay of the Friday reference decision steps (read-only).

Rebuilds, for each of the 866 logged STEP rows of campaign
btc5m-campaign-20261204-1505z, the inputs `l5_btc5m_controller.decide`
would have been handed -- book top, time in window, our inventory and our
resting orders -- from `friday_reference/data/{steps,orders,fills}.csv`,
and runs the controller on them with the Friday configuration.

WHAT IS RECONSTRUCTED AND WHAT IS NOT (be exact about this):
  * book: bid/ask as the lane logged them. NO displayed size was logged.
  * inventory: fills the lane had seen by that step (`step_seen_t_s`).
  * resting: our orders inserted before the step and not yet terminal.
    The order's `reason` and whether a cancel was already in flight were
    not logged; every post-only order is given reason STRADDLE_LEG and
    none is marked cancel-pending.
  * params: the 37-key EFFECTIVE_CONFIG of REFERENCE.md, the STEP-evidenced
    settings (dip 0.02, payoff + unified sizing, stop-adding-below-cost)
    and the taker settings quoted from prior reports (cap 0.10, margin
    0.01, slippage 1, fee floor 0.11), plus the behaviour-probe waiver and
    the completion-only taker grant.
So this is an APPROXIMATE replay: it is used (a) to prove that the
candidate with its new flags off returns exactly what commit 09db3e8f4
returns on these inputs, and (b) to say how often those inputs reproduce
the action Friday logged. It is not a claim that the inputs are exact.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import types
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(HERE, "..", "friday_reference", "data")

FRIDAY_ENV = {
    "L5_BTC5M_CONTROLLER": "ON",
    "L5_BTC5M_ENTRY_MODE": "STRADDLE",
    "L5_BTC5M_STRADDLE_PRICE": "0.08",
    "L5_BTC5M_CLIP_USD": "0.05",
    "L5_BTC5M_STRADDLE_REPEAT": "YES",
    "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "0.30",
    "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD": "0.10",
    "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD": "0.20",
    "L5_BTC5M_STRADDLE_BOOK_RELATIVE": "YES",
    "L5_BTC5M_STRADDLE_JOIN_TICKS": "0",
    "L5_BTC5M_STRADDLE_REQUOTE_TICKS": "2",
    "L5_BTC5M_STRADDLE_LEG_MAX_AGE_S": "240",
    "L5_BTC5M_STRADDLE_PAIR_CEILING": "0.99",
    "L5_BTC5M_COMPLETION_PAIR_COST": "0.90",
    "L5_BTC5M_STRADDLE_MAX_COMPLETED_PAIR_COST": "0.96",
    "L5_BTC5M_TAKER_COMPLETION": "YES",
    "L5_BTC5M_TAKER_COMPLETION_MAX_USD": "0.10",
    "L5_BTC5M_TAKER_MIN_MARGIN": "0.01",
    "L5_BTC5M_TAKER_SLIPPAGE_TICKS": "1",
    "L5_BTC5M_TAKER_FEE_COEF_FLOOR": "0.11",
    "L5_BTC5M_STRADDLE_PAYOFF_SIZING": "ON",
    "L5_BTC5M_STRADDLE_STOP_ADD_BELOW_COST": "ON",
    "L5_BTC5M_STRADDLE_UNIFIED_SIZING": "ON",
    "L5_BTC5M_STRADDLE_TRAJECTORY_DIP_USD": "0.02",
    "L5_ACCOUNT_MAX_EXPOSURE_USD": "10.00",
}
#: binding exposure per market on Friday (REFERENCE.md 2b)
CEILING = D("0.55")


def rows(name):
    with open(os.path.join(REF, name)) as fh:
        return list(csv.DictReader(fh))


def friday_params(C, X, **over):
    """Friday's effective controller parameters, through the executor's
    own env readers. `over` sets Params fields afterwards (the new flags)."""
    import src.l5_btc5m_execution as _x
    for k in [k for k in os.environ if k.startswith("L5_")]:
        del os.environ[k]
    os.environ.update(FRIDAY_ENV)
    for name in dir(_x):
        if name.endswith("_ENV") and isinstance(getattr(_x, name), str):
            pass
    fill = getattr(X, "STRADDLE_FILL_MODEL_ENV", None)
    if fill:
        os.environ[fill] = X.FILL_MODEL_TOKEN
    fake = types.SimpleNamespace(params=C.Params())
    p = X.Btc5mExecutor.effective_params(fake, CEILING)
    p = C.with_completion_taker(C.with_ev_waiver(p))
    if over:
        p = type(p)(**dict(vars(p), **over))
    return p


def step_inputs():
    """[(step_row, book, t, inventory, resting)] for all logged steps."""
    steps, orders, fills = rows("steps.csv"), rows("orders.csv"), \
        rows("fills.csv")
    seen = {f["order_id"]: f for f in fills}
    out = []
    for s in steps:
        w, t = s["window"], float(s["t_s"])
        inv = {"UP": {"qty": D(0), "cost": D(0)},
               "DOWN": {"qty": D(0), "cost": D(0)}}
        for f in fills:
            if f["window"] != w or not f["step_seen_t_s"]:
                continue
            if float(f["step_seen_t_s"]) <= t:
                q, px = D(f["qty"]), D(f["own_price"])
                inv[f["side"]]["qty"] += q
                inv[f["side"]]["cost"] += q * px
        rest = []
        for o in orders:
            if o["window"] != w or float(o["t_insert_s"]) >= t:
                continue
            if o["venue_state"] == "ORDER_STATE_REJECTED":
                continue
            if o["order_id"] in seen:
                st = seen[o["order_id"]]["step_seen_t_s"]
                if st and float(st) <= t:
                    continue
            elif float(o["t_last_s"]) < t:
                continue
            rest.append({"id": o["order_id"], "side": o["side"],
                         "price": D(o["limit_own"]), "qty": D(o["qty"]),
                         "age_s": t - float(o["t_insert_s"]),
                         "reason": ("STRADDLE_LEG" if o["post_only"] == "1"
                                    else "STRADDLE_COMPLETION")})
        book = {"bid": s["yes_bid"], "ask": s["yes_ask"], "age_s": 0.0}
        out.append((s, book, t, inv, rest))
    return out


def canon(x):
    if isinstance(x, D):
        return "D:" + format(x.normalize(), "f")
    if isinstance(x, dict):
        return {str(k): canon(v) for k, v in sorted(x.items(),
                                                     key=lambda kv: str(kv[0]))}
    if isinstance(x, (list, tuple)):
        return [canon(v) for v in x]
    if isinstance(x, float):
        return repr(x)
    return x


def digest(decision):
    return hashlib.sha256(json.dumps(canon(decision), sort_keys=True,
                                     default=str).encode()).hexdigest()


def placed_str(decision):
    return ";".join("%s@%s x%s" % (o["side"], format(o["price"], ".2f"),
                                   format(o["qty"], ".2f"))
                    for o in decision["orders"] if o.get("op") == "PLACE")


def logged_placed(s):
    return ";".join("%s@%s x%s" % (p.split("@")[0],
                                   format(D(p.split("@")[1].split("x")[0]),
                                          ".2f"),
                                   format(D(p.split("x")[1]), ".2f"))
                    for p in (s["placed"] or "").split(";") if p)


def run(C, X, **over):
    p = friday_params(C, X, **over)
    out = []
    for s, book, t, inv, rest in step_inputs():
        d = C.decide(book=book, t_in_window_s=t, inventory=inv,
                     resting=rest, params=p, p_up=(s["p_up"] or None),
                     p_source="MODEL" if s["p_up"] else None, p_age_s=0.0,
                     loss_room_usd=D("0.60"))
        out.append((s, d))
    return out


def main():
    import argparse
    import sys
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.join(HERE, "..", "..", "..",
                                                   ".."))
    ap.add_argument("--write-golden", action="store_true")
    a = ap.parse_args()
    sys.path.insert(0, os.path.abspath(a.root))
    from src import l5_btc5m_controller as C
    from src import l5_btc5m_execution as X
    res = run(C, X)
    n = len(res)
    same_action = sum(1 for s, d in res if d["action"] == s["action"])
    same_why = sum(1 for s, d in res if d["action"] == s["action"]
                   and d["why"] == s["why"])
    same_placed = sum(1 for s, d in res
                      if placed_str(d) == logged_placed(s))
    summary = {"steps": n, "same_action": same_action,
               "same_action_and_why": same_why, "same_placed": same_placed}
    print(json.dumps(summary))
    if a.write_golden:
        gold = {"source_commit": os.environ.get("GOLDEN_COMMIT", ""),
                "summary": summary,
                "digests": [digest(d) for _, d in res]}
        with open(os.path.join(HERE, "data", "golden_09db3e8f4.json"),
                  "w") as fh:
            json.dump(gold, fh, indent=0)


if __name__ == "__main__":
    main()
