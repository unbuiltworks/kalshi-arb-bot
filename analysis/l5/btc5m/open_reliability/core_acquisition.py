"""CORE ACQUISITION + COMPONENT MATRIX census on the recorded BTC5m windows (OFFLINE; SIMULATED; not venue evidence;
no live parity). Arms are pre-registered in PREREG.md (addenda 1 and 2) -- written before this script produced a result.

Conventions
  * windows / t0: the windows the production controller opened in replay_open.py P0 and its opening second
    (file given as argv[2]: {slug: t0}); ALL91: first step second >= 5 with a two-sided book, both asks in 0.05..0.95.
  * maker fills: open_admission_v2/study.py Leg -- THROUGH (a trade strictly through the price, or the book crosses)
    or QUEUE (THROUGH, or volume at the price exceeds the size resting there at placement + 0.5); live from the second
    after placement (1 s latency).
  * taker fills: walk the DISPLAYED levels of the recorded top-5 book for the whole quantity (no fill if it does not
    clear). IDEAL = the decision second's book. REAL = the book one second later, price + 1 tick.
  * fee per taker order: 0.11 x q x vwap x (1 - vwap), rounded to the NEAREST cent (C103: 0.01 on 0.5 @ 0.39);
    `fee_up` (rounded up, the controller's own conservative check) is carried as a sensitivity.
  * taker decisions are taken on the controller's 5 s step (seconds t0 + 5, t0 + 10, ...); the `_1s` variant decides
    every second (would need an event-driven wake the lane does not use for this). Maker fills are per second.
  * settlement on the recorded outcome. Maker fee 0. No reward or rebate.

  python core_acquisition.py <rec.pkl> <open_t.json> <out.json>     (writes <out>.md next to it)
"""
from __future__ import annotations

import json
import math
import os
import pickle
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "open_admission_v2"))

FEE = 0.11
SIDES = ("UP", "DOWN")
LIM = {"side": 1.20, "exposure": 2.00, "unmatched": 0.40, "loss": 0.50}
TAKER_DEADLINE = 120


# ------------------------------------------------------------------ pure helpers (pinned by the test)
def fee_nearest(q, p):
    return math.floor(FEE * q * p * (1 - p) * 100 + 0.5 + 1e-9) / 100.0


def fee_up(q, p):
    return math.ceil(FEE * q * p * (1 - p) * 100 - 1e-9) / 100.0


def breakeven_complete(one_leg_loss_per_share):
    """Max all-in pair cost at which completing a one-legged core beats leaving it: completing settles at
    1 - c per share for certain; leaving it settles at -one_leg_loss_per_share in expectation."""
    return 1.0 + one_leg_loss_per_share


def breakeven_method(net_a, opened, q):
    """Max all-in pair cost at which a core that is two-sided in every opened window matches method A's net."""
    return 1.0 - net_a / (opened * q)


def boot(vals, n=2000, seed=7):
    rnd = random.Random(seed)
    k = len(vals)
    if not k:
        return None
    sums = [sum(vals[rnd.randrange(k)] for _ in range(k)) for _ in range(n)]
    m = sum(sums) / n
    return math.sqrt(sum((x - m) ** 2 for x in sums) / (n - 1))


def levels(bk, side):
    if side == "UP":
        return sorted(bk[5].items())
    return sorted((round(1 - p, 2), sz) for p, sz in bk[4].items())


def take(R, w, s, side, q, real):
    """A crossing BUY of q on `side` decided at second s -> {px, fee, fee_up} or None."""
    s2 = s + 1 if real else s
    if s2 > 299:
        return None
    bk = w["book"][s2]
    if not R.two_sided(bk):
        return None
    got, spend = 0.0, 0.0
    for px, sz in levels(bk, side):
        if not 0 < px < 1:
            continue
        t_ = min(sz, q - got)
        got += t_
        spend += t_ * px
        if got >= q - 1e-9:
            break
    if got < q - 1e-9:
        return None
    px = spend / got + (0.01 if real else 0.0)
    px = min(px, 0.99)
    return {"px": px, "fee": fee_nearest(q, px), "fee_up": fee_up(q, px)}


