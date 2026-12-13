"""Diagnostics: (1) opening adverse selection event study, (2) break-even completion counterfactual,
(3) opportunity attribution base vs B, combos and robustness."""
import json, math, os, random, statistics as S, sys
from multiprocessing import Pool
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim, sim2
from run2 import summ, camp

PKL, OUT = sys.argv[1], sys.argv[2]
WS = sim.load(PKL)
H = (5, 15, 30, 60, 120)


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(S.fmean(xs), 4) if xs else None


def val(w, t, side):
    m = w.mid_up(t)
    return None if m is None else (m if side == "UP" else 1 - m)


def bid_side(w, t, side):
    bk = w.book(t)
    if not bk:
        return None
    bu, bd = sim.best(bk)
    return bu if side == "UP" else bd


# ---------------- (1) event study on initial maker fills of the baseline (and variants)
def event_study(cfg):
    rows = []
    for w in WS:
        r = sim2.simulate(w, cfg)
        if not r["fills"]:
            continue
        f = r["fills"][0]
        t, s = f["t"], f["side"]
        o = sim2.other(s)
        v0 = val(w, t, s)
        ob0 = bid_side(w, t, o)
        row = {"w": w.name[-5:], "t": round(t, 1), "side": s, "px": f["px"], "how": f["how"],
               "win": w.up == (s == "UP"), "one_sided_end": r["one_sided"], "net": r["net"]}
        for h in H:
            v = val(w, t + h, s) if t + h <= 300 else None
            row[f"d{h}"] = None if v is None or v0 is None else round(v - v0, 4)
            ob = bid_side(w, t + h, o) if t + h <= 300 else None
            # cost to complete at the opposite best bid at t+h minus at t
            row[f"opp_bid_chg{h}"] = None if ob is None or ob0 is None else round(ob - ob0, 4)
            row[f"pair_at_bid{h}"] = None if ob is None else round(f["px"] + ob, 4)
        v_pre = val(w, max(0.0, t - 15), s)
        row["pre15"] = None if v_pre is None or v0 is None else round(v0 - v_pre, 4)
        rows.append(row)
    return rows


def path(cfg):
    """mean filled-side mid and opposite best bid relative to t_fill, -60..+120 s, 5 s grid."""
    acc = {k: [] for k in range(-60, 121, 5)}
    acco = {k: [] for k in range(-60, 121, 5)}
    accp = {k: [] for k in range(-60, 121, 5)}
    for w in WS:
        r = sim2.simulate(w, cfg)
        if not r["fills"]:
            continue
        f = r["fills"][0]
        t, s = f["t"], f["side"]
        v0 = val(w, t, s)
        for k in acc:
            tt = t + k
            if 0 <= tt <= 300 and v0 is not None:
                v = val(w, tt, s)
                if v is not None:
                    acc[k].append(v - v0)
                ob = bid_side(w, tt, sim2.other(s))
                if ob is not None:
                    acco[k].append(ob)
                    accp[k].append(f["px"] + ob)
    return [{"dt": k, "filled_mid_chg": mean(acc[k]), "opp_best_bid": mean(acco[k]),
             "pair_cost_at_opp_bid": mean(accp[k]), "n": len(acc[k])} for k in acc]


def random_baseline(n_per_w=40, seed=7):
    rnd = random.Random(seed)
    out = {h: [] for h in H}
    for w in WS:
        for _ in range(n_per_w):
            t = rnd.uniform(5, 240)
            s = rnd.choice(("UP", "DOWN"))
            v0 = val(w, t, s)
            for h in H:
                v = val(w, t + h, s) if t + h <= 300 else None
                if v is not None and v0 is not None:
                    out[h].append(v - v0)
    return {h: mean(out[h]) for h in H}


def random_bid_baseline(n_per_w=40, seed=11):
    """drift of a side's value conditional on its BID being touched by a print within 1 s (random times):
    the unconditional 'a bid got hit' baseline."""
    rnd = random.Random(seed)
    out = {h: [] for h in H}
    for w in WS:
        tr = w.trades
        ts = [x[0] for x in tr]
        import bisect
        for _ in range(n_per_w):
            t = rnd.uniform(5, 240)
            i = bisect.bisect_left(ts, t)
            if i >= len(tr):
                continue
            tt, px, q, agg = tr[i]
            s = "UP" if agg == "sell" else "DOWN"   # seller-initiated: UP bid hit; buyer: DOWN bid hit
            v0 = val(w, tt, s)
            for h in H:
                v = val(w, tt + h, s) if tt + h <= 300 else None
                if v is not None and v0 is not None:
                    out[h].append(v - v0)
    return {h: mean(out[h]) for h in H}


