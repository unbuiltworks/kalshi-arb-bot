#!/usr/bin/env python3
"""Q2/Q4: sequential two-sided inventory (OPEN -> EXTEND -> COMPLETE) on the paired tapes.

    python3 scripts/rn1_inventory/inv_q2.py design OUT.json
    python3 scripts/rn1_inventory/inv_q2.py fwd TAPE.jsonl SETTLE.json OUT.json T_CUT

SIMULATED: 1-share clips, maker bids under the BACK queue model (il_sim.buy_fill), optional taker
completion (IOC at the decision ask, executed at the first sample >= decision + 1 s, fee
src/pmus_fees.taker_fee_order theta 0.0695 per fill). Held to settlement at public settlementPx.
P&L is decomposed into matched-pair value and directional residual. Not P&L of ours.

Rules mirror src/pmus_rn1_replica.quotes at d40c7ebc1 (RN1 lane): COMPLETE the lighter side only
at a price <= PAIR_CAP - avg(heavy) (patient), OPEN/EXTEND at touch - depth subject to the
acquisition gate, the unpaired bound and the replenish cooldown; two opening bids must fit
PAIR_CAP together (dearer side stepped down).
"""
import json
import multiprocessing as mp
import os
import random
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inv_sim as V  # noqa: E402

S = V.S
EPS = V.EPS
MK = []
THETA = 0.0695


def gate_fn(name):
    if name == "NOINTL":
        return lambda c: True, lambda c: False
    if name == "CUR":
        p = V.P_CUR(0)
    elif name.startswith("M"):
        a, b = name[1:].split("_")
        p = V.P_MARGIN(float(a) / 100, float(b) / 100, 0)
    elif name.startswith("RND"):
        rng = random.Random(int(name.split(":")[2]))
        pp = float(name.split(":")[1])
        return (lambda c: rng.random() < pp), (lambda c: False)
    else:
        raise ValueError(name)
    return p["place"], p["pull"]