def bid_of(bk, side):
    return bk[0] if side == "UP" else round(1 - bk[1], 2)


def ask_of(bk, side):
    return bk[1] if side == "UP" else round(1 - bk[0], 2)


# ------------------------------------------------------------------ core methods
def specs():
    out = {"A_mm_cap0.98": {"mode": "on_fill", "cap": 0.98}, "B_taker_both_t0": {"mode": "taker_t0", "cap": None}}
    for cap in (1.00, 1.02, 1.04, 1.06, 1.10, None):
        out["C_mm_cap%s" % ("none" if cap is None else "%.2f" % cap)] = {"mode": "on_fill", "cap": cap}
    for n in (5, 10, 20):
        for cap in (1.02, 1.06, None):
            out["D_mm%ds_cap%s" % (n, "none" if cap is None else "%.2f" % cap)] = {"mode": "after_n", "n": n,
                                                                                    "cap": cap}
        for which in ("cheap", "dear"):
            out["E_%s_taker_t0_mk%ds" % (which, n)] = {"mode": "e", "n": n, "which": which, "cap": None}
    return out


def run_core(R, S, w, tbs, t0, spec, model, real, q, cad=5):
    bk0 = w["book"][t0]
    px = S.open_px(bk0)
    if px is None:
        return None
    filled, legs, pend = {}, {}, []
    mode = spec["mode"]
    if mode == "taker_t0":
        pend = list(SIDES)
    elif mode == "e":
        a = {s: ask_of(bk0, s) for s in SIDES}
        first = min(SIDES, key=lambda s: a[s]) if spec["which"] == "cheap" else max(SIDES, key=lambda s: a[s])
        pend = [first]
        other = "DOWN" if first == "UP" else "UP"
        legs[other] = S.Leg(other, int(round(bid_of(bk0, other) * 100)) - 2, t0, bk0)
    else:
        legs = {s: S.Leg(s, px[s], t0, bk0) for s in SIDES}
    cap = spec.get("cap")
    one = {"t": None, "usd": 0.0, "secs": 0}

    def cross(s, want):
        qs = {x: take(R, w, s, x, q, real) for x in want}
        if any(v is None for v in qs.values()):
            return False
        allin = sum(v["px"] + v["fee"] / q for v in filled.values()) + sum(v["px"] + v["fee"] / q
                                                                          for v in qs.values())
        if len(filled) + len(want) == 2 and cap is not None and allin > cap + 1e-9:
            return False
        for x, v in qs.items():
            filled[x] = dict(v, t=s, taker=True)
            legs.pop(x, None)
        return True

    if pend:
        if cross(t0, pend):
            pend = []
    for s in range(t0 + 1, 300):
        for x, leg in list(legs.items()):
            if x not in filled and leg.step(s, w["book"][s], tbs[s], model):
                filled[x] = {"px": leg.px / 100.0, "fee": 0.0, "fee_up": 0.0, "t": s, "taker": False}
        if len(filled) == 2:
            break
        if len(filled) == 1:
            one["secs"] += 1
            if one["t"] is None:
                one["t"] = s
                one["usd"] = next(iter(filled.values()))["px"] * q
        if s > t0 + TAKER_DEADLINE or (s - t0) % cad:
            continue
        unf = [x for x in SIDES if x not in filled]
        want = []
        if pend:
            want = [x for x in pend if x in unf]
        elif mode == "on_fill" and len(filled) == 1:
            want = unf
        elif mode in ("after_n", "e") and s >= t0 + spec["n"]:
            want = unf
        if want and cross(s, want):
            pend = []
    return {"filled": filled, "one": one, "open_px": px}


