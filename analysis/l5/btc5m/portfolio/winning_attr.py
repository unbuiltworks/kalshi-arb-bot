"""OFFLINE, MODELED. Attribute altB@0.04 minus stop in windows where stop settled positive and B differs.
Groups are retrospective (formed on settlement); nothing here is a decision input, fill evidence or realized.
  python analysis/l5/btc5m/portfolio/winning_attr.py <trace json>... --rows <rows> --c8 <hist_c8.json> --out <out>
"""
import json
import sys
from collections import Counter
from decimal import ROUND_CEILING, Decimal as D

sys.path.insert(0, ".")
from research import portfolio_accum as PA                      # noqa: E402
from research import portfolio_gap as PG                        # noqa: E402
from src import l5_btc5m_winwin_seed as WW                      # noqa: E402

UP, DOWN, Z = "UP", "DOWN", D(0)
B, BASE, STOP, TOL = "altB@0.04", "selector@0.04", "stop", 0.06
LIM = WW.bound_limits(None)


def d(x):
    return D(str(x))


def split(fills, winner):
    """fills [(side, qty, price)] -> completed pairs margin, terminal unmatched cost and payoff"""
    q = {s: sum((f[1] for f in fills if f[0] == s), Z) for s in (UP, DOWN)}
    c = {s: sum((f[1] * f[2] for f in fills if f[0] == s), Z) for s in (UP, DOWN)}
    m = min(q.values())
    avg = {s: (c[s] / q[s] if q[s] else Z) for s in q}
    margin = m - m * (avg[UP] + avg[DOWN])
    h = UP if q[UP] > q[DOWN] else DOWN
    r = q[h] - m
    return {"matched_qty": m, "completed_margin": margin, "pair_cost": (avg[UP] + avg[DOWN]) if m else None,
            "unmatched_qty": r, "unmatched_side": h if r else None, "unmatched_cost": -r * avg[h],
            "unmatched_payoff": r if (r and h == winner) else Z}


def origin(a, f):
    ts, side, px = f[0], f[1], D(f[3])
    for x in a["trace"]["log"]:
        if abs(x["t"] - ts) < TOL and any(c[0] == side and D(c[1]) == px for c in x["admitted_clips"]):
            al = x.get("alt")
            q = {s: D(x["qty"][s]) for s in (UP, DOWN)}
            st = "FROM_EQUAL" if q[UP] == q[DOWN] else ("REDUCES_GAP" if q[side] < q[UP if side == DOWN else DOWN]
                                                         else "EXTENDS_HEAVY")
            fb = bool(al and al["side"] == side and D(al["price"]) == px)
            return ("FALLBACK_B" if fb else "SELECTOR_ADD") + "|" + st, x
    return "UNKNOWN", None


def why_no_fallback(x):
    """B arm, unequal holdings, selector admitted nothing, light-side fresh bid present, fallback did not fire"""
    q = {s: D(x["qty"][s]) for s in (UP, DOWN)}
    c = {s: D(x["cost"][s]) for s in (UP, DOWN)}
    light = UP if q[UP] < q[DOWN] else DOWN
    fr = [f for f in x.get("fresh") or () if f[0] == light]
    if not fr:
        return None
    if not x.get("ready"):
        return "NOT_READY"
    before = min(PG.payoffs(q, c).values())
    out = set()
    for f in fr:
        b = PA.Bid(f[0], D(f[2]), D(f[1]), D(f[3]), D(f[4]), D(f[5]))
        aft = PG.after_fill(q, c, b)
        if not min(aft.values()) > before:
            out.add("FLOOR_NOT_RAISED")
        elif not min(aft.values()) > 0:
            out.add("NOT_BOTH_POSITIVE_AFTER_FILL")
        else:
            out.add("RESERVE_RISK_OR_PENDING")
    return sorted(out)[-1]


