"""OFFLINE, MODELED. Where the opposite (gap-reducing) leg goes missing after a charged repair fill.
Input: the at-bid selector@0.04 replay re-run with L5_PF_TRACE=1 (same replay, 239/239 identical results) and
the recorded top-of-book rows. Nothing here is fill evidence or realized profit.

  python analysis/l5/btc5m/portfolio/opposite_leg.py <trace json>... --rows <rows json> --out <out json>
"""
import json
import sys
from collections import Counter
from decimal import ROUND_CEILING, Decimal as D

sys.path.insert(0, ".")
from research import portfolio_accum as PA                      # noqa: E402
from src import l5_btc5m_winwin_seed as WW                      # noqa: E402

UP, DOWN, ARM, Z = "UP", "DOWN", "selector@0.04", D(0)
OTHER = {UP: DOWN, DOWN: UP}
TOL = 0.06
ORDER = ["NO_OPPOSITE_PROPOSAL", "SELECTOR_REJECTED", "EXECUTOR_VETO", "RESTED_UNFILLED", "PARTIAL", "FULL"]


def taker_fee(q, p):
    return (D("0.11") * q * p * (1 - p)).quantize(D("0.01"), rounding=ROUND_CEILING)


def state(x):
    q = {s: D(x["qty"][s]) for s in (UP, DOWN)}
    c = D(x["cost"][UP]) + D(x["cost"][DOWN])
    return q, c


def classify(x, light):
    """every upstream order on the light side at this decision -> (stage, reason, order)"""
    out = []
    kept = {(c[0], D(c[1])) for c in x.get("kept_clips") or ()}
    fresh = {(f[0], D(f[1])): f for f in x.get("fresh") or ()}
    own_px = {(o[0], D(o[2])) for o in x.get("own") or () if o[2] != "None"}
    own_side = {o[0] for o in x.get("own") or () if o[2] != "None"}
    for sd, px, q, kind in x.get("upstream") or ():
        if sd != light:
            continue
        k = (sd, D(px))
        if k in fresh:
            f = fresh[k]
            qq, fee, val, fp = D(f[2]), D(f[3]), D(f[4]), D(f[5])
            if f[6]:
                out.append(("ADMITTED", None, (sd, px, f[2], kind)))
            elif not x.get("ready"):
                out.append(("SELECTOR_REJECTED", "NOT_READY", (sd, px, f[2], kind)))
            elif not (fp > 0 and qq * (val - D(px)) > fee):
                out.append(("SELECTOR_REJECTED", "STANDALONE_EV", (sd, px, f[2], kind)))
            else:
                out.append(("SELECTOR_REJECTED", "WHOLE_POSITION_RETENTION_OR_RISK", (sd, px, f[2], kind)))
        elif k in kept:
            out.append(("KEPT_RESTING", None, (sd, px, q, kind)))
        elif k in own_px:
            out.append(("SELECTOR_REJECTED", "RESTING_NEVER_ADMITTED", (sd, px, q, kind)))
        elif sd in own_side:
            out.append(("SELECTOR_REJECTED", "REPRICE_NOT_FRESH", (sd, px, q, kind)))
        else:
            out.append(("SELECTOR_REJECTED", "VALUE_UNAVAILABLE", (sd, px, q, kind)))
    return out


