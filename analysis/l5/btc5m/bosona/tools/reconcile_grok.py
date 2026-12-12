"""Reconcile the extended reconstruction with the unverified #251 Grok figures.
usage: reconcile_grok.py RAW_DIR W0 W1   (same window range as extended.py)
Prints: last-N slices (400 / 850), FIFO vs average-cost matched/residual split,
the best-matching contiguous 400-window slice, and the expanded-sample stats
Grok quoted (opening price, inter-fill gap, same-side share, underweight share,
simple pair cost > 1)."""
import statistics as st
import sys

raw, W0, W1 = sys.argv[1], sys.argv[2], sys.argv[3]
sys.argv = ["extended.py", raw, "/dev/null", W0, W1, "x"]
sys.path.insert(0, __file__.rsplit("/", 1)[0])
import extended as E  # noqa: E402

GROK = {"bosona": {"net": 6070, "matched": 6248, "resid": -177, "one_n": 164, "one": -3384, "dual_n": 236, "dual": 9454},
        "almach": {"net": 5947, "matched": 7948, "resid": -2001, "one": -2405, "dual": 8352}}


def avg_split(S):
    m = 0.0
    for w in S:
        if w["dual"]:
            au = sum(L["usd"] for L in w["lots"] if L["side"] == "UP") / w["q_up"]
            ad = sum(L["usd"] for L in w["lots"] if L["side"] == "DOWN") / w["q_dn"]
            m += min(w["q_up"], w["q_dn"]) * (1 - au - ad)
    return m, sum(w["net"] for w in S) - m


def tot(S):
    D = [w for w in S if w["dual"]]; O = [w for w in S if not w["dual"]]
    fa, ra = avg_split(S)
    return {"n": len(S), "net": sum(w["net"] for w in S), "matched_fifo": sum(w["matched"] for w in S),
            "resid_fifo": sum(w["resid"] for w in S), "matched_avgcost": fa, "resid_avgcost": ra,
            "dual_n": len(D), "dual": sum(w["net"] for w in D), "one_n": len(O), "one": sum(w["net"] for w in O),
            "merged_windows": sum(1 for w in S if w["merge_q"] > 0)}


def behaviour(S):
    gaps, same, uw, nuw = [], 0, 0, 0
    n2 = 0
    for w in S:
        L = w["lots"]
        for a, b in zip(L, L[1:]):
            gaps.append(b["t"] - a["t"]); n2 += 1; same += a["side"] == b["side"]
        q = {"UP": 0.0, "DOWN": 0.0}
        for x in L:
            if q["UP"] != q["DOWN"]:
                nuw += 1; uw += x["side"] == ("UP" if q["UP"] < q["DOWN"] else "DOWN")
            q[x["side"]] += x["q"]
    D = [w for w in S if w["dual"]]
    ss = [sum(x["usd"] for x in w["lots"] if x["side"] == "UP") / w["q_up"] + sum(x["usd"] for x in w["lots"] if x["side"] == "DOWN") / w["q_dn"] for w in D]
    return {"open_px_median": st.median(w["open_px"] for w in S), "interfill_gap_median_s": st.median(gaps),
            "same_side_share": same / n2, "to_underweight_share": uw / nuw, "dual": len(D),
            "dual_simple_sum_gt1": sum(1 for x in ss if x > 1)}


def events(S):
    """Fills grouped by (same second, same side) -> 'events'; Grok's gap/same-side figures fit this grouping."""
    gaps, same, n, uw, nu = [], 0, 0, 0, 0
    for w in S:
        ev = []
        for L in w["lots"]:
            if ev and ev[-1][0] == L["t"] and ev[-1][1] == L["side"]:
                ev[-1][2] += L["q"]
            else:
                ev.append([L["t"], L["side"], L["q"]])
        q = {"UP": 0.0, "DOWN": 0.0}
        for i, e in enumerate(ev):
            if i:
                gaps.append(e[0] - ev[i - 1][0]); n += 1; same += e[1] == ev[i - 1][1]
            if q["UP"] != q["DOWN"]:
                nu += 1; uw += e[1] == ("UP" if q["UP"] < q["DOWN"] else "DOWN")
            q[e[1]] += e[2]
    return {"event_gap_median_s": st.median(gaps), "event_same_side": same / n, "event_to_underweight": uw / nu}


for lab in ("bosona", "almach"):
    S, _ = E.wallet_windows(lab); S = [w for w in S if w["winner"]]
    print("==", lab, "resolved traded windows", len(S))
    for nm, P in (("all", S), ("last400", S[-400:]), ("first400", S[:400]), ("last850", S[-850:])):
        print(" ", nm, P[0]["slug"], P[-1]["slug"], {k: round(v, 2) for k, v in tot(P).items()})
    print("  behaviour last850:", {k: round(v, 3) for k, v in behaviour(S[-850:]).items()})
    print("  events last850:", {k: round(v, 3) for k, v in events(S[-850:]).items()})
    print("  behaviour all:", {k: round(v, 3) for k, v in behaviour(S).items()})
    g = GROK[lab]; best = None
    for i in range(0, len(S) - 399):
        t = tot(S[i:i + 400])
        d = abs(t["net"] - g["net"]) + abs(t["one"] - g["one"]) + abs(t["dual"] - g["dual"])
        if best is None or d < best[0]:
            best = (d, i, t)
    d, i, t = best
    print("  closest contiguous 400 to Grok:", S[i]["slug"], S[i + 399]["slug"], {k: round(v, 2) for k, v in t.items()}, "L1 dist", round(d, 1))
