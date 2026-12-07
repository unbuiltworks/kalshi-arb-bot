"""What separates the BTC5m maker hybrid's winning windows from its losing ones (offline).

Re-uses econ.py's calibrated inputs unchanged (attempt-level maker fill by side, joint
ratio, adverse drift charged once, lag-aware fair, cent-rounded taker fee, theta 0.095).
`trace_run` is econ.run's MAKER_HYBRID branch plus (a) a per-window trace and (b) optional
CAUSAL gates; with no gates it reproduces econ.run exactly (tests assert this).

Split (chronological WITHIN each tape, decided before looking at results):
  TRAIN   = Nov-11/12 tape first 60% of windows (true outcomes) + Dec-04 (MTM last mid;
            also the fill-calibration day)
  HELDOUT = Nov-12 tape last 40% (true outcomes) + Dec-05 (MTM last mid)
Rules are chosen on TRAIN only; every rule tried is reported on HELDOUT (no picking there).

No offensive taker. The only taker modelled is completion-only, notional <= $0.10
(arm HYBRID_TC), as the release completion policy allows.
"""
from __future__ import annotations

import json
import random
import statistics as st
import sys
import zlib

sys.path[:0] = [".", "analysis/l5/btc5m_hybrid_act", "analysis/l5/calibration",
                "analysis/l5/btc5m_hybrid"]
import econ as E               # noqa: E402
import calib_lib as L          # noqa: E402
import calibrate as CAL        # noqa: E402
import compare_controllers as CC  # noqa: E402

OUT = "analysis/l5/btc5m_hybrid_act/winloss_result.json"
SEEDS = 40
TRAIN_FRAC_NOV = 0.6
TC_MAX_NOTIONAL = 0.10

# one-dimensional, monotone candidate rules (all causal); count reported
RULES = {
    "base": {},
    "t_open_max_60": {"t_open_max": 60}, "t_open_max_120": {"t_open_max": 120},
    "t_open_max_180": {"t_open_max": 180}, "t_open_max_240": {"t_open_max": 240},
    "t_open_min_30": {"t_open_min": 30}, "t_open_min_90": {"t_open_min": 90},
    "spread_max_1c": {"spread_max": 0.011}, "spread_max_2c": {"spread_max": 0.021},
    "vol30_max_1t": {"vol30_max": 1.0}, "vol30_max_3t": {"vol30_max": 3.0},
    "vol30_max_6t": {"vol30_max": 6.0},
    "imb_max_1clip": {"imb_max": 1},
    "pair_cap_097": {"pair_cap": 0.97}, "pair_cap_098": {"pair_cap": 0.98},
    "side_cap_1": {"side_cap": 1}, "side_cap_3": {"side_cap": 3},
    "mid_band_30_70": {"mid_lo": 0.30, "mid_hi": 0.70},
    "mid_band_15_85": {"mid_lo": 0.15, "mid_hi": 0.85},
}


def vol30(ok, i):
    """Sum of |delta mid| over the <=30 s before step i, in ticks (causal)."""
    t0 = ok[i]["t"]
    xs = [r["_mid"] for r in ok[:i + 1] if t0 - 30 <= r["t"] <= t0 and r["_mid"] is not None]
    return sum(abs(b - a) for a, b in zip(xs, xs[1:])) / L.TICK