def window(r, rows, limits):
    a = r[ARM]
    log = a["trace"]["log"]
    ic = next((i for i, x in enumerate(log) if D((x.get("ledger") or {}).get("spent", "0")) > 0), None)
    if ic is None:
        return None
    pre = next(x for x in reversed(log[:ic]) if x["qty"][UP] == x["qty"][DOWN])
    f0 = D(pre["floor"])
    sends = [e for e in a["trace"]["ev"] if e[0] == "SEND"]
    orders = a["trace"]["orders"]
    assert len(sends) == len(orders), (r["key"], len(sends), len(orders))
    for e, o in zip(sends, orders):
        assert e[2] == o[0] and D(e[3]) == D(o[1]) and D(e[4]) == D(o[2]), (r["key"], e, o)
    w = {"key": r["key"], "t_first_charged_fill_seen": log[ic]["t"], "pre_cycle_floor": str(f0),
         "settled": a["settled"], "decisions": Counter(), "reject_reasons": Counter(), "no_proposal_why": Counter(),
         "first_rejected": None, "stage": "NO_OPPOSITE_PROPOSAL", "unequal_decisions": 0}
    best = 0
    # HYPOTHETICAL QUOTES: the controller's own gap-reducing bids the selector refused. `reached` = a recorded
    # ask of that side at or under the bid before the next decision (the replay's own touch rule); not a fill.
    quo = {"restore_pre_cycle_floor": [0, 0, None], "both_positive": [0, 0, None]}
    tail = log[ic:]
    for n_, x in enumerate(tail):
        q, c = state(x)
        if q[UP] == q[DOWN]:
            continue
        w["unequal_decisions"] += 1
        light = UP if q[UP] < q[DOWN] else DOWN
        gap = abs(q[UP] - q[DOWN])
        cl = classify(x, light)
        if not cl:
            heavy_prop = any(u[0] != light for u in x.get("upstream") or ())
            w["decisions"]["NO_OPPOSITE_PROPOSAL"] += 1
            w["no_proposal_why"]["%s|t>=210:%s|heavy_side_proposed:%s|light_order_resting:%s" % (
                x.get("upstream_why"), x["t"] >= 210, heavy_prop,
                any(o[0] == light for o in x.get("own") or ()))] += 1
            continue
        for stage, why, (sd, px, qq, kind) in cl:
            px, qq = D(px), D(qq)
            if stage == "SELECTOR_REJECTED":
                w["decisions"][stage] += 1
                w["reject_reasons"][why] += 1
                best = max(best, 1)
                if w["first_rejected"] is None:
                    f = next((f for f in x.get("fresh") or () if f[0] == sd and D(f[1]) == px), None)
                    fee = D(f[3]) if f else Z
                    pay = {s: q[s] - c for s in (UP, DOWN)}
                    d_l, d_h = qq * (1 - px) - fee, -qq * px - fee
                    after = {light: pay[light] + d_l, OTHER[light]: pay[OTHER[light]] + d_h}
                    w["first_rejected"] = {
                        "t": x["t"], "time_remaining_s": round(300 - x["t"], 2), "reason": why, "kind": kind,
                        "side": sd, "price": str(px), "qty": str(qq), "gap": str(gap), "fee": str(fee),
                        "payoff_change_if_%s_wins" % light: str(d_l),
                        "payoff_change_if_%s_wins" % OTHER[light]: str(d_h),
                        "floor_before": str(min(pay.values())), "floor_after_if_filled": str(min(after.values())),
                        "floor_change": str(min(after.values()) - min(pay.values())),
                        "standalone_ev_at_controller_value": None if not f else str(qq * (D(f[4]) - px) - fee),
                        "controller_value": None if not f else f[4], "fill_probability": None if not f else f[5],
                        "ready": x.get("ready"), "book": x.get("book")}
                if x["t"] < 295:
                    pay = {s: q[s] - c for s in (UP, DOWN)}
                    fl2 = min(pay[light] + qq * (1 - px), pay[OTHER[light]] - qq * px)
                    t1 = tail[n_ + 1]["t"] if n_ + 1 < len(tail) else 300.0
                    reached = any(b is not None and x["t"] < t <= t1 and
                                  (D(str(a_)) if sd == UP else 1 - D(str(b))) <= px for t, b, a_ in rows)
                    for crit, hit in (("restore_pre_cycle_floor", fl2 >= f0), ("both_positive", fl2 > 0)):
                        if hit:
                            quo[crit][0] += 1
                            if reached:
                                quo[crit][1] += 1
                                if quo[crit][2] is None:
                                    quo[crit][2] = {"t": x["t"], "side": sd, "price": str(px), "qty": str(qq),
                                                    "floor_after": str(fl2), "reason": why}
            elif stage == "ADMITTED":
                w["decisions"]["ADMITTED"] += 1
                k = next((j for j, e in enumerate(sends) if abs(float(e[1]) - x["t"]) < TOL and e[2] == sd
                          and D(e[3]) == px), None)
                if k is None:
                    w["decisions"]["EXECUTOR_VETO"] += 1
                    best = max(best, 2)
                else:
                    cum, oq = D(orders[k][3]), D(orders[k][2])
                    s = "RESTED_UNFILLED" if cum <= 0 else "PARTIAL" if cum < oq else "FULL"
                    w["decisions"][s] += 1
                    best = max(best, ORDER.index(s))
            else:
                w["decisions"]["KEPT_RESTING"] += 1
    w["refused_quotes"] = {k: {"decisions": v[0], "ask_reached": v[1], "first_reached": v[2]} for k, v in quo.items()}
    w["stage"] = ORDER[best]
    qe = {s: sum(D(str(z)) for z in a["inv"][s][:1]) for s in (UP, DOWN)}
    w["ended_equal"] = qe[UP] == qe[DOWN]
    w["final_pay"] = [a["pay_up"], a["pay_down"]]
    w["both_positive_at_end"] = D(str(a["pay_up"])) > 0 and D(str(a["pay_down"])) > 0
    w["completed_cycles"] = a["repair"]["completed_cycles"]
    # HYPOTHETICAL (no order was sent): could buying the whole gap on the light side at an observed price restore
    # both payoffs? `ask` = an executable crossing price (taker fee, formula rounded up to the cent);
    # `bid` = a passive quote that would still need a fill. State = the controller's at its latest decision.
    hyp = {k: {"restore_pre_cycle_floor": None, "both_positive": None} for k in ("ask_lt270", "bid_lt210")}
    uneq = [(x["t"], state(x)) for x in log[ic:] if x["qty"][UP] != x["qty"][DOWN]]
    seen = Counter()
    for t, b, a_ in rows:
        if b is None or t < log[ic]["t"]:
            continue
        cur = next((s for tt, s in reversed(uneq) if tt <= t), None)
        last = next((x for x in reversed(log) if x["t"] <= t), None)
        if cur is None or last is None or last["qty"][UP] == last["qty"][DOWN]:
            continue
        q, c = cur
        light = UP if q[UP] < q[DOWN] else DOWN
        gap = abs(q[UP] - q[DOWN])
        b, a_ = D(str(b)), D(str(a_))
        if not Z < b < a_ < 1:
            continue
        for name, p, fee, lim in (("ask_lt270", a_ if light == UP else 1 - b, None, 270),
                                  ("bid_lt210", b if light == UP else 1 - a_, Z, 210)):
            if t >= lim:
                continue
            fee = taker_fee(gap, p) if fee is None else fee
            fl = max(q.values()) - c - gap * p - fee
            qd = {UP: q[UP], DOWN: q[DOWN]}
            cd = {UP: c, DOWN: Z}
            ok = PA.assess(qd, cd, [PA.Bid(light, gap, p, fee, p, D("0.5"))], limits)[1]
            seen[name] += 1
            for crit, hit in (("restore_pre_cycle_floor", fl >= f0), ("both_positive", fl > 0)):
                if hit and ok and hyp[name][crit] is None:
                    hyp[name][crit] = {"t": t, "price": str(p), "gap": str(gap), "fee": str(fee), "floor_after": str(fl)}
    w["hypothetical"] = hyp
    w["hypothetical_rows_seen"] = dict(seen)
    for k in ("decisions", "reject_reasons", "no_proposal_why"):
        w[k] = dict(w[k])
    return w


