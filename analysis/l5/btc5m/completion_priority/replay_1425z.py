"""OFFLINE counterfactual of the completion-priority switches on the live
1425z window (campaign btc5m-c99-20261215-1400z). MODELED, not realized.

Usage: python -m analysis.l5.btc5m.completion_priority.replay_1425z LANE_LOG.json
(Railway JSON {deploy:[{timestamp,message}]}). Prints a derived, anonymised
markdown table: no order ids, no account data. The raw log is not committed.

Per step that tried to place an order it reconstructs:
  * inventory / all-in cost: the step's maker_hybrid decision (pre-decision);
  * our resting orders: SESSION_REPORT orders live at the step's decision
    time (venue create <= t < last transact for non-filled terminal rows,
    < fill time for filled rows);
  * held on the shared reservation: filled cost + resting notional (the
    previous window's holds were released at 14:25:40, MIDWINDOW_SETTLEMENT);
  * base cap: the step's campaign gross_room_usd (min with 2.00);
and evaluates each order under OFF / PRIORITY / GUARD.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from decimal import Decimal as D

from src import l5_btc5m_completion_priority as CP

GROSS = D("2.00")


def _t(s):
    s = s.replace("Z", "+00:00")
    if "." in s:
        a, b = s.split(".", 1)
        frac, tz = b[:b.index("+")], b[b.index("+"):]
        s = "%s.%s%s" % (a, frac[:6], tz)
    return dt.datetime.fromisoformat(s)


def main(path):
    dep = json.load(open(path))["deploy"]
    msgs = [(e["timestamp"], e["message"].split(" ", 1)) for e in dep]
    steps = [json.loads(m[1]) for _, m in msgs if m[0] == "L5_BTC5M_STEP"]
    steps = [s for s in steps if "1425z" in str(s.get("market"))]
    rep = [json.loads(m[1]) for _, m in msgs if m[0] == "L5_BTC5M_SESSION_REPORT"]
    rep = [r for r in rep if "1425z" in r["market"]][0]
    orders = []
    for o in rep["orders"]:
        v = o.get("venue") or {}
        if not v.get("createTime"):
            continue
        orders.append({"side": o["side"], "px": D(o["price"]), "q": D(o["qty"]),
                       "filled": D(o["filled_qty"]), "t0": _t(v["createTime"]),
                       "t1": _t(v["lastTransactTime"])})
    seen = set()
    rows = []
    for s in steps:
        mh = ((s.get("maker_hybrid") or {}).get("plan") or {})
        dec = mh.get("decision") or {}
        if not dec.get("qty"):
            continue
        legs = (s.get("winwin_set") or {}).get("set_legs") or []
        want = mh.get("want") or []
        tried = [w for w in want if w.get("kind") not in ("KEEP_OPEN",)]
        if not tried:
            continue
        t = _t(s["decision_utc"])
        qty = {k: D(v) for k, v in dec["qty"].items()}
        cost = {k: D(v) for k, v in dec["cost_all_in"].items()}
        pend = [(o["side"], o["q"] - (o["filled"] if o["t1"] <= t else 0), o["px"], D("0"))
                for o in orders if o["t0"] <= t < o["t1"]]
        held = sum(cost.values()) + sum((p[1] * p[2] for p in pend), D("0"))
        camp = s.get("campaign_loss") or {}
        base = min(GROSS, D(camp["gross_room_usd"])) if camp.get("gross_room_usd") else GROSS
        out = {lg.get("side"): lg.get("outcome") + (":" + lg["why"] if lg.get("why") else "")
               for lg in legs}
        for w in tried:
            if any(p[0] == w["side"] and p[2] == D(w["price"]) for p in pend):
                continue                       # our own resting order, kept
            cand = [(w["side"], D(w["qty"]), D(w["price"]), D("0"))]
            c = CP.classify(qty, cost, pend, cand)
            n = D(w["qty"]) * D(w["price"])
            hr = CP.completion_headroom(qty, cost, pend)
            cap_p, why_p = CP.priority_cap(kind=c["kind"], base_cap=base, gross_cap=GROSS,
                                           worst_after=c["worst_after"], others_held=D("0"),
                                           headroom=hr)
            g = CP.guard_verdict(qty, cost, pend, cand, D("0"))
            live = out.get(w["side"], "not attempted")
            key = (w["side"], w["price"], w["qty"], live.split(":")[0])
            rows.append({
                "t": s["t_in_window_s"], "kind_planner": w.get("kind"), "side": w["side"],
                "px": w["price"], "qty": w["qty"], "held": held, "base": base,
                "live": live, "class": c["kind"], "wb": c["worst_before"],
                "wf": c["worst_if_filled"],
                "off": "ok" if held + n <= base else "REFUSED cap",
                "prio": ("ok" if held + n <= cap_p else "REFUSED cap") + " (%s, cap %s)" % (why_p, cap_p),
                "guard": "ok" if g["ok"] else "REFUSED " + g["reason"]})
            seen.add(key)
    print("| t s | planner | order | held $ | base cap $ | live outcome | class | worst before | worst if filled | OFF | PRIORITY | GUARD |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        print("| %s | %s | %s %s@%s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            r["t"], r["kind_planner"], r["side"], r["qty"], r["px"], r["held"], r["base"],
            r["live"], r["class"], r["wb"], r["wf"], r["off"], r["prio"], r["guard"]))


if __name__ == "__main__":
    main(sys.argv[1])
