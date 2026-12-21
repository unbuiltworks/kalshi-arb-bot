"""OFFLINE, MODELED. Which controller path priced the light-side bid on each unequal decision (B arm), and
the reconciliation of decision-observed cycles with incremental-fill cycles. Retrospective groups only.
  python analysis/l5/btc5m/portfolio/completion_path.py <trace json>... --attr winning_attr_B_vs_stop.json
      --cycles complement_trace_B.json --out <out json>
Traces need L5_PF_TRACE=1 (records the controller's own completion_payoff trace per decision)."""
import json
import sys
from collections import Counter
from decimal import Decimal as D

A, UP, DOWN = "altB@0.04", "UP", "DOWN"
PAY = ("PLACE", "KEEP_HYSTERESIS", "KEEP_DWELL", "REST_ABOVE_CAP")


def arg(argv, k):
    return argv[argv.index(k) + 1]


def main(argv):
    files = argv[1:min(argv.index(k) for k in ("--attr", "--cycles", "--out"))]
    recs = [r for f in files for r in json.load(open(f))]
    out = {}
    for grp in ("stop_positive_and_changed", "other"):
        path, rel, cap, lock = Counter(), Counter(), Counter(), Counter()
        for r in recs:
            g42 = D(r["stop"]["settled"]) > 0 and D(r[A]["settled"]) != D(r["stop"]["settled"])
            if (grp != "other") != g42:
                continue
            for x in r[A]["trace"]["log"]:
                q = {s: D(x["qty"][s]) for s in (UP, DOWN)}
                if q[UP] == q[DOWN]:
                    continue
                L = UP if q[UP] < q[DOWN] else DOWN
                cp = x.get("completion_payoff") or {}
                ups = [D(u[1]) for u in x["upstream"] if u[0] == L]
                lk = "locked" if "locked_high_water" in cp else "no_lock"
                lock[lk] += 1
                if not ups:
                    path["NO_PROPOSAL"] += 1
                    continue
                why = str(cp.get("why"))
                k = ("PAYOFF_RULE" if why in PAY else "BASE_PATH") + ":" + why + ":" + lk
                path[k] += 1
                p = max(ups)
                bL = D(x["book"][0]) if L == UP else 1 - D(x["book"][1])
                rel[("PAYOFF_RULE" if why in PAY else "BASE_PATH") + ":" + lk + ":" +
                    ("at_bid" if p == bL else "behind_bid" if p < bL else "above_bid")] += 1
                if cp.get("cap") is not None:
                    c = D(cp["cap"])
                    cap[lk + ":" + ("price_equals_cap" if p == c else "price_below_cap" if p < c else "price_above_cap")] += 1
        out[grp] = {"unequal_decisions": sum(lock.values()), "locked_high_water_present": dict(lock),
                    "path": dict(path), "price_vs_best_bid": dict(rel), "price_vs_cap": dict(cap)}
    ws = json.load(open(arg(argv, "--attr")))["windows"]
    cy = json.load(open(arg(argv, "--cycles")))["cycles"]
    by = {r["key"]: r for r in recs}
    t, diff = Counter(), []
    for w in ws:
        inc, ret = {UP: D(0), DOWN: D(0)}, 0
        for f in w["fills"]:
            inc[f["side"]] += D(f["qty"])
            ret += inc[UP] == inc[DOWN]
        term = inc[UP] != inc[DOWN]
        mine = [c for c in cy if c["key"] == w["key"]]
        mc = sum(1 for c in mine if c["closed_at"] is not None)
        mu = len(mine) - mc
        st, b = by[w["key"]]["stop"]["inv"], by[w["key"]][A]["inv"]
        su, bu = D(st[UP][0]) != D(st[DOWN][0]), D(b[UP][0]) != D(b[DOWN][0])
        t["incremental_equal_returns"] += ret
        t["incremental_terminal_gaps"] += term
        t["holdings_cycles_closed"] += mc
        t["holdings_cycles_unfinished"] += mu
        t["windows_stop_holdings_unequal"] += su
        t["windows_B_final_holdings_unequal"] += bu
        t["incremental_gap_but_final_holdings_equal"] += term and not bu
        if not (ret == mc and term == (mu > 0)):
            diff.append({"key": w["key"], "incremental": [ret, int(term)], "holdings": [mc, mu], "stop_unequal": su})
    out["reconciliation_42"] = {"totals": dict(t), "windows_same": len(ws) - len(diff), "windows_differing": diff}
    json.dump(out, open(arg(argv, "--out"), "w"), indent=1)
    print(json.dumps(out["reconciliation_42"]["totals"]), len(diff))


if __name__ == "__main__":
    main(sys.argv)
