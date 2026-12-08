#!/usr/bin/env python3
"""Root cause for every opening fill where a pair cost <= 0.96 became
executable (opposite ask, from recorder tape) but was not completed THERE.

OFFLINE, read-only, aggregates only. Same inputs as compare.py.
Forgone $ = q * (actual completion pair cost - executable all-in pair cost
at the first <=0.96 moment), with the taker fee 0.095 p(1-p) charged to the
counterfactual because no resting order could have filled there without
crossing. Negative forgone means the live outcome was at least as good.
"""
from __future__ import annotations

import argparse
import collections
import json

import compare as C


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp40", required=True)
    ap.add_argument("--lane", nargs="*", default=[])
    ap.add_argument("--recorder", nargs="*", default=[])
    ap.add_argument("--campaign", action="append", default=[])
    ap.add_argument("--out")
    a = ap.parse_args()
    ax = C.load_ax(a.exp40)
    camps = {k: v.split(",") for k, v in (c.split("=", 1) for c in a.campaign)}
    rows, windows, tape = ax.analyze(a.lane, a.recorder, camps)
    steps, _, _ = ax.load_lane(a.lane, ax._AnySlug())
    by_m = collections.defaultdict(list)
    for r in rows:
        if r.get("role") in ("OPENING", "COMPLETION") and (r.get("filled_qty") or 0) > 0:
            by_m[r["market"]].append(r)
    table = []
    for m, rs in sorted(by_m.items()):
        rs.sort(key=lambda r: r["fill"]["t_in_window_s"])
        op = rs[0]
        comp = next((r for r in rs[1:] if r["side"] != op["side"]), None)
        w0 = ax.window_start(m)
        side, px, q = op["side"], op["price"], op["filled_qty"]
        o = "DOWN" if side == "UP" else "UP"
        t0 = w0 + op["fill"]["t_in_window_s"]
        t_end = w0 + (comp["fill"]["t_in_window_s"] if comp else 300)
        first = None
        for row in tape.book.get(m, []):
            if t0 <= row[0] <= t_end:
                ask = tape.side_view(row, o)["ask"]
                if ask is not None and px + ask <= 0.96 + 1e-9:
                    first = (row[0], ask)
                    break
        rec = {"window": op["window_start"], "q": q, "open_px": px,
               "completed": comp is not None,
               "completed_by": None if not comp else comp["role"],
               "actual_pair": None if not comp else round(px + comp["price"], 4)}
        if not first:
            rec["cause"] = ("NOT_EXECUTABLE_BEFORE_OUR_FILL" if comp else
                            "NEVER_EXECUTABLE_LE_096 (strand; min ask pair %.2f)" %
                            (op.get("completion_opportunity") or {}).get("min_pair_cost_via_ask", float("nan")))
            rec["forgone_usd"] = 0.0
            table.append(rec)
            continue
        t1, ask = first
        rec["t_exec_le096_s"] = round(t1 - t0, 2)
        rec["exec_pair"] = round(px + ask, 4)
        tc = None if not comp else w0 + comp["t_in_window_at_create_s"]
        # lane steps between fill and t1: any refusal or completion decision?
        S = [s for s in steps.get(m, []) if t0 - 1 <= ax.ts(s["utc"]) <= t1 + 1]
        refused = sorted({str(x) for s in S for x in (s.get("refused") or [])})
        cw = sorted({((s.get("sizing") or {}).get("completion") or {}).get("why") or "-" for s in S})
        rec["steps_in_gap"] = len(S)
        rec["completion_why_in_gap"] = cw
        rec["refused_in_gap"] = refused[:3]
        if comp and comp["role"] == "OPENING":
            cause = "OPPOSITE_OPENING_ALREADY_RESTING (filled as completion)"
        elif tc is None or t1 < tc:
            # was the opportunity still there when the order was placed?
            v = tape.asof(m, tc, o) if tc else None
            still = v and v["ask"] is not None and px + v["ask"] <= 0.96 + 1e-9
            cause = ("NO_ORDER_RESTING: step cadence, completion placed %.1fs after fill; "
                     "opportunity %s at placement" % ((tc - t0) if tc else float("nan"),
                                                     "STILL_PRESENT" if still else "VANISHED"))
        else:
            cause = "ORDER_RESTING_AT_CAP: touched, queue/latency until fill"
        rec["cause"] = cause
        fe = C.fee(ask)
        rec["forgone_usd"] = round(q * ((rec["actual_pair"] or 1.0) - (px + ask + fe)), 5) if comp else None
        table.append(rec)
    summ = collections.defaultdict(lambda: {"n": 0, "forgone_usd": 0.0})
    for r in table:
        k = r["cause"].split(":")[0].split(" (")[0]
        summ[k]["n"] += 1
        summ[k]["forgone_usd"] = round(summ[k]["forgone_usd"] + (r["forgone_usd"] or 0), 5)
    out = {"label": "SETTLEMENT ARITHMETIC / COUNTERFACTUAL; aggregates only",
           "summary": summ, "per_fill": table}
    js = json.dumps(out, indent=1, default=str)
    if a.out:
        open(a.out, "w").write(js)
    print(json.dumps(summ, indent=1))
    for r in table:
        print(r["window"], r["completed"], r.get("t_exec_le096_s"), r.get("exec_pair"), r["actual_pair"],
              r["forgone_usd"], r["cause"], r.get("completion_why_in_gap"), r.get("refused_in_gap"))


if __name__ == "__main__":
    main()