def sim(m, cfg):
    T, n, tick = m["t"], len(m["t"]), m["tick"]
    place_ok, pull_ok = gate_fn(cfg["gate"])
    pcap, U, cool, depth = cfg["pcap"], cfg["unp"], cfg["cool"], cfg["depth"]
    pos = {"YES": 0.0, "NO": 0.0}
    cost = {"YES": 0.0, "NO": 0.0}
    fees = 0.0
    rest = {"YES": None, "NO": None}
    last_fill = {"YES": -1e18, "NO": -1e18}
    prev_ok = None
    log = []
    max_unp_usd = 0.0
    taker_pending = None
    for i in range(n):
        if S._left_open(m, i):
            rest = {"YES": None, "NO": None}
            prev_ok = None
            taker_pending = None
            continue
        if not m["ok"][i]:
            continue
        t = T[i]
        # ---- taker completion executes here (IOC at limit, displayed size only)
        if taker_pending is not None and t >= taker_pending["t_exec"] - EPS:
            sd, lim, q = taker_pending["side"], taker_pending["limit"], taker_pending["q"]
            asks = S.book(m, i, sd)[1]
            sh, cash, fl, _w = S.walk(asks, q, lim, buy=True)
            if sh > EPS:
                f = S.fee(fl, THETA)
                pos[sd] += sh
                cost[sd] += cash
                fees += f
                log.append({"t": t, "side": sd, "q": sh, "px": cash / sh, "role": "TAKER_COMPLETE",
                            "fee": f})
                last_fill[sd] = t
            taker_pending = None
        # ---- maker fills / cancels
        for sd in V.SIDES:
            r = rest[sd]
            if r is None or prev_ok is None or t < r["live_t"] - EPS:
                continue
            if not r["started"]:
                r["started"] = True
                r["A"] = S.size_at(S.book(m, i, sd)[0], r["P"])
                continue
            b0, b1 = S.book(m, prev_ok, sd), S.book(m, i, sd)
            f, r["A"], thr = S.buy_fill(r["P"], r["A"], r["q"] - r["filled"], b0, b1,
                                        S.dvol(m, prev_ok, i), False)
            if f > EPS:
                r["filled"] += f
                pos[sd] += f
                cost[sd] += f * r["P"]
                bb = b1[0][0][0] if b1[0] else 0.0
                log.append({"t": t, "side": sd, "q": f, "px": r["P"], "role": r["role"],
                            "cls": "PT" if (thr or bb < r["P"] - EPS) else "Q", "fee": 0.0})
                if r["filled"] >= r["q"] - 1e-6:
                    rest[sd] = None
                    last_fill[sd] = t
        for sd in V.SIDES:
            r = rest[sd]
            if r is not None and r["cancel_t"] is not None and t >= r["cancel_t"] - EPS:
                if r["filled"] > EPS:
                    last_fill[sd] = t
                rest[sd] = None
        prev_ok = i
        hv = "YES" if pos["YES"] > pos["NO"] + EPS else "NO" if pos["NO"] > pos["YES"] + EPS else None
        if hv:
            unp = pos[hv] - pos[S.other(hv)]
            max_unp_usd = max(max_unp_usd, unp * cost[hv] / pos[hv])
        # ---- decisions
        want = {}
        for sd in V.SIDES:
            o = S.other(sd)
            bids, asks = S.book(m, i, sd)
            touch = bids[0][0]
            fs, lo, settled = V.band(m, t, sd)
            ctxd = {"m": m, "t": t, "side": sd, "fs": fs, "lo": lo, "settled": settled,
                    "mid": (bids[0][0] + asks[0][0]) / 2, "tick": tick,
                    "drift": lambda w: None}
            if pos[o] > pos[sd] + EPS:
                avg_o = cost[o] / pos[o]
                ceil_ = int((pcap - avg_o) / tick + 1e-9) * tick
                P = round(min(touch - depth * tick, ceil_), 6)
                need = pos[o] - pos[sd]
                # Q4 selective taker completion: intl says the light side's ask is cheap by theta
                # net of fee AND the pair stays below 1 after the fee
                if cfg.get("taker") and taker_pending is None and fs is not None:
                    ax = asks[0][0]
                    q = min(need, asks[0][1])
                    if q > EPS:
                        fpc = S.fee([(ax, q)], THETA) / q
                        if fs - ax - fpc >= cfg["taker"] - EPS and avg_o + ax + fpc < 1.0 - cfg.get(
                                "taker_pair_margin", 0.0) - EPS:
                            taker_pending = {"side": sd, "limit": ax, "q": q, "t_exec": t + V.LP}
                            if rest[sd] is not None and rest[sd]["cancel_t"] is None:
                                rest[sd]["cancel_t"] = t + V.LC
                            want[sd] = None
                            continue
                want[sd] = {"P": P, "q": min(1.0, need), "role": "complete"} if P > 0 else None
            else:
                ctxd["P"] = round(touch - depth * tick, 6)
                unp_after = pos[sd] + 1.0 - pos[o]
                role = "open" if pos[sd] == 0 else "extend"
                if unp_after > U + EPS:
                    want[sd] = None
                elif not (V.PX_MIN - EPS <= ctxd["P"] <= V.PX_MAX + EPS):
                    want[sd] = None
                elif t - last_fill[sd] < cool - EPS:
                    want[sd] = "cooldown"
                else:
                    want[sd] = {"P": ctxd["P"], "q": 1.0, "role": role, "ctx": ctxd}
        # pair cap on two opening bids
        y, nn = want.get("YES"), want.get("NO")
        if isinstance(y, dict) and isinstance(nn, dict) and y["role"] != "complete" and nn["role"] != "complete":
            while y and nn and y["P"] + nn["P"] > pcap + EPS:
                dear = y if y["P"] >= nn["P"] else nn
                dear["P"] = round(dear["P"] - tick, 6)
                if dear.get("ctx"):
                    dear["ctx"]["P"] = dear["P"]
                if dear["P"] < V.PX_MIN - EPS:
                    if dear is y:
                        want["YES"] = y = None
                    else:
                        want["NO"] = nn = None
        for sd in V.SIDES:
            w = want.get(sd)
            r = rest[sd]
            if r is not None:
                if r["cancel_t"] is not None:
                    continue
                if not isinstance(w, dict) and w != "cooldown":
                    r["cancel_t"] = t + V.LC
                elif isinstance(w, dict) and (abs(w["P"] - r["P"]) > EPS or w["role"] != r["role"]):
                    r["cancel_t"] = t + V.LC
                elif isinstance(w, dict) and w["role"] != "complete" and pull_ok(w["ctx"]):
                    r["cancel_t"] = t + V.LC
                continue
            if not isinstance(w, dict):
                continue
            if w["role"] != "complete" and not place_ok(w["ctx"]):
                continue
            rest[sd] = {"P": w["P"], "q": w["q"], "role": w["role"], "live_t": t + V.LP,
                        "cancel_t": None, "filled": 0.0, "started": False, "A": 0.0}
    # ---- settlement decomposition
    Y = m["Y"]
    pay = {"YES": Y, "NO": 1 - Y}
    mq = min(pos["YES"], pos["NO"])
    avg = {sd: (cost[sd] / pos[sd] if pos[sd] > EPS else 0.0) for sd in V.SIDES}
    pair = mq * (1 - avg["YES"] - avg["NO"])
    resid = sum((pos[sd] - mq) * (pay[sd] - avg[sd]) for sd in V.SIDES)
    total = sum(pos[sd] * pay[sd] - cost[sd] for sd in V.SIDES) - fees
    return {"slug": m["slug"], "fam": m["fam"], "t_first": log[0]["t"] if log else None,
            "pos": pos, "cost": cost, "fees": fees, "pairs": mq,
            "pair_cost": (avg["YES"] + avg["NO"]) if mq > EPS else None,
            "pair_usd": pair, "resid_usd": resid, "total_usd": total - 0.0,
            "deployed": cost["YES"] + cost["NO"], "max_unp_usd": max_unp_usd,
            "fills": len(log), "taker_fills": sum(1 for x in log if x["role"] == "TAKER_COMPLETE"),
            "roles": _roles(log), "pt_share_imb_up": _pt(log), "log": log}


