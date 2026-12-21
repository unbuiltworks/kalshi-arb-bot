"""OFFLINE, MODELED. Compare baseline (selector@0.04), stop, altA@0.04, altB@0.04 on the at-bid traced replay.
  python analysis/l5/btc5m/portfolio/gap_alt.py <trace json>... --out <out json>
Not fill evidence, not realized profit.
"""
import json
import sys
from collections import Counter
from decimal import Decimal as D

UP, DOWN, Z = "UP", "DOWN", D(0)
BASE, STOP, ARMS = "selector@0.04", "stop", ("selector@0.04", "stop", "altA@0.04", "altB@0.04")
TOL = 0.06


def d(x):
    return D(str(x))


def final(a):
    q = {s: d(a["inv"][s][0]) for s in (UP, DOWN)}
    c = {s: d(a["inv"][s][1]) for s in (UP, DOWN)}
    return q, c


def alt_outcomes(a):
    sends = [e for e in a["trace"]["ev"] if e[0] == "SEND"]
    orders = a["trace"]["orders"]
    out, used = [], set()
    for x in a["trace"]["log"]:
        al = x.get("alt")
        if not al:
            continue
        k = next((j for j, e in enumerate(sends) if j not in used and abs(float(e[1]) - x["t"]) < TOL
                  and e[2] == al["side"] and D(e[3]) == D(al["price"])), None)
        if k is None:
            st = "NOT_SENT"
        else:
            used.add(k)
            cum, oq = D(orders[k][3]), D(orders[k][2])
            st = "UNFILLED" if cum <= 0 else "PARTIAL" if cum < oq else "FULL"
        out.append(dict(al, t=x["t"], outcome=st, peak=x["peak"],
                        sent_qty=None if k is None else orders[k][2]))
    return out


def prefix_same(b, a):
    """decisions before the alternative's first own admission are identical to the baseline's"""
    lb, la = b["trace"]["log"], a["trace"]["log"]
    for i, x in enumerate(la):
        if x.get("alt"):
            return True
        if i >= len(lb):
            return False
        y = lb[i]
        if (x["t"], x["qty"], x["upstream"], x["admitted_clips"]) != (y["t"], y["qty"], y["upstream"], y["admitted_clips"]):
            return False
    return len(la) == len(lb)


def main(argv):
    out = argv[argv.index("--out") + 1]
    recs = [r for f in argv[1:argv.index("--out")] for r in json.load(open(f))]
    S = {"windows": len(recs), "arms": {}, "vs": {}}
    rows = []
    for arm in ARMS:
        st = Counter()
        tot = Z
        worst, worst_floor = None, None
        unm_q = unm_usd = Z
        for r in recs:
            a = r[arm]
            if "error" in a:
                st["errors"] += 1
                continue
            s = d(a["settled"])
            tot += s
            worst = s if worst is None else min(worst, s)
            fl = min(d(a["pay_up"]), d(a["pay_down"]))
            worst_floor = fl if worst_floor is None else min(worst_floor, fl)
            q, c = final(a)
            st["both_payoffs_positive"] += d(a["pay_up"]) > 0 and d(a["pay_down"]) > 0
            st["one_sided"] += min(q.values()) <= 0
            if min(q.values()) > 0 and q[UP] != q[DOWN]:
                st["two_sided_ending_unequal"] += 1
                h = UP if q[UP] > q[DOWN] else DOWN
                g = abs(q[UP] - q[DOWN])
                unm_q += g
                unm_usd += g * c[h] / q[h]
            st["fills_post_pair_not_an_admission"] += sum(1 for f in a["fills"] if f[4] == "POST_PAIR_NOT_AN_ADMISSION")
            st["taker_fills"] += sum(1 for f in a["fills"] if f[4] == "TAKER_OUTSIDE_ENGINE")
        S["arms"][arm] = dict(st, settled_sum=str(tot), worst_window_settled=str(worst),
                              worst_final_floor=str(worst_floor), residual_unmatched_qty=str(unm_q),
                              residual_unmatched_usd_at_avg_cost=str(unm_usd.quantize(D("0.0001"))))
    for arm in ("altA@0.04", "altB@0.04"):
        oc = Counter()
        adm = []
        v = {"vs_baseline": Z, "vs_stop": Z, "changed_windows": 0, "better": 0, "worse": 0,
             "lost_upside_sum": Z, "gain_sum": Z, "prefix_identical_to_baseline": 0, "prefix_differs": []}
        for r in recs:
            a, b, s = r[arm], r[BASE], r[STOP]
            ao = alt_outcomes(a)
            adm += [dict(x, key=r["key"]) for x in ao]
            diff = d(a["settled"]) - d(b["settled"])
            v["vs_baseline"] += diff
            v["vs_stop"] += d(a["settled"]) - d(s["settled"])
            if prefix_same(b, a):
                v["prefix_identical_to_baseline"] += 1
            else:
                v["prefix_differs"].append(r["key"])
            ch = a["fills"] != b["fills"]
            if ch:
                v["changed_windows"] += 1
                v["better"] += diff > 0
                v["worse"] += diff < 0
                v["lost_upside_sum"] += min(Z, diff)
                v["gain_sum"] += max(Z, diff)
            if ao:
                oc["windows_with_alt_admission"] += 1
                oc["windows_with_alt_fill"] += any(x["outcome"] in ("FULL", "PARTIAL") for x in ao)
            rows.append({"key": r["key"], "arm": arm, "baseline": b["settled"], "stop": s["settled"],
                         "alt": a["settled"], "diff_vs_baseline": str(diff), "winner": r["winner"],
                         "alt_final": [a["pay_up"], a["pay_down"]], "base_final": [b["pay_up"], b["pay_down"]],
                         "alt_admissions": ao})
        oc.update(Counter("admission_" + x["outcome"] for x in adm))
        oc["admissions"] = len(adm)
        oc["admissions_negative_standalone_ev"] = sum(1 for x in adm if D(x["standalone_ev"]) < 0)
        oc["admissions_qty_capped"] = sum(1 for x in adm if x["qty"] != x["upstream_qty"])
        oc["admissions_with_protected_profit"] = sum(1 for x in adm if D(x["peak"]) > 0)
        oc["fills_both_positive_if_filled"] = sum(1 for x in adm if x["outcome"] == "FULL" and x["both_positive_if_filled"])
        S["vs"][arm] = dict({k: (str(x) if isinstance(x, D) else x) for k, x in v.items()}, **oc)
    json.dump({"summary": S, "windows": rows}, open(out, "w"), indent=1)
    print(json.dumps(S, indent=1))


if __name__ == "__main__":
    main(sys.argv)