def trace_run(rows, out_up, P, q, rng, G=None, tc=False):
    """MAKER_HYBRID (econ.run) with optional causal gates G and a trace.
    Gates only restrict NON-completing posts (open / extend); completions are never gated."""
    G = G or {}
    inv = {"UP": [], "DOWN": []}
    cash = 0.0; nf = nt = 0; capital = 0.0
    tr = {"fills": [], "max_imb": 0.0, "posts": 0, "gated": 0}
    ok = [r for r in rows if r.get("bid") is not None and r.get("ask") is not None]
    for i, r in enumerate(ok):
        if r["t"] > 270:
            break
        s = E.sides(r)
        mid = r["_mid"]
        pu = r.get("p_up")
        fair_up = mid if pu is None else min(.99, max(.01, mid + P["beta"] * (float(pu) - mid)))
        fair = {"UP": fair_up, "DOWN": 1 - fair_up}
        n = {x: sum(qq for _, qq in inv[x]) for x in inv}
        avg = {x: (sum(p * qq for p, qq in inv[x]) / n[x]) if n[x] else None for x in inv}
        post = []
        v30 = None
        for x, y in (("UP", "DOWN"), ("DOWN", "UP")):
            bid = s[x][0]
            cap = G.get("side_cap", E.CAP_CLIPS)
            if n[x] >= E.CAP_CLIPS * q - 1e-9 or bid <= 0:
                continue
            if n[x] - n[y] >= G.get("imb_max", 2) * q - 1e-9:
                continue
            completes = n[y] > n[x] + 1e-9 and avg[y] is not None and \
                bid + avg[y] + P["adv"] < G.get("pair_cap", 1.0)
            if not (fair[x] - bid - P["adv"] > E.MARGIN_M or completes):
                continue
            if not completes:
                t = r["t"]
                bad = n[x] >= cap * q - 1e-9
                if n["UP"] + n["DOWN"] < 1e-9:      # opening from flat
                    bad |= t > G.get("t_open_max", 1e9) or t < G.get("t_open_min", -1)
                    bad |= (float(r["ask"]) - float(r["bid"])) > G.get("spread_max", 9)
                    bad |= not (G.get("mid_lo", 0) <= mid <= G.get("mid_hi", 1))
                    if "vol30_max" in G:
                        v30 = vol30(ok, i) if v30 is None else v30
                        bad |= v30 > G["vol30_max"]
                if bad:
                    tr["gated"] += 1
                    continue
            post.append(x)
        tr["posts"] += len(post)
        pf = {x: P["p_" + x] for x in post}
        got = set()
        if len(post) == 2:
            pb = min(pf["UP"], pf["DOWN"], P["joint"] * pf["UP"] * pf["DOWN"])
            u = rng.random()
            if u < pb: got = {"UP", "DOWN"}
            elif u < pf["UP"]: got = {"UP"}
            elif u < pf["UP"] + pf["DOWN"] - pb: got = {"DOWN"}
        elif post:
            if rng.random() < pf[post[0]]: got = {post[0]}
        for x in sorted(got):
            px = s[x][0]
            y = "DOWN" if x == "UP" else "UP"
            kind = "complete" if n[y] > n[x] + 1e-9 else ("open" if n[x] + n[y] < 1e-9 else "extend")
            inv[x].append((px + P["adv"], q)); cash -= px * q; nf += 1
            tr["fills"].append({"i": i, "t": r["t"], "side": x, "px": px, "kind": kind,
                                "taker": False})
        if tc and i + 1 < len(ok):          # completion-only taker, notional <= $0.10
            s2 = E.sides(ok[i + 1])
            n = {x: sum(qq for _, qq in inv[x]) for x in inv}
            avg = {x: (sum(p * qq for p, qq in inv[x]) / n[x]) if n[x] else None for x in inv}
            for x, y in (("UP", "DOWN"), ("DOWN", "UP")):
                lim = s[x][1]
                if not (n[y] > n[x] + 1e-9) or lim * q > TC_MAX_NOTIONAL + 1e-12:
                    continue
                if not lim + avg[y] + E.fee(lim, q) / q < G.get("pair_cap", 1.0):
                    continue
                px, depth = s2[x][1], s2[x][2]
                if px > lim + 1e-9 or (depth is not None and depth < q):
                    continue
                f = E.fee(px, q)
                inv[x].append((px + f / q, q)); cash -= px * q + f; nt += 1; nf += 1
                tr["fills"].append({"i": i + 1, "t": ok[i + 1]["t"], "side": x, "px": px,
                                    "kind": "complete", "taker": True})
                break
        nn = {x: sum(qq for _, qq in inv[x]) for x in inv}
        tr["max_imb"] = max(tr["max_imb"], abs(nn["UP"] - nn["DOWN"]) / q)
        capital = max(capital, -cash)
    nu, nd = sum(qq for _, qq in inv["UP"]), sum(qq for _, qq in inv["DOWN"])
    payoff = nu * out_up + nd * (1 - out_up)
    net = payoff - sum(p * qq for p, qq in inv["UP"] + inv["DOWN"])
    um = abs(nu - nd)
    heavy = "UP" if nu > nd else "DOWN"
    um_cost = um * (st.mean(p for p, _ in inv[heavy]) if um > 1e-9 else 0)
    # P&L decomposition: matched pairs vs directional residual
    pairs = min(nu, nd)
    au = sum(p * qq for p, qq in inv["UP"]) / nu if nu else 0
    ad = sum(p * qq for p, qq in inv["DOWN"]) / nd if nd else 0
    matched = pairs * (1 - au - ad) if pairs > 1e-12 else 0.0
    tr.update(nu=nu / q, nd=nd / q, pair_cost=(au + ad) if pairs > 1e-12 else None,
              matched=matched, residual=net - matched, ok=ok)
    return dict(net=net, fills=nf, taker=nt, unmatched=um_cost, capital=capital,
                traded=int(nf > 0)), tr


