"""OFFLINE, MODELED. What happens to the complement (light-side) bid in each unequal cycle of altB@0.04.
A cycle starts at the first decision with unequal holdings after equal ones and ends when they are equal
again or the window ends. Groups by settlement are retrospective. Not fill evidence, not realized.
  python analysis/l5/btc5m/portfolio/complement_trace.py <trace json>... --out <out json>
"""
import json
import sys
from collections import Counter
from decimal import ROUND_CEILING, Decimal as D

UP, DOWN, Z, TICK = "UP", "DOWN", D(0), D("0.01")
B, STOP = "altB@0.04", "stop"


def d(x):
    return D(str(x))


def tfee(q, p):
    return (D("0.11") * q * p * (1 - p)).quantize(D("0.01"), rounding=ROUND_CEILING)


def med(v):
    v = sorted(v)
    return None if not v else str(v[len(v) // 2])


def cycles(log):
    out, cur, prev = [], None, None
    for x in log:
        q = {s: D(x["qty"][s]) for s in (UP, DOWN)}
        if q[UP] != q[DOWN]:
            if cur is None:
                cur = {"pre": prev, "dec": []}
            cur["dec"].append(x)
        else:
            if cur is not None:
                cur["closed_at"] = x["t"]
                out.append(cur)
                cur = None
            prev = x
    if cur is not None:
        cur["closed_at"] = None
        out.append(cur)
    return out


def one(x, f0):
    q = {s: D(x["qty"][s]) for s in (UP, DOWN)}
    c = D(x["cost"][UP]) + D(x["cost"][DOWN])
    L = UP if q[UP] < q[DOWN] else DOWN
    H = DOWN if L == UP else UP
    g = q[H] - q[L]
    bk = x.get("book")
    bL = aL = None
    if bk and bk[0] != "None":
        b, a = D(bk[0]), D(bk[1])
        bL, aL = (b, a) if L == UP else (1 - a, 1 - b)
    ups = [D(u[1]) for u in x["upstream"] if u[0] == L]
    own = [D(o[2]) for o in x["own"] if o[0] == L and o[2] != "None"]
    kept = [D(k[1]) for k in x["kept_clips"] if k[0] == L]
    adm = [D(k[1]) for k in x["admitted_clips"] if k[0] == L]
    pstar = None if f0 is None else (q[H] - c - f0) / g          # highest price that keeps the pre-cycle floor
    pzero = (q[H] - c) / g                                        # highest price that leaves both payoffs >= 0
    if adm:
        st = "ENTRY_ADMITTED"
    elif kept:
        st = "RESTING_UPSTREAM_UNCHANGED"
    elif own and ups:
        st = "REPLACEMENT_REQUESTED_DROPPED"
    elif own:
        st = "RESTING_NO_UPSTREAM_PROPOSAL"
    elif not ups:
        st = "NO_LIGHT_PROPOSAL"
    elif not x.get("ready"):
        st = "NOT_READY_CANCEL_OR_PENDING"
    else:
        fr = [f for f in x.get("fresh") or () if f[0] == L]
        if not fr:
            st = "VALUE_UNAVAILABLE"
        else:
            px, qq = D(fr[0][1]), min(D(fr[0][2]), g)
            aft = min(q[L] + qq - c - qq * px, q[H] - c - qq * px)
            st = "REFUSED_NOT_BOTH_POSITIVE" if aft <= 0 else (
                "REFUSED_FLOOR_NOT_RAISED" if aft <= min(q.values()) - c else "REFUSED_RESERVE_OR_RISK")
    return {"t": x["t"], "light": L, "gap": g, "state": st, "bid": bL, "ask": aL,
            "proposed": max(ups) if ups else None, "posted": (kept or own or adm or [None])[0],
            "pstar": pstar, "pzero": pzero}


def main(argv):
    out = argv[argv.index("--out") + 1]
    recs = [r for f in argv[1:argv.index("--out")] for r in json.load(open(f))]
    rows, S = [], {}
    for r in recs:
        a = r[B]
        grp = "stop_positive_and_changed" if (d(r[STOP]["settled"]) > 0 and d(a["settled"]) != d(r[STOP]["settled"])) \
            else "other"
        for n, cy in enumerate(cycles(a["trace"]["log"])):
            f0 = None if cy["pre"] is None else D(cy["pre"]["floor"])
            ds = [one(x, f0) for x in cy["dec"]]
            first = ds[0]
            pre = cy["pre"]
            open_px = None
            if pre is not None:
                dq = first["gap"]
                dc = (D(cy["dec"][0]["cost"][UP]) + D(cy["dec"][0]["cost"][DOWN])) - (D(pre["cost"][UP]) + D(pre["cost"][DOWN]))
                open_px = dc / dq if dq else None
            st = Counter(x["state"] for x in ds)
            resting = [x for x in ds if x["state"] == "RESTING_UPSTREAM_UNCHANGED" and x["bid"] is not None]
            behind = [x for x in resting if x["posted"] < x["bid"]]
            lat, t_drop = [], None
            for x in ds:
                if x["state"] == "REPLACEMENT_REQUESTED_DROPPED" and t_drop is None:
                    t_drop = x["t"]
                elif x["state"] == "ENTRY_ADMITTED" and t_drop is not None:
                    lat.append(x["t"] - t_drop)
                    t_drop = None
            live = [x for x in ds if x["bid"] is not None and x["pstar"] is not None]
            rows.append({
                "key": r["key"], "group": grp, "cycle": n, "t_start": first["t"], "closed_at": cy["closed_at"],
                "light": first["light"], "gap": str(first["gap"]), "pre_cycle_floor": None if f0 is None else str(f0),
                "opening_add_price": None if open_px is None else str(open_px.quantize(D("0.0001"))),
                "highest_price_keeping_pre_cycle_floor": None if first["pstar"] is None else str(first["pstar"].quantize(D("0.0001"))),
                "highest_price_keeping_both_positive": str(first["pzero"].quantize(D("0.0001"))),
                "first": {k: (None if first[k] is None else str(first[k])) for k in ("bid", "ask", "proposed", "posted")},
                "decisions": len(ds), "states": dict(st),
                "resting_decisions_behind_best_bid": len(behind),
                "resting_behind_ticks_median": med([(x["bid"] - x["posted"]) / TICK for x in behind]),
                "proposed_above_pstar_decisions": sum(1 for x in live if x["proposed"] is not None and x["proposed"] > x["pstar"]),
                "proposed_decisions": sum(1 for x in live if x["proposed"] is not None),
                "bid_at_or_below_pstar_decisions": sum(1 for x in live if x["bid"] <= x["pstar"]),
                "bid_at_or_below_pzero_decisions": sum(1 for x in live if x["bid"] <= x["pzero"]),
                "ask_within_pstar_after_taker_fee_before_270": sum(
                    1 for x in live if x["t"] < 270 and x["gap"] * x["ask"] + tfee(x["gap"], x["ask"]) <= x["gap"] * x["pstar"]),
                "live_decisions": len(live),
                "replacement_drops": st["REPLACEMENT_REQUESTED_DROPPED"],
                "reentry_latency_s": [round(v, 1) for v in lat], "drop_never_reentered": t_drop is not None,
                "last": {k: (None if ds[-1][k] is None else str(ds[-1][k])) for k in ("t", "bid", "ask", "proposed", "posted", "state")}})
    for grp in ("stop_positive_and_changed", "other", "all"):
        g = [x for x in rows if grp == "all" or x["group"] == grp]
        if not g:
            continue
        stt = sum((Counter(x["states"]) for x in g), Counter())
        lat = [v for x in g for v in x["reentry_latency_s"]]
        unf = [x for x in g if x["closed_at"] is None]
        S[grp] = {
            "cycles": len(g), "closed": len(g) - len(unf), "unfinished": len(unf), "windows": len({x["key"] for x in g}),
            "decision_states": dict(stt),
            "resting_decisions": stt["RESTING_UPSTREAM_UNCHANGED"],
            "resting_decisions_behind_best_bid": sum(x["resting_decisions_behind_best_bid"] for x in g),
            "replacement_drops": stt["REPLACEMENT_REQUESTED_DROPPED"],
            "reentry_latency_s": {"n": len(lat), "median": med(lat), "max": None if not lat else max(lat)},
            "cycles_drop_never_reentered": sum(x["drop_never_reentered"] for x in g),
            "proposed_decisions": sum(x["proposed_decisions"] for x in g),
            "proposed_above_floor_keeping_price": sum(x["proposed_above_pstar_decisions"] for x in g),
            "unfinished_cycles": {
                "n": len(unf),
                "last_state": dict(Counter(x["last"]["state"] for x in unf)),
                "last_posted_behind_bid": sum(1 for x in unf if x["last"]["posted"] and x["last"]["bid"] and D(x["last"]["posted"]) < D(x["last"]["bid"])),
                "best_bid_ever_at_or_below_floor_keeping_price": sum(1 for x in unf if x["bid_at_or_below_pstar_decisions"]),
                "best_bid_ever_at_or_below_both_positive_price": sum(1 for x in unf if x["bid_at_or_below_pzero_decisions"]),
                "ask_ever_within_floor_keeping_price_after_taker_fee": sum(1 for x in unf if x["ask_within_pstar_after_taker_fee_before_270"]),
                "first_posted_minus_first_bid_ticks_median": med([(D(x["first"]["posted"]) - D(x["first"]["bid"])) / TICK for x in unf if x["first"]["posted"] and x["first"]["bid"]]),
                "first_proposed_minus_floor_keeping_price_ticks_median": med([(D(x["first"]["proposed"]) - D(x["highest_price_keeping_pre_cycle_floor"])) / TICK for x in unf if x["first"]["proposed"] and x["highest_price_keeping_pre_cycle_floor"]]),
            },
            "closed_cycles_seconds_median": med([x["closed_at"] - x["t_start"] for x in g if x["closed_at"] is not None]),
        }
    json.dump({"summary": S, "cycles": rows}, open(out, "w"), indent=1, default=str)
    print(json.dumps(S, indent=1))


if __name__ == "__main__":
    main(sys.argv)