def core_row(w, res, q):
    f = res["filled"]
    cost = sum(v["px"] * q + v["fee"] for v in f.values())
    cost_up = sum(v["px"] * q + v["fee_up"] for v in f.values())
    pay = q if w["outcome"] in f else 0.0
    two = len(f) == 2
    return {"n_filled": len(f), "two": two, "net": pay - cost, "net_feeup": pay - cost_up,
            "pair": (cost / q) if two else None, "fees": sum(v["fee"] for v in f.values()),
            "taker_legs": sum(1 for v in f.values() if v["taker"]),
            "t_done": max(v["t"] for v in f.values()) if two else None,
            "one_usd": res["one"]["usd"], "one_secs": res["one"]["secs"],
            "taker_loss": (cost - q) if two and any(v["taker"] for v in f.values()) else None}


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else None


def core_summary(rows, base, slugs, q):
    """rows / base: {slug: core_row or None(unopened)} over all 91 slugs."""
    def net(r):
        return 0.0 if r is None else r["net"]
    op = [r for r in rows.values() if r is not None]
    pairs = [r["pair"] * 100 for r in op if r["two"]]
    nets = [net(rows[s]) for s in slugs]
    diff = [net(rows[s]) - net(base[s]) for s in slugs]
    h = len(slugs) // 2
    tl = [r["taker_loss"] for r in op if r["taker_loss"] is not None]
    return {"opened": len(op), "two_sided": sum(r["two"] for r in op),
            "one_leg": sum(r["n_filled"] == 1 for r in op), "unfilled": sum(r["n_filled"] == 0 for r in op),
            "pair_mean_c": round(sum(pairs) / len(pairs), 2) if pairs else None,
            "pair_p10_c": pct(pairs, 0.1), "pair_med_c": pct(pairs, 0.5), "pair_p90_c": pct(pairs, 0.9),
            "pair_max_c": max(pairs) if pairs else None,
            "pair_over_098": sum(1 for r in op if r["two"] and r["taker_legs"] and r["pair"] > 0.98 + 1e-9),
            "pair_over_100": sum(1 for x in pairs if x > 100 + 1e-6),
            "taker_orders": sum(r["taker_legs"] for r in op), "taker_fees": round(sum(r["fees"] for r in op), 2),
            "max_core_loss_usd": round(max(tl), 3) if tl else 0.0,
            "net": round(sum(nets), 3), "se": round(boot(nets), 3),
            "net_feeup": round(sum(0.0 if rows[s] is None else rows[s]["net_feeup"] for s in slugs), 3),
            "diff": round(sum(diff), 3), "diff_se": round(boot(diff), 3),
            "h1_diff": round(sum(diff[:h]), 3), "h2_diff": round(sum(diff[h:]), 3),
            "h1_net": round(sum(nets[:h]), 3), "h2_net": round(sum(nets[h:]), 3),
            "worst": round(min(nets), 3), "max_one_leg_usd": round(max((r["one_usd"] for r in op), default=0), 3),
            "mean_one_leg_secs": round(sum(r["one_secs"] for r in op) / max(1, len(op)), 1),
            "median_t_done": pct([r["t_done"] for r in op if r["two"]], 0.5)}


# ------------------------------------------------------------------ continuous two-sided quoting (C4 / C5)
def limits_ok(inv, add):
    """inv: {side: [qty, cost]}; add: [(side, qty, price)] assumed filled. -> (ok, binding)."""
    q = {s: inv[s][0] for s in SIDES}
    c = {s: inv[s][1] for s in SIDES}
    for s, qq, p in add:
        q[s] += qq
        c[s] += qq * p
    for s in SIDES:
        if c[s] > LIM["side"] + 1e-9:
            return False, "PER_SIDE"
    if c["UP"] + c["DOWN"] > LIM["exposure"] + 1e-9:
        return False, "EXPOSURE"
    h = "UP" if q["UP"] >= q["DOWN"] else "DOWN"
    ex = abs(q["UP"] - q["DOWN"])
    if ex > 1e-9 and ex * c[h] / q[h] > LIM["unmatched"] + 1e-9:
        return False, "UNMATCHED"
    if c["UP"] + c["DOWN"] - min(q.values()) > LIM["loss"] + 1e-9:
        return False, "WINDOW_LOSS"
    return True, None