def _roles(log):
    out = {}
    for x in log:
        out[x["role"]] = out.get(x["role"], 0.0) + x["q"]
    return out


def _pt(log):
    rows = [x for x in log if x["role"] in ("open", "extend") and "cls" in x]
    q = sum(x["q"] for x in rows)
    return None if q <= 0 else sum(x["q"] for x in rows if x["cls"] == "PT") / q


def grid():
    out = []
    for gate in ("NOINTL", "CUR", "M2_1", "M3_2"):
        for pcap in (0.97, 0.96):
            for unp in (1.0, 2.0, 4.0):
                for cool in (60.0, 300.0):
                    out.append({"gate": gate, "pcap": pcap, "unp": unp, "cool": cool, "depth": 0})
    for gate in ("NOINTL", "CUR", "M2_1"):
        for th in (0.02, 0.03):
            out.append({"gate": gate, "pcap": 0.97, "unp": 2.0, "cool": 60.0, "depth": 0, "taker": th})
    return out


def name(c):
    s = "%s|pc%.2f|u%g|cd%d|d%d" % (c["gate"], c["pcap"], c["unp"], c["cool"], c["depth"])
    if c.get("taker"):
        s += "|TK%g" % (100 * c["taker"])
    return s


def _job(a):
    idx, c = a
    m = MK[idx]
    r = sim(m, c)
    tk = []
    for x in r.pop("log"):
        if x["role"] != "TAKER_COMPLETE":
            continue
        pay = m["Y"] if x["side"] == "YES" else 1 - m["Y"]
        mo = {}
        for h in (30, 300):
            v = V.mark(m, x["t"], x["side"], h)
            mo[h] = None if v is None else v - x["px"] - x["fee"] / x["q"]
        tk.append({"slug": m["slug"], "q": x["q"], "settled": pay - x["px"] - x["fee"] / x["q"],
                   "mo": mo, "t": x["t"]})
    r["tk"] = tk
    return r