def features(tr, out_up, q):
    """Per (window, seed) descriptive features of a traded window."""
    ok, fl = tr["ok"], tr["fills"]
    f0 = fl[0]
    i0 = f0["i"]; r0 = ok[i0]
    sgn = 1 if f0["side"] == "UP" else -1
    mids = [(r["t"], r["_mid"]) for r in ok]
    pre = [m for t, m in mids if r0["t"] - 30 <= t <= r0["t"]]
    pus = [(r["t"], r.get("p_up")) for r in ok if r.get("p_up") is not None]
    pre_p = [p for t, p in pus if r0["t"] - 30 <= t <= r0["t"]]
    depth = E.sides(r0)[f0["side"]][2]
    n_by = {"UP": 0, "DOWN": 0}
    for x in fl: n_by[x["side"]] += 1
    return {
        "first_t": f0["t"],
        "n_fills": len(fl),
        "n_extend": sum(x["kind"] == "extend" for x in fl),
        "n_complete": sum(x["kind"] == "complete" for x in fl),
        "replenish": sum(max(0, v - 1) for v in n_by.values()),
        "end_imb": abs(tr["nu"] - tr["nd"]),
        "max_imb": tr["max_imb"],
        "completed": int(min(tr["nu"], tr["nd"]) > 0),
        "pair_cost": tr["pair_cost"],
        "spread0": float(r0["ask"]) - float(r0["bid"]),
        "depth0": depth,
        "mid0_dist50": abs(r0["_mid"] - 0.5),
        "pre_move_signed": sgn * (pre[-1] - pre[0]) if len(pre) > 1 else 0.0,
        "pre_vol_ticks": sum(abs(b - a) for a, b in zip(pre, pre[1:])) / L.TICK,
        "pre_pup_move_signed": sgn * (pre_p[-1] - pre_p[0]) if len(pre_p) > 1 else None,
        "post_move_signed": sgn * (out_up - r0["_mid"]),
        "first_side_won": int((out_up >= 0.5) == (f0["side"] == "UP")),
        "matched_pnl": tr["matched"], "residual_pnl": tr["residual"],
    }


def draw_params(base, sd):
    rng = random.Random(sd)
    P = dict(base)
    for x in ("UP", "DOWN"):
        k, n = base["k_" + x]
        P["p_" + x] = rng.betavariate(k + 1, n - k + 1)
    P["joint"] = min(max(rng.gauss(E.JOINT[0], (E.JOINT[2] - E.JOINT[1]) / 3.92), 0.9), 1.4)
    P["adv"] = max(0.0, rng.gauss(E.ADV[0], (E.ADV[2] - E.ADV[1]) / 3.92))
    return P


def wrng(sd, m, a):
    return random.Random(zlib.crc32(('%d|%s|%s' % (sd, m, a)).encode()))


def simulate(windows, outs, base, q, arm, G=None, seeds=SEEDS):
    """-> {market: [per-seed (result, trace)]}. Same RNG streams as econ.evaluate."""
    res = {}
    for m in sorted(windows):
        res[m] = []
        for sd in range(seeds):
            P = draw_params(base, sd)
            if arm in ("HOLD", "STRADDLE"):
                res[m].append((E.run(arm, windows[m], outs[m], P, q, wrng(sd, m, arm)), None))
            else:
                res[m].append(trace_run(windows[m], outs[m], P, q,
                                        wrng(sd, m, "MAKER_HYBRID"), G, tc=(arm == "HYBRID_TC")))
    return res


def boot(v, n=2000, seed=7):
    r = random.Random(seed)
    b = sorted(st.mean(r.choice(v) for _ in v) for _ in range(n))
    return [round(b[int(.025 * n)], 5), round(b[int(.975 * n) - 1], 5)]