def run_quote(R, S, w, tbs, t0, model, k, qc, rule, taker_x, q_core=0.5):
    core = {}
    for s in SIDES:
        r = take(R, w, t0, s, q_core, True)
        if r is None:
            return None
        core[s] = r
    inv = {s: [q_core, core[s]["px"] * q_core + core[s]["fee"]] for s in SIDES}
    core_cost = inv["UP"][1] + inv["DOWN"][1]
    lots = {s: [(core[s]["px"], q_core)] for s in SIDES}
    bid0 = {s: bid_of(w["book"][t0], s) for s in SIDES}
    rest = {}
    fills, blocked = [], {}
    bought = {"maker": {s: 0.0 for s in SIDES}, "taker": {s: 0.0 for s in SIDES}}
    fees = 0.0
    for s in range(t0 + 2, 300):
        bk = w["book"][s]
        for x, (leg, p) in list(rest.items()):
            if leg.step(s, bk, tbs[s], model):
                inv[x][0] += qc
                inv[x][1] += qc * p
                lots[x].append((p, qc))
                bought["maker"][x] += qc
                fills.append({"side": x, "t": s, "px": p, "win": 1.0 if w["outcome"] == x else 0.0,
                              "fallen": bool(R.two_sided(bk) and bid_of(bk, x) < bid0[x] - 1e-9)})
                del rest[x]
        if (s - t0) % 5 or not R.two_sided(bk):
            continue
        if s > 270:
            rest.clear()
            continue
        qu, qd = inv["UP"][0], inv["DOWN"][0]
        ex = abs(qu - qd)
        hv = None if ex < 0.01 else ("UP" if qu > qd else "DOWN")
        lt = None if hv is None else ("DOWN" if hv == "UP" else "UP")
        if taker_x is not None and hv is not None:
            qq = min(ex, qc)
            r = take(R, w, s, lt, qq, True)
            if r is not None and lots[hv][-1][0] + r["px"] + r["fee"] / qq <= taker_x + 1e-9 \
                    and limits_ok(inv, [(lt, qq, r["px"] + r["fee"] / qq)])[0]:
                inv[lt][0] += qq
                inv[lt][1] += qq * r["px"] + r["fee"]
                lots[lt].append((r["px"], qq))
                bought["taker"][lt] += qq
                fees += r["fee"]
                rest.pop(lt, None)
                qu, qd = inv["UP"][0], inv["DOWN"][0]
                ex = abs(qu - qd)
                hv = None if ex < 0.01 else ("UP" if qu > qd else "DOWN")
                lt = None if hv is None else ("DOWN" if hv == "UP" else "UP")
        want = {}
        for x in SIDES:
            kk = k
            if hv is not None and x == hv:
                if rule == "R1" and lots[hv][-1][0] + bid_of(bk, lt) > 1.00 + 1e-9:
                    blocked["R1_PAIR"] = blocked.get("R1_PAIR", 0) + 1
                    continue
                if rule == "R2" and ex >= qc - 1e-9:
                    blocked["R2_IMBALANCE"] = blocked.get("R2_IMBALANCE", 0) + 1
                    continue
            if hv is not None and x == lt and rule == "R2" and ex >= qc - 1e-9:
                kk = max(0, k - 1)
            p = round(bid_of(bk, x) - 0.01 * kk, 2)
            if p < 0.01 or p >= ask_of(bk, x):
                continue
            ok, why = limits_ok(inv, [(x, qc, p)])
            if not ok:
                blocked[why] = blocked.get(why, 0) + 1
                continue
            want[x] = p
        if len(want) == 2 and not limits_ok(inv, [(x, qc, p) for x, p in want.items()])[0]:
            drop = hv if hv is not None else max(want, key=lambda x: want[x])
            blocked["JOINT"] = blocked.get("JOINT", 0) + 1
            del want[drop]
        for x in SIDES:
            if x not in want:
                rest.pop(x, None)
            elif x not in rest or abs(rest[x][1] - want[x]) > 1e-9:
                rest[x] = (S.Leg(x, int(round(want[x] * 100)), s, bk), want[x])
    qu, qd = inv["UP"][0], inv["DOWN"][0]
    cost = inv["UP"][1] + inv["DOWN"][1]
    m = min(qu, qd)
    out = w["outcome"]
    pay = inv[out][0] if out in inv else 0.0
    hv = "UP" if qu >= qd else "DOWN"
    ex = abs(qu - qd)
    avg = {s: inv[s][1] / inv[s][0] for s in SIDES}
    un_res = ex * ((1.0 if out == hv else 0.0) - avg[hv])
    return {"net": pay - cost, "core_net": q_core - core_cost, "qty": {s: inv[s][0] for s in SIDES},
            "bought": bought, "matched": m, "pair_cost": avg["UP"] + avg["DOWN"], "unmatched": ex,
            "unmatched_result": un_res, "fees": fees, "fills": fills, "blocked": blocked,
            "max_cost": cost}


