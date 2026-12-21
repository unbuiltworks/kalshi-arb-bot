"""OFFLINE. Same measurement at the same moments for Campaign 8 (own orders, recorded book) and the replay
(B arm, modeled): add price + light side's best bid, at first book reach, logged fill / first decision, and
complement placement. First book reach is NOT a venue fill time. Diagnostic only.
  python -I analysis/l5/btc5m/portfolio/cycle_timing.py --c8 <align json> --calib <jsonl>... --replay <trace json>... --out <json>
"""
import importlib.util
import json
import sys
from decimal import Decimal as D
from pathlib import Path

spec = importlib.util.spec_from_file_location("c8a", Path(__file__).with_name("c8_fill_align.py"))
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)
UP, DOWN, ARM = "UP", "DOWN", "altB@0.04"


def med(v):
    v = sorted(v)
    return None if not v else float(v[len(v) // 2])


def dist(v):
    v = [x for x in v if x is not None]
    return {"n": len(v), "median": med(v), "min": None if not v else float(min(v)), "max": None if not v else float(max(v)),
            "below_1": sum(1 for x in v if x < 1), "at_or_above_1": sum(1 for x in v if x >= 1)}


def lbid(w, t_abs, light):
    bk = A.book_at(w, t_abs)
    if bk is None:
        return None, None
    return (bk[1] if light == UP else 1 - bk[2]), t_abs - bk[0]


def c8(align, files):
    W = A.load(files)
    rows = json.load(open(align))["orders"]
    out = []
    for win in sorted({r["window"] for r in rows}):
        w = W[f"cpc-btc-updown-5m-2026-12-14-{win}z"]
        s0 = w["start"]
        rs = [r for r in rows if r["window"] == win]
        ev = sorted([(r["t_fill"], r) for r in rs if r["group"] == "FILLED_TIMED"], key=lambda x: x[0])
        q = {UP: D(0), DOWN: D(0)}
        for tf, r in ev:
            pre_equal = q[UP] == q[DOWN] and q[UP] > 0
            q[r["side"]] += D(r["qty"])
            if not pre_equal:
                continue
            light = DOWN if r["side"] == UP else UP
            px = D(r["px"])
            comp = next((c for c in sorted(rs, key=lambda c: c["t_place"]) if c["side"] == light
                         and c["t_place"] >= tf - 0.01 and c["status"] != "REJECTED"), None)
            reach = r["tol0"]["t_through"] if r["tol0"]["t_through"] is not None else r["tol0"]["t_touch"]
            row = {"window": win, "add_side": r["side"], "add_px": r["px"], "t_add_place": r["t_place"],
                   "t_first_reach": reach, "t_logged_fill": tf,
                   "t_comp_place": None if comp is None else comp["t_place"],
                   "comp_px": None if comp is None else comp["px"],
                   "comp_filled": None if comp is None else comp["group"] == "FILLED_TIMED"}
            for name, t in (("first_reach", reach), ("logged_fill", tf), ("comp_place", row["t_comp_place"])):
                if t is None:
                    continue
                b, age = lbid(w, s0 + t, light)
                if b is not None:
                    row["sum_at_" + name] = str(px + b)
                    row["book_age_s_at_" + name] = round(age, 3)
            out.append(row)
    return out


def replay(files):
    out = []
    for f in files:
        for r in json.load(open(f)):
            log = r[ARM]["trace"]["log"]
            ev = [e for e in r[ARM]["trace"]["ev"] if e[0] == "SEND"]
            prev = None
            for i, x in enumerate(log):
                q = {s: D(x["qty"][s]) for s in (UP, DOWN)}
                if q[UP] == q[DOWN]:
                    prev = x
                    continue
                if prev is None or i == 0 or D(log[i - 1]["qty"][UP]) != D(log[i - 1]["qty"][DOWN]):
                    continue
                light = UP if q[UP] < q[DOWN] else DOWN
                heavy = DOWN if light == UP else UP
                dq = q[heavy] - D(prev["qty"][heavy])
                if dq <= 0 or x.get("book") in (None, ["None", "None"]):
                    continue
                px = (D(x["cost"][heavy]) - D(prev["cost"][heavy])) / dq
                b0 = D(x["book"][0]) if light == UP else 1 - D(x["book"][1])
                row = {"key": r["key"], "add_side": heavy, "add_px": str(px.quantize(D("0.0001"))),
                       "t_first_decision": x["t"], "sum_at_first_decision": str(px + b0)}
                send = next((e for e in ev if e[2] == light and float(e[1]) >= x["t"] - 0.06), None)
                if send is not None:
                    d = min(log, key=lambda y: abs(y["t"] - float(send[1])))
                    if abs(d["t"] - float(send[1])) < 0.06 and d.get("book"):
                        b1 = D(d["book"][0]) if light == UP else 1 - D(d["book"][1])
                        row.update(t_comp_place=float(send[1]), comp_px=send[3], sum_at_comp_place=str(px + b1))
                out.append(row)
    return out


def main(argv):
    def arg(k):
        i = argv.index(k) + 1
        j = next((n for n in range(i, len(argv)) if argv[n].startswith("--")), len(argv))
        return argv[i:j]
    c = c8(arg("--c8")[0], arg("--calib"))
    p = replay(arg("--replay"))
    fl = lambda v: [None if x is None else D(x) for x in v]
    S = {"campaign_8": {
            "cycles": len(c), "with_complement_placed": sum(1 for x in c if x["t_comp_place"] is not None),
            "sum_at_first_reach": dist(fl(x.get("sum_at_first_reach") for x in c)),
            "sum_at_logged_fill": dist(fl(x.get("sum_at_logged_fill") for x in c)),
            "sum_at_comp_place": dist(fl(x.get("sum_at_comp_place") for x in c)),
            "s_first_reach_to_logged_fill": dist([x["t_logged_fill"] - x["t_first_reach"] for x in c if x["t_first_reach"] is not None]),
            "s_logged_fill_to_comp_place": dist([x["t_comp_place"] - x["t_logged_fill"] for x in c if x["t_comp_place"] is not None]),
            "book_age_s_at_comp_place": dist([x.get("book_age_s_at_comp_place") for x in c])},
         "replay_B_12_13_dec": {
            "cycles": len(p), "with_complement_sent": sum(1 for x in p if "t_comp_place" in x),
            "sum_at_first_decision": dist(fl(x["sum_at_first_decision"] for x in p)),
            "sum_at_comp_place": dist(fl(x.get("sum_at_comp_place") for x in p)),
            "s_first_decision_to_comp_place": dist([x["t_comp_place"] - x["t_first_decision"] for x in p if "t_comp_place" in x])}}
    json.dump({"summary": S, "campaign_8_cycles": c}, open(arg("--out")[0], "w"), indent=1)
    print(json.dumps(S))
    for x in c:
        if x["window"] in ("0550", "0600"):
            print(x["window"], x["add_side"], x["add_px"], "reach", x["t_first_reach"], "fill", x["t_logged_fill"], "comp", x["t_comp_place"], x["comp_px"], x["comp_filled"],
                  "S", x.get("sum_at_first_reach"), x.get("sum_at_logged_fill"), x.get("sum_at_comp_place"))


if __name__ == "__main__":
    main(sys.argv)