def main(argv):
    out = argv[argv.index("--out") + 1]
    rows = json.load(open(argv[argv.index("--rows") + 1]))
    files = [a for a in argv[1:argv.index("--rows")]]
    limits = WW.bound_limits(None)
    ws, n = [], 0
    for f in files:
        for r in json.load(open(f)):
            n += 1
            rw = [(float(t), b, a) for t, b, a in rows[r["key"]]["rows"]]
            w = window(r, rw, limits)
            if w:
                ws.append(w)
    s = {"windows_replayed": n, "charged_fill_windows": len(ws),
         "ended_equal": sum(w["ended_equal"] for w in ws),
         "both_positive_at_end": sum(w["both_positive_at_end"] for w in ws),
         "furthest_stage": dict(Counter(w["stage"] for w in ws)),
         "furthest_stage_settled_sum": {k: str(sum(D(str(w["settled"])) for w in ws if w["stage"] == k))
                                        for k in ORDER},
         "first_rejected_reason": dict(Counter((w["first_rejected"] or {}).get("reason") for w in ws)),
         "first_rejected_floor_change_positive": sum(
             1 for w in ws if w["first_rejected"] and D(w["first_rejected"]["floor_change"]) > 0),
         "first_rejected_ev_negative_floor_up": sum(
             1 for w in ws if w["first_rejected"] and w["first_rejected"]["reason"] == "STANDALONE_EV"
             and D(w["first_rejected"]["floor_change"]) > 0),
         "decision_counts": dict(sum((Counter(w["decisions"]) for w in ws), Counter())),
         "reject_reason_counts": dict(sum((Counter(w["reject_reasons"]) for w in ws), Counter())),
         "no_proposal_counts": dict(sum((Counter(w["no_proposal_why"]) for w in ws), Counter())),
         "hypothetical": {k: {c: sum(1 for w in ws if w["hypothetical"][k][c]) for c in
                              ("restore_pre_cycle_floor", "both_positive")} for k in ("ask_lt270", "bid_lt210")},
         "refused_quotes_windows": {c: {"any": sum(1 for w in ws if w["refused_quotes"][c]["decisions"]),
                                        "ask_reached": sum(1 for w in ws if w["refused_quotes"][c]["ask_reached"])}
                                    for c in ("restore_pre_cycle_floor", "both_positive")},
         "limits": {k: str(v) for k, v in limits.items()}}
    json.dump({"summary": s, "windows": ws}, open(out, "w"), indent=1)
    print(json.dumps(s, indent=1))


if __name__ == "__main__":
    main(sys.argv)