def quote_summary(res, slugs):
    def g(s, key, d=0.0):
        return d if res.get(s) is None else res[s][key]
    op = [r for r in res.values() if r is not None]
    nets = [g(s, "net") for s in slugs]
    acc = [g(s, "net") - g(s, "core_net") for s in slugs]
    h = len(slugs) // 2
    nf = sum(len(r["fills"]) for r in op)
    return {"windows": len(op), "net": round(sum(nets), 3), "se": round(boot(nets), 3),
            "core_net": round(sum(g(s, "core_net") for s in slugs), 3),
            "accum": round(sum(acc), 3), "accum_se": round(boot(acc), 3),
            "accum_h1": round(sum(acc[:h]), 3), "accum_h2": round(sum(acc[h:]), 3),
            "worst": round(min(nets), 3), "maker_fills": nf,
            "maker_qty": round(sum(sum(r["bought"]["maker"].values()) for r in op), 2),
            "taker_qty": round(sum(sum(r["bought"]["taker"].values()) for r in op), 2),
            "taker_fees": round(sum(r["fees"] for r in op), 2),
            "mean_qty_side": round(sum(r["qty"]["UP"] + r["qty"]["DOWN"] for r in op) / (2 * max(1, len(op))), 3),
            "matched_mean": round(sum(r["matched"] for r in op) / max(1, len(op)), 3),
            "pair_cost_mean_c": round(100 * sum(r["pair_cost"] * r["matched"] for r in op)
                                      / max(1e-9, sum(r["matched"] for r in op)), 2),
            "unmatched_qty": round(sum(r["unmatched"] for r in op), 2),
            "unmatched_result": round(sum(r["unmatched_result"] for r in op), 3),
            "max_cost": round(max((r["max_cost"] for r in op), default=0), 3),
            "blocked": {k: sum(r["blocked"].get(k, 0) for r in op)
                        for k in sorted({k for r in op for k in r["blocked"]})}}


def adverse(res):
    cells = {}
    for r in res.values():
        if r is None:
            continue
        for f in r["fills"]:
            v = f["win"] - f["px"]
            tb = "0-60" if f["t"] < 60 else "60-120" if f["t"] < 120 else "120-180" if f["t"] < 180 else "180-270"
            for key in ("ALL", "side:%s" % f["side"], "t:%s" % tb, "fallen" if f["fallen"] else "not_fallen",
                        ("fallen|t:%s" % tb) if f["fallen"] else ("not_fallen|t:%s" % tb)):
                cells.setdefault(key, []).append((v, f["px"], f["win"]))
    out = {}
    for k, xs in sorted(cells.items()):
        n = len(xs)
        m = sum(x[0] for x in xs) / n
        sd = math.sqrt(sum((x[0] - m) ** 2 for x in xs) / max(1, n - 1))
        out[k] = {"n": n, "mean_px_c": round(100 * sum(x[1] for x in xs) / n, 1),
                  "win_rate": round(sum(x[2] for x in xs) / n, 3), "edge_c": round(100 * m, 2),
                  "se_c": round(100 * sd / math.sqrt(n), 2)}
    return out