# ---------------- (2) completion counterfactual for one-sided states of the baseline
def first_exec(w, side, q, t_place, qm=1.0):
    """earliest time a maker bid on `side` at q placed at t_place fills by the trade-through/queue rule."""
    bk = w.book(t_place)
    levels = bk[1] if side == "UP" else bk[2]
    u = q if side == "UP" else round(1 - q, 6)
    ahead = 0.0
    for p, z in levels:
        if abs(p - u) < 1e-9:
            ahead = z * qm
    for (t, px, qty, agg) in w.trades:
        if t < t_place + sim2.LAT_S or t >= 295:
            continue
        if side == "UP":
            if px < u - 1e-9:
                return t
            if abs(px - u) < 1e-9 and agg != "buy":
                ahead -= qty
                if ahead < 0:
                    return t
        else:
            if px > u + 1e-9:
                return t
            if abs(px - u) < 1e-9 and agg != "sell":
                ahead -= qty
                if ahead < 0:
                    return t
    return None


def completion_cf(cfg):
    out = []
    for w in WS:
        r = sim2.simulate(w, cfg)
        if not r["fills"]:
            continue
        # first one-sided state: first fill time; heavy side and its price
        f = r["fills"][0]
        heavy, t1 = f["side"], f["t"]
        light = sim2.other(heavy)
        qh = f["px"]
        x = None
        row = {"w": w.name[-5:], "heavy": heavy, "t_fill": round(t1, 1), "heavy_px": qh,
               "baseline_one_sided_end": r["one_sided"], "heavy_wins": w.up == (heavy == "UP"),
               "hold_pnl_per_share": round((1.0 if w.up == (heavy == "UP") else 0.0) - qh, 4)}
        for cap in (1.00, 0.98, 0.96):
            q = round(math.floor((cap - qh) * 100 + 1e-6) / 100, 2)
            te = first_exec(w, light, q, t1) if q >= 0.01 else None
            row[f"exec_t_{cap}"] = None if te is None else round(te - t1, 1)
            row[f"lock_pnl_{cap}"] = round(1 - qh - q, 4) if te is not None else None
        out.append(row)
    return out


# ---------------- (3) opportunity attribution
def opportunities(w, clip=0.10, horizon=10.0, pair_cap=0.96):
    """5 s slots where a join-bid maker clip on a side WOULD have filled within `horizon` s, and the
    other side was executable within +-60 s at a price making a pair <= pair_cap (fees 0)."""
    ex = {"UP": {}, "DOWN": {}}
    for k in range(1, 59):
        t = 5.0 * k
        bk = w.book(t)
        if not bk:
            continue
        bu, bd = sim.best(bk)
        for s, q in (("UP", bu), ("DOWN", bd)):
            if q is None or q < 0.01:
                continue
            te = first_exec(w, s, q, t)
            if te is not None and te - t <= horizon:
                ex[s][t] = q
    opp = []
    for s in ("UP", "DOWN"):
        o = sim2.other(s)
        for t, q in ex[s].items():
            if any(abs(t2 - t) <= 60 and q + q2 <= pair_cap + 1e-9 for t2, q2 in ex[o].items()):
                opp.append((t, s, q))
    return sorted(opp)


def attribute(cfg, opps_by_w):
    taken, reasons = 0, {}
    per_w = []
    for w in WS:
        r = sim2.simulate(w, cfg)
        opps = opps_by_w[w.name]
        tk = 0
        for (t, s, q) in opps:
            hit = any(f["side"] == s and t <= f["t"] <= t + 10.0 for f in r["fills"])
            if hit:
                tk += 1
                continue
            lab = r["log"].get(round(t, 3), {})
            st = lab.get("_state") or ""
            own = lab.get(s)
            if t >= cfg.new_cutoff and not (isinstance(own, float)):
                why = "late_cutoff"
            elif isinstance(own, float):
                why = "fixed_price" if own < q - 1e-9 else "queue_or_latency"
            elif "retention" in str(own) or "retention" in st:
                why = "retention"
            elif st in ("lone_leg_wait",) or "complement" in str(own):
                why = "lone_leg_wait"
            elif st in ("one_set_done", "set_resting", "batch_done"):
                why = "one_set_at_a_time"
            elif st.startswith("B:"):
                why = "B_" + (str(own) if own is not None else "none")
            else:
                why = st or "other"
            reasons[why] = reasons.get(why, 0) + 1
        taken += tk
        per_w.append({"w": w.name[-5:], "opps": len(opps), "taken": tk, "net": round(r["net"], 4)})
    return {"opps": sum(len(v) for v in opps_by_w.values()), "taken": taken, "missed": reasons, "per_window": per_w}