def main(argv):
    out = argv[argv.index("--out") + 1]
    rows = json.load(open(argv[argv.index("--rows") + 1]))
    c8 = json.load(open(argv[argv.index("--c8") + 1]))
    recs = [r for f in argv[1:argv.index("--rows")] for r in json.load(open(f))]
    g = [r for r in recs if d(r[STOP]["settled"]) > 0 and d(r[B]["settled"]) != d(r[STOP]["settled"])]
    ws, tot = [], Counter()
    by_origin, n_origin, pair_costs = Counter(), Counter(), []
    for r in g:
        a, s, bs = r[B], r[STOP], r[BASE]
        n0 = len(s["fills"])
        assert a["fills"][:n0] == s["fills"] or sorted(map(str, a["fills"]))[:0] == [], r["key"]
        extra = [f for f in a["fills"] if f not in s["fills"]]
        assert len(extra) == len(a["fills"]) - n0, r["key"]
        diff = d(a["settled"]) - d(s["settled"])
        fl = [(f[1], d(f[2]), d(f[3])) for f in extra]
        sp = split(fl, r["winner"])
        assert abs(sp["completed_margin"] + sp["unmatched_cost"] + sp["unmatched_payoff"] - diff) < D("0.000001"), \
            (r["key"], sp, diff)
        w = {"key": r["key"], "winner": r["winner"], "stop": s["settled"], "B": a["settled"], "diff": str(diff),
             "fees": "0 (maker)", "fills": [], "split": {k: (str(v) if isinstance(v, D) else v) for k, v in sp.items()}}
        first_fb = None
        for f in extra:
            o, x = origin(a, f)
            contrib = d(f[2]) * ((1 if f[1] == r["winner"] else 0) - d(f[3]))
            by_origin[o] += contrib
            n_origin[o] += 1
            w["fills"].append({"t": f[0], "side": f[1], "qty": f[2], "price": f[3], "origin": o,
                               "settled_contribution": str(contrib),
                               "floor_at_admission": None if x is None else x["floor"],
                               "peak_at_admission": None if x is None else x["peak"]})
            if o.startswith("FALLBACK_B") and first_fb is None:
                first_fb = (f, x)
        # admissions that never filled
        adm = [(x["t"], c, bool(x.get("alt") and x["alt"]["side"] == c[0] and D(x["alt"]["price"]) == D(c[1])))
               for x in a["trace"]["log"] for c in x["admitted_clips"]]
        filled = {(f[1], D(f[3])) for f in extra}
        w["admissions"] = len(adm)
        w["admissions_unfilled"] = {"FALLBACK_B": sum(1 for t, c, fb in adm if fb and (c[0], D(c[1])) not in filled),
                                    "SELECTOR_ADD": sum(1 for t, c, fb in adm if not fb and (c[0], D(c[1])) not in filled)}
        # complements blocked on standalone EV after a profitable opening
        blk = Counter()
        for x in a["trace"]["log"]:
            if x["qty"][UP] == x["qty"][DOWN] or x.get("alt") or x.get("admitted"):
                continue
            k = why_no_fallback(x)
            if k:
                blk[k] += 1
        w["B_unequal_decisions_without_fallback"] = dict(blk)
        w["baseline_light_side_refused_on_standalone_ev"] = sum(
            1 for x in bs["trace"]["log"] if x["qty"][UP] != x["qty"][DOWN] and any(
                f[0] == (UP if D(x["qty"][UP]) < D(x["qty"][DOWN]) else DOWN) and not f[6]
                and not D(f[2]) * (D(f[4]) - D(f[1])) > D(f[3]) for f in x.get("fresh") or ()))
        # HINDSIGHT: did the first fallback fill lock a small gain while a better price came later?
        if first_fb:
            f, x = first_fb
            al = x["alt"]
            p, q, side = D(al["price"]), D(al["qty"]), al["side"]
            later = [(t, (D(str(a_)) if side == UP else 1 - D(str(b)))) for t, b, a_ in rows[r["key"]]["rows"]
                     if b is not None and f[0] + 5 < float(t) < 270 and Z < D(str(b)) < D(str(a_)) < 1]
            best = min(later, key=lambda z: z[1]) if later else None
            fee = Z if not best else (D("0.11") * q * best[1] * (1 - best[1])).quantize(D("0.01"), rounding=ROUND_CEILING)
            w["first_fallback"] = {"t": f[0], "side": side, "price": str(p), "qty": str(q),
                                   "floor_gain_locked": str(D(al["floor_after_if_filled"]) - D(al["floor_before"])),
                                   "later_min_ask_before_270": None if not best else [best[0], str(best[1])],
                                   "hindsight_extra_if_crossed_at_later_min_ask_after_taker_fee":
                                       None if not best else str(q * (p - best[1]) - fee)}
        if sp["pair_cost"] is not None:
            pair_costs.append(sp["pair_cost"])
        for k in ("completed_margin", "unmatched_cost", "unmatched_payoff"):
            tot[k] += sp[k]
        tot["diff"] += diff
        ws.append(w)
    ff = [w["first_fallback"] for w in ws if "first_fallback" in w]
    hx = [D(x["hindsight_extra_if_crossed_at_later_min_ask_after_taker_fee"]) for x in ff
          if x["hindsight_extra_if_crossed_at_later_min_ask_after_taker_fee"] is not None]
    S = {"windows": len(ws), "improved": sum(D(w["diff"]) > 0 for w in ws), "worse": sum(D(w["diff"]) < 0 for w in ws),
         "total": {k: str(v) for k, v in tot.items()},
         "windows_with_terminal_unmatched": sum(1 for w in ws if D(w["split"]["unmatched_qty"]) > 0),
         "terminal_unmatched_side_won": sum(1 for w in ws if D(w["split"]["unmatched_payoff"]) > 0),
         "completed_pair_cost": None if not pair_costs else {
             "n": len(pair_costs), "min": str(min(pair_costs)), "median": str(sorted(pair_costs)[len(pair_costs) // 2]),
             "max": str(max(pair_costs)), "above_1": sum(1 for x in pair_costs if x > 1)},
         "fills_by_origin": {k: {"n": n_origin[k], "settled_contribution": str(by_origin[k])} for k in sorted(n_origin)},
         "admissions_unfilled": {k: sum(w["admissions_unfilled"][k] for w in ws) for k in ("FALLBACK_B", "SELECTOR_ADD")},
         "B_unequal_decisions_without_fallback": dict(sum((Counter(w["B_unequal_decisions_without_fallback"]) for w in ws), Counter())),
         "windows_baseline_light_refused_on_standalone_ev": sum(1 for w in ws if w["baseline_light_side_refused_on_standalone_ev"]),
         "baseline_light_refused_on_standalone_ev_decisions": sum(w["baseline_light_side_refused_on_standalone_ev"] for w in ws),
         "first_fallback": {"windows": len(ff),
                            "floor_gain_locked_median": None if not ff else str(sorted(D(x["floor_gain_locked"]) for x in ff)[len(ff) // 2]),
                            "hindsight_better_executable_later": sum(1 for x in hx if x > 0),
                            "hindsight_extra_sum_where_better": str(sum((x for x in hx if x > 0), Z))}}
    cmp8 = {}
    for wv in c8:
        if wv["window"] in ("0550", "0600"):
            pp = [(f["side"], d(f["qty"]), d(f["price"])) for f in wv["fills"] if f["phase"] == "post_pair"]
            sp = split(pp, wv["winner"])
            cmp8[wv["window"]] = {"post_pair_fills": len(pp), "sequence": [[f[0], str(f[1]), str(f[2])] for f in pp],
                                  **{k: (str(v) if isinstance(v, D) else v) for k, v in sp.items()}}
    S["campaign8_authenticated_fills"] = cmp8
    json.dump({"summary": S, "windows": ws}, open(out, "w"), indent=1)
    print(json.dumps(S, indent=1))


if __name__ == "__main__":
    main(sys.argv)