def main():
    import recorded as R
    import study as S
    with open(sys.argv[1], "rb") as fh:
        ws_all = pickle.load(fh)
    ws = {w["slug"]: w for w in R.complete(ws_all)}
    open_t = {k: int(float(v)) for k, v in json.load(open(sys.argv[2])).items()}
    slugs = sorted(ws)
    tbs = {s: S.trades_by_sec(ws[s]) for s in slugs}
    out = {"n_windows": len(slugs), "opened": len(open_t), "core": {}, "quote": {}, "adverse": {}, "breakeven": {}}
    sp = specs()
    for q in (0.5, 5.0):
        for model in ("THROUGH", "QUEUE"):
            for real, cad in ((False, 5), (True, 5), (True, 1)):
                tag = ("REAL" if real else "IDEAL") + ("" if cad == 5 else "_1s")
                rows = {}
                for name, spec in sp.items():
                    rows[name] = {}
                    for s in slugs:
                        r = None
                        if s in open_t:
                            res = run_core(R, S, ws[s], tbs[s], open_t[s], spec, model, real, q, cad)
                            r = None if res is None else core_row(ws[s], res, q)
                        rows[name][s] = r
                for name in sp:
                    key = "q%s|%s|%s|%s" % (q, model, tag, name)
                    out["core"][key] = core_summary(rows[name], rows["A_mm_cap0.98"], slugs, q)
                if q == 0.5:
                    a = rows["A_mm_cap0.98"]
                    ol = [r for r in a.values() if r is not None and r["n_filled"] == 1]
                    na = sum(r["net"] for r in a.values() if r is not None)
                    n_open = sum(1 for r in a.values() if r is not None)
                    loss = -sum(r["net"] for r in ol) / (len(ol) * q) if ol else None
                    out["breakeven"]["%s|%s" % (model, tag)] = {
                        "A_net": round(na, 3), "A_one_leg": len(ol),
                        "one_leg_loss_per_share": None if loss is None else round(loss, 4),
                        "complete_beats_one_leg_up_to": None if loss is None else round(breakeven_complete(loss), 4),
                        "two_sided_always_matches_A_at": round(breakeven_method(na, n_open, q), 4)}
    # ---- component matrix: core = REAL-B in the opened windows, and in every window (ALL91)
    t_all = {}
    for s in slugs:
        for t in range(5, 300, 5):
            bk = ws[s]["book"][t]
            if R.two_sided(bk) and all(0.05 <= ask_of(bk, x) <= 0.95 for x in SIDES):
                t_all[s] = t
                break
    for scope, tmap in (("OPENED71", open_t), ("ALL91", t_all)):
        for model in ("THROUGH", "QUEUE"):
            for k in (1, 2, 3):
                for qc in (0.25, 0.50):
                    for rule in ("R0", "R1", "R2"):
                        for x in (None, 0.98, 1.00, 1.02):
                            res = {s: (run_quote(R, S, ws[s], tbs[s], tmap[s], model, k, qc, rule, x)
                                       if s in tmap else None) for s in slugs}
                            key = "%s|%s|k%d|q%.2f|%s|%s" % (scope, model, k, qc, rule,
                                                             "C4" if x is None else "C5@%.2f" % x)
                            out["quote"][key] = quote_summary(res, slugs)
                            if x is None and rule == "R0" and qc == 0.50:
                                out["adverse"]["%s|%s|k%d" % (scope, model, k)] = adverse(res)
    out["t_all91"] = len(t_all)
    with open(sys.argv[3], "w") as fh:
        json.dump(out, fh, indent=1)


if __name__ == "__main__":
    main()