def run_combo(item):
    name, kw = item
    cfg = sim2.Cfg(**kw)
    rs = [sim2.simulate(w, cfg) for w in WS]
    out = {"name": name, "cfg": kw, "all": summ(rs)}
    for c in ("c1", "c2", "c3"):
        out[c] = summ([r for r, w in zip(rs, WS) if camp(w) == c])
    out["h1"] = summ(rs[:60])
    out["h2"] = summ(rs[60:])
    out["per_window"] = [round(r["net"], 4) for r in rs]
    return out


if __name__ == "__main__":
    base = sim2.Cfg(ctrl="base")
    res = {}
    res["event_base"] = event_study(base)
    res["path_base"] = path(base)
    res["random_baseline"] = random_baseline()
    res["random_bidhit_baseline"] = random_bid_baseline()
    for nm, cfg in (("offset2", sim2.Cfg(ctrl="base", offset=2)), ("skipfast0.03", sim2.Cfg(ctrl="base", skip_fast=0.03)),
                    ("skipfast0.08", sim2.Cfg(ctrl="base", skip_fast=0.08))):
        res["event_" + nm] = event_study(cfg)
    res["completion_cf"] = completion_cf(base)
    opps = {w.name: opportunities(w) for w in WS}
    res["opp_base"] = attribute(base, opps)
    bbest = sim2.Cfg(ctrl="B", pair_cap=0.96, clip=0.05, swing=0.10, seed=0.5, new_cutoff=210.0)
    res["opp_B"] = attribute(bbest, opps)
    res["opp_B270"] = attribute(sim2.Cfg(ctrl="B", pair_cap=0.96, clip=0.10, swing=0.05, seed=0.75, new_cutoff=270.0), opps)
    res["opp_A"] = attribute(sim2.Cfg(ctrl="A", pair_cap=0.96, clip=0.10, seed=0.75, new_cutoff=270.0), opps)
    # combos
    C = []
    for sf in (0.0, 0.03, 0.05, 0.08):
        for comp in (("existing", 1.0, 30.0), ("defensive", 0.96, 60.0), ("defensive", 0.98, 30.0)):
            for ctl in (dict(ctrl="base"), dict(ctrl="A", pair_cap=0.96, clip=0.10, new_cutoff=270.0),
                        dict(ctrl="B", pair_cap=0.96, clip=0.05, swing=0.10, seed=0.5, new_cutoff=210.0),
                        dict(ctrl="B", pair_cap=0.96, clip=0.10, swing=0.05, new_cutoff=270.0)):
                kw = dict(ctl, skip_fast=sf, comp=comp[0], def_cap=comp[1], def_wait=comp[2])
                nm = f"{ctl['ctrl']}{'' if ctl['ctrl']=='base' else '_'+str(ctl.get('clip'))+'_'+str(int(ctl.get('new_cutoff',210)))}|sf{sf}|{comp[0][:3]}{'' if comp[0]=='existing' else comp[1]}"
                C.append((nm, kw))
    # robustness for the leading candidates
    for sf in (0.03, 0.05, 0.08):
        for fee in (0.0, 0.01):
            for lat in (0.2, 1.0, 2.0):
                C.append((f"robust_base|sf{sf}|fee{fee}|lat{lat}", dict(ctrl="base", skip_fast=sf, fee=fee, _lat=lat)))
    for fee in (0.0, 0.01):
        for lat in (0.2, 1.0, 2.0):
            C.append((f"robust_base|sf0|fee{fee}|lat{lat}", dict(ctrl="base", fee=fee, _lat=lat)))
    for sf in (0.02, 0.04, 0.06, 0.07, 0.10, 0.12):
        C.append((f"sweep_base|sf{sf}", dict(ctrl="base", skip_fast=sf)))
    rows = []
    for nm, kw in C:
        lat = kw.pop("_lat", 0.2)
        sim2.LAT_S = lat
        rows.append(run_combo((nm, kw)))
    sim2.LAT_S = 0.2
    res["combos"] = rows
    json.dump(res, open(OUT, "w"))
    print("ok")