def summarize(rows, mh, boundary=None):
    def agg(rs):
        tot = sum(r["total_usd"] for r in rs)
        dep = sum(r["deployed"] for r in rs)
        prs = sum(r["pairs"] for r in rs)
        return {"markets_traded": sum(1 for r in rs if r["fills"]), "total_usd": round(tot, 4),
                "pair_usd": round(sum(r["pair_usd"] for r in rs), 4),
                "resid_usd": round(sum(r["resid_usd"] for r in rs), 4),
                "fees_usd": round(sum(r["fees"] for r in rs), 4),
                "deployed_usd": round(dep, 3), "usd_per_usd": round(tot / dep, 4) if dep else None,
                "pairs": round(prs, 2),
                "avg_pair_cost": round(sum(r["pair_cost"] * r["pairs"] for r in rs if r["pair_cost"]) / prs, 4)
                if prs else None,
                "unpaired_end_sh": round(sum(abs(r["pos"]["YES"] - r["pos"]["NO"]) for r in rs), 2),
                "max_unp_usd_p90": _pct([r["max_unp_usd"] for r in rs if r["fills"]], 0.9),
                "taker_fills": sum(r["taker_fills"] for r in rs)}
    o = agg(rows)
    tk = [x for r in rows for x in r.get("tk", [])]
    if tk:
        g = {}
        for x in tk:
            g.setdefault(x["slug"], []).append(x)
        o["taker_complete_fill_value"] = {
            "fills": len(tk), "markets": len(g),
            "settled_c_net_fee": [None if v is None else round(v, 3) for v in V.boot_ci(
                g, lambda rs: V.wmean(rs, lambda x: 100 * x["settled"]))],
            "mo30_c_net_fee": [None if v is None else round(v, 3) for v in V.boot_ci(
                g, lambda rs: V.wmean(rs, lambda x: None if x["mo"][30] is None else 100 * x["mo"][30]))],
            "mo300_c_net_fee": [None if v is None else round(v, 3) for v in V.boot_ci(
                g, lambda rs: V.wmean(rs, lambda x: None if x["mo"][300] is None else 100 * x["mo"][300]))]}
    o["usd_per_mh"] = round(o["total_usd"] / mh, 4) if mh else None
    full, lo, hi = V.boot_ci({r["slug"]: [r] for r in rows}, lambda rs: sum(x["total_usd"] for x in rs) / mh)
    o["usd_per_mh_ci"] = [round(x, 4) if x is not None else None for x in (full, lo, hi)]
    if boundary is not None:
        o["H1"] = agg([r for r in rows if r["t_first"] is not None and r["t_first"] < boundary])
        o["H2"] = agg([r for r in rows if r["t_first"] is not None and r["t_first"] >= boundary])
    return o


def _pct(xs, q):
    xs = sorted(xs)
    return None if not xs else round(xs[min(len(xs) - 1, int(q * len(xs)))], 3)


def main():
    global MK
    mode = sys.argv[1]
    t0 = time.time()
    if mode == "design":
        out_fn = sys.argv[2]
        data = V.load_design(os.environ.get("IL_CACHE", "/tmp"))
        settle = json.load(open(os.path.join(V.REPO, "reports/evidence/rn1_g1_taker_20261205/settlements.json")))
    elif mode == "fwd":
        tape, settle_fn, out_fn, t_cut = sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5])
        data = V.load_fwd(tape, t_cut)
        settle = json.load(open(settle_fn)).get("markets") or {}
    else:
        raise SystemExit(__doc__)
    MK, dropped, boundary = S.prepare(data, settle, latmax=15.0)
    mh = sum(V.hours(m) for m in MK)
    print("prepared", len(MK), round(mh, 1), flush=True)
    cfgs = grid() if not os.environ.get("INV_Q2_ONLY") else \
        [c for c in grid() if name(c) in os.environ["INV_Q2_ONLY"].split(",")]
    res = {"label": "SIMULATED inventory replay (maker BACK queue, optional taker completion); not P&L",
           "markets": len(MK), "market_hours": round(mh, 2), "boundary": boundary, "configs": {}}
    with mp.Pool(int(os.environ.get("INV_PROCS", "4"))) as pool:
        for c in cfgs:
            rows = pool.map(_job, [(i, c) for i in range(len(MK))])
            res["configs"][name(c)] = summarize(rows, mh, boundary)
            o = res["configs"][name(c)]
            print(name(c), json.dumps({k: o[k] for k in ("total_usd", "pair_usd", "resid_usd", "fees_usd",
                                                          "pairs", "avg_pair_cost", "usd_per_mh_ci",
                                                          "unpaired_end_sh", "taker_fills")}), flush=True)
    res["runtime_s"] = round(time.time() - t0, 1)
    json.dump(res, open(out_fn, "w"), indent=1)


if __name__ == "__main__":
    main()