def summarise(sim, ref=None):
    ms = sorted(sim)
    mw = [st.mean(x[0]["net"] for x in sim[m]) for m in ms]
    allw = sorted(x[0]["net"] for m in ms for x in sim[m])
    out = {"windows": len(ms), "mean_usd_per_window": round(st.mean(mw), 5), "ci95": boot(mw),
           "skip_rate": round(1 - st.mean(x[0]["traded"] for m in ms for x in sim[m]), 3),
           "worst_window": round(allw[0], 4), "p5_window": round(allw[int(.05 * len(allw))], 4),
           "peak_capital_usd": round(st.mean(x[0]["capital"] for m in ms for x in sim[m]), 4),
           "fills_per_window": round(st.mean(x[0]["fills"] for m in ms for x in sim[m]), 3)}
    if ref is not None:
        d = [a - st.mean(x[0]["net"] for x in ref[m]) for a, m in zip(mw, ms)]
        out["paired_vs_ref"] = [round(st.mean(d), 5)] + boot(d, seed=9)
    return out


def winloss_table(sim, outs, q):
    """Feature means for winning vs losing traded (window, seed) cells + Spearman with net."""
    rows = []
    for m, cells in sim.items():
        for res, tr in cells:
            if tr and tr["fills"]:
                f = features(tr, outs[m], q); f["net"] = res["net"]; rows.append(f)
    win = [r for r in rows if r["net"] > 1e-12]
    loss = [r for r in rows if r["net"] < -1e-12]
    keys = [k for k in rows[0] if k != "net"] if rows else []

    def mu(rs, k):
        v = [r[k] for r in rs if r[k] is not None]
        return round(st.mean(v), 4) if v else None

    def rank(v):
        o = sorted(range(len(v)), key=lambda i: v[i]); rk = [0.0] * len(v)
        i = 0
        while i < len(o):
            j = i
            while j + 1 < len(o) and v[o[j + 1]] == v[o[i]]: j += 1
            for k in range(i, j + 1): rk[o[k]] = (i + j) / 2
            i = j + 1
        return rk

    def spear(k):
        p = [(r[k], r["net"]) for r in rows if r[k] is not None]
        if len(p) < 10: return None
        a, b = rank([x for x, _ in p]), rank([y for _, y in p])
        ma, mb = st.mean(a), st.mean(b)
        num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
        den = (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** .5
        return round(num / den, 3) if den else None
    return {"cells_traded": len(rows), "wins": len(win), "losses": len(loss),
            "net_sum_wins": round(sum(r["net"] for r in win), 4),
            "net_sum_losses": round(sum(r["net"] for r in loss), 4),
            "features": {k: {"win": mu(win, k), "loss": mu(loss, k), "spearman_net": spear(k)}
                         for k in keys}}


def load_tapes():
    orders, series = CAL.load()
    k, beta, _ = E.fit(orders, series)
    base = {"beta": beta, "k_UP": k["UP"], "k_DOWN": k["DOWN"]}

    def dec(day):
        w, o = {}, {}
        for m, rows in series.items():
            if m.split("-5m-")[1].startswith(day) and len(rows) > 10:
                lm = [r for r in rows if r["_mid"] is not None][-1]
                w[m], o[m] = rows, lm["_mid"]
        return w, o
    nov, nout = {}, {}
    for m, rows in CC.load().items():
        rr = []
        for r in rows:
            b, a = r["up"].get("bid"), r["up"].get("ask")
            pu = CC.pup(r)
            rr.append({"t": r["t_in_window_s"], "bid": b, "ask": a, "bid_shares": None,
                       "ask_shares": None, "_mid": None if b is None or a is None else (b + a) / 2,
                       "p_up": None if pu is None else float(pu)})
        nov[m] = rr
        nout[m] = 1.0 if rows[0]["settled_outcome"] == "UP" else 0.0
    nm = sorted(nov); cut = int(TRAIN_FRAC_NOV * len(nm))
    d4, o4 = dec(CAL.TRAIN_DAY); d5, o5 = dec(CAL.TEST_DAY)
    sub = lambda d, ks: {m: d[m] for m in ks}
    tapes = {
        "train_nov_first60": (sub(nov, nm[:cut]), sub(nout, nm[:cut])),
        "train_dec04_mtm": (d4, o4),
        "heldout_nov_last40": (sub(nov, nm[cut:]), sub(nout, nm[cut:])),
        "heldout_dec05_mtm": (d5, o5),
    }
    return base, tapes, orders


def real_order_stats(orders, sim):
    """Retention / cancels / post-only rejects of the REAL straddle orders per Dec window,
    vs the hybrid's simulated net there (the sim itself has no retention model)."""
    import collections
    per = collections.defaultdict(lambda: {"n": 0, "cancel": 0, "reject": 0, "filled": 0, "life": []})
    for o in orders:
        m = o["market"]
        if m not in sim:
            continue
        p = per[m]; p["n"] += 1
        stt = (o.get("state") or "") + (o.get("venue_state") or "")
        p["filled"] += "FILLED" in stt
        p["reject"] += "REJECT" in stt.upper()
        p["cancel"] += "CANCEL" in stt.upper() or bool(o.get("cancel_requested"))
        a, b = L.ts(o.get("create")), L.ts(o.get("last"))
        if a and b: p["life"].append(b - a)
    rows = []
    for m, p in per.items():
        net = st.mean(x[0]["net"] for x in sim[m])
        rows.append({"net": net, "orders": p["n"], "cancel_share": p["cancel"] / p["n"],
                     "reject_share": p["reject"] / p["n"], "fill_share": p["filled"] / p["n"],
                     "median_life_s": st.median(p["life"]) if p["life"] else None})
    if not rows:
        return {"windows": 0}
    pos = [r for r in rows if r["net"] > 0]; neg = [r for r in rows if r["net"] < 0]

    def mu(rs, k):
        v = [r[k] for r in rs if r[k] is not None]
        return round(st.mean(v), 4) if v else None
    return {"windows": len(rows), "hybrid_pos": len(pos), "hybrid_neg": len(neg),
            "by_sign": {k: {"pos": mu(pos, k), "neg": mu(neg, k)}
                        for k in ("orders", "cancel_share", "reject_share", "fill_share",
                                  "median_life_s")}}


def main(q_list=(0.05, 1.0)):
    base, tapes, orders = load_tapes()
    out = {"split": {k: len(v[0]) for k, v in tapes.items()},
           "rules_tried": len(RULES) - 1, "rules": RULES, "by_q": {}}
    for q in q_list:
        Q = out["by_q"][str(q)] = {"winloss": {}, "rules_train": {}, "heldout": {}}
        sims = {}
        for tn, (w, o) in tapes.items():
            sims[tn] = {"HOLD": simulate(w, o, base, q, "HOLD", seeds=2),
                        "STRADDLE": simulate(w, o, base, q, "STRADDLE"),
                        "MAKER_HYBRID": simulate(w, o, base, q, "MAKER_HYBRID")}
            Q["winloss"][tn] = winloss_table(sims[tn]["MAKER_HYBRID"], o, q)
        Q["real_orders_dec05"] = real_order_stats(orders, sims["heldout_dec05_mtm"]["MAKER_HYBRID"])
        Q["real_orders_dec04"] = real_order_stats(orders, sims["train_dec04_mtm"]["MAKER_HYBRID"])
        # rule screening on TRAIN only (pooled train windows)
        for name, G in RULES.items():
            tr_sim = {}
            for tn in ("train_nov_first60", "train_dec04_mtm"):
                w, o = tapes[tn]
                tr_sim.update(simulate(w, o, base, q, "MAKER_HYBRID", G))
            Q["rules_train"][name] = summarise(tr_sim)
        bt = Q["rules_train"]["base"]["mean_usd_per_window"]
        chosen = max((n for n in RULES if n != "base"),
                     key=lambda n: Q["rules_train"][n]["mean_usd_per_window"])
        Q["chosen_on_train"] = chosen
        Q["chosen_beats_base_on_train"] = Q["rules_train"][chosen]["mean_usd_per_window"] > bt
        # held-out: every rule (no selection here), plus benchmarks
        for tn in ("heldout_nov_last40", "heldout_dec05_mtm"):
            w, o = tapes[tn]
            H = Q["heldout"][tn] = {}
            ref = sims[tn]["MAKER_HYBRID"]
            H["HOLD"] = summarise(sims[tn]["HOLD"])
            H["STRADDLE"] = summarise(sims[tn]["STRADDLE"], ref)
            H["MAKER_HYBRID(base)"] = summarise(ref, sims[tn]["STRADDLE"])
            H["HYBRID_TC(base)"] = summarise(simulate(w, o, base, q, "HYBRID_TC"), ref)
            for name, G in RULES.items():
                if name == "base":
                    continue
                H["rule:" + name] = summarise(simulate(w, o, base, q, "MAKER_HYBRID", G), ref)
            H["rule+TC:" + chosen] = summarise(simulate(w, o, base, q, "HYBRID_TC", RULES[chosen]), ref)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    return out


if __name__ == "__main__":
    o = main()
    for q, Q in o["by_q"].items():
        print("q", q, "chosen", Q["chosen_on_train"])
        for tn, H in Q["heldout"].items():
            print(" ", tn)
            for a, x in H.items():
                print("   %-28s %s" % (a, json.dumps({k: x[k] for k in x if k != "windows"})))
