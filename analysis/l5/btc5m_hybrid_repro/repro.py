"""BTC5m maker-hybrid reproduction + stress test (OFFLINE). See PREREGISTRATION.md.

usage (repo root): python3 analysis/l5/btc5m_hybrid_repro/repro.py [UNTOUCHED_TAPE.jsonl.gz]
Writes aggregates only to analysis/l5/btc5m_hybrid_repro/result.json.
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import random
import statistics as st
import sys
import zlib

sys.path[:0] = [".", "analysis/l5/btc5m_hybrid_act", "analysis/l5/calibration",
                "analysis/l5/btc5m_hybrid"]
import econ as E  # noqa: E402

OUT = "analysis/l5/btc5m_hybrid_repro/result.json"
ADV = 0.0233
BAND = 0.05
MAXLOSS_CLIPS = 2.0
CAP = 6


# ---------------------------------------------------------------- part A: original model audit
def orig_per_window(windows, outs, base, q, seeds, arms, adv=E.ADV):
    """Same RNG scheme as econ.evaluate; returns per-window mean over seeds."""
    old = E.ADV
    E.ADV = adv
    ms = sorted(windows)
    per = {a: [[0.0, 0] for _ in ms] for a in arms}
    for sd in range(seeds):
        rng = random.Random(sd)
        P = dict(base)
        for x in ("UP", "DOWN"):
            k, n = base["k_" + x]
            P["p_" + x] = rng.betavariate(k + 1, n - k + 1)
        P["joint"] = min(max(rng.gauss(E.JOINT[0], (E.JOINT[2] - E.JOINT[1]) / 3.92), 0.9), 1.4)
        P["adv"] = max(0.0, rng.gauss(E.ADV[0], (E.ADV[2] - E.ADV[1]) / 3.92))
        for a in ("HOLD", "STRADDLE", "MAKER_HYBRID", "TAKER_HYBRID"):   # keep rng order
            for j, m in enumerate(ms):
                r = E.run(a, windows[m], outs[m], P, q,
                          random.Random(zlib.crc32(('%d|%s|%s' % (sd, m, a)).encode())))
                if a in per:
                    per[a][j][0] += r["net"] / seeds
                    per[a][j][1] += r["fills"] / seeds
    E.ADV = old
    return ms, per


# ---------------------------------------------------------------- part B: path-conditional sim
def sides(r):
    b, a = r["bid"], r["ask"]
    return {"UP": (b, a), "DOWN": (round(1 - a, 4), round(1 - b, 4))}


def filled(model, c, nxt):
    bid, ask = nxt
    if model == "STRICT":
        return ask <= c + 1e-9
    if model == "TOUCH_PROXY":
        return ask <= c + 1e-9 or bid < c - 1e-9
    return bid <= c + 1e-9            # OPT


def fee(px, q):
    return E.fee(px, q)


def sim(arm, rows, out_up, q, model):
    inv = {"UP": [], "DOWN": []}      # (raw price, qty, fee)
    acts = []                          # (robust marginal value, incremental downside) for UNIFIED
    nt = 0
    done = False
    opened = None
    for i in range(len(rows) - 1):
        r, r2 = rows[i], rows[i + 1]
        s, s2 = sides(r), sides(r2)
        mid = (r["bid"] + r["ask"]) / 2
        n = {x: sum(z[1] for z in inv[x]) for x in inv}
        avg = {x: (sum(z[0] * z[1] for z in inv[x]) / n[x]) if n[x] else None for x in inv}
        posts, takes = [], []
        if arm == "LIVE_SIM_APPROX":
            if done or r["t"] > 295:
                break
            if opened is None and r["t"] <= 270:
                posts = [(x, s[x][0]) for x in ("UP", "DOWN")]
            elif opened is not None:
                y = "DOWN" if opened == "UP" else "UP"
                c = round(min(0.96 - avg[opened], s[y][1] - 0.01), 2)
                if c > 0:
                    posts = [(y, c)]
        else:
            if r["t"] > 270:
                break
            for x, y in (("UP", "DOWN"), ("DOWN", "UP")):
                bid, ask = s[x]
                if n[x] >= CAP * q - 1e-9 or bid <= 0:
                    continue
                fx = mid if x == "UP" else 1 - mid
                if arm == "STRADDLE":
                    posts.append((x, bid)); continue
                if arm in ("MAKER_HYBRID", "TAKER_HYBRID"):
                    if n[x] - n[y] >= 2 * q - 1e-9:
                        pass
                    else:
                        comp = n[y] > n[x] + 1e-9 and avg[y] is not None and bid + avg[y] + ADV < 1
                        if fx - bid - ADV > 0 or comp:
                            posts.append((x, bid))
                    if arm == "TAKER_HYBRID" and not takes:
                        f = fee(ask, q) / q
                        compl = n[y] > n[x] + 1e-9 and ask + avg[y] + f < 1
                        ent = n[x] - n[y] < q and fx - ask - f > E.MARGIN_T
                        if compl or ent:
                            takes.append((x, ask))
                    continue
                # UNIFIED: robust marginal value of +q of x
                def robust(price, extra):
                    lo = []
                    for p in (mid - BAND, mid + BAND):
                        nu = n["UP"] + (q if x == "UP" else 0); nd = n["DOWN"] + (q if x == "DOWN" else 0)
                        lo.append(nu * p + nd * (1 - p))
                    lo0 = [n["UP"] * p + n["DOWN"] * (1 - p) for p in (mid - BAND, mid + BAND)]
                    return min(lo) - min(lo0) - q * price - extra
                cost = sum(z[0] * z[1] + z[2] for v in inv.values() for z in v)
                def worst_after(price, f):
                    nu = n["UP"] + (q if x == "UP" else 0); nd = n["DOWN"] + (q if x == "DOWN" else 0)
                    return min(nu, nd) - cost - q * price - f
                vm = robust(bid, ADV * q)
                if vm > 0 and worst_after(bid, 0) >= -MAXLOSS_CLIPS * q:
                    posts.append((x, bid)); acts.append((vm, worst_after(bid, 0)))
                    continue
                f = fee(ask, q)
                vt = robust(ask, f)
                if vt > 0 and worst_after(ask, f) >= -MAXLOSS_CLIPS * q and not takes:
                    takes.append((x, ask)); acts.append((vt, worst_after(ask, f)))
        got = []
        for x, c in posts:
            if filled(model, c, s2[x]):
                got.append((x, c))
        for x, c in got:
            inv[x].append((c, q, 0.0))
        if arm == "LIVE_SIM_APPROX":
            if opened is None and got:
                if len(got) == 2:
                    done = True
                else:
                    opened = got[0][0]
            elif opened is not None and got:
                done = True
        for x, lim in takes:
            px = s2[x][1]
            if px <= lim + 1e-9:
                inv[x].append((px, q, fee(px, q))); nt += 1
    nu, nd = sum(z[1] for z in inv["UP"]), sum(z[1] for z in inv["DOWN"])
    m = min(nu, nd)
    au = sum(z[0] * z[1] for z in inv["UP"]) / nu if nu else 0
    ad = sum(z[0] * z[1] for z in inv["DOWN"]) / nd if nd else 0
    matched = m * (1 - au - ad)
    if nu > nd:
        resid = (nu - nd) * (out_up - au)
    else:
        resid = (nd - nu) * ((1 - out_up) - ad)
    fees = -sum(z[2] for v in inv.values() for z in v)
    turnover = sum(z[0] * z[1] for v in inv.values() for z in v)
    nf = sum(len(v) for v in inv.values())
    return dict(net=matched + resid + fees, matched=matched, resid=resid, fees=fees,
                incentives=0.0, turnover=turnover, fills=nf, taker=nt,
                unmatched=abs(nu - nd), acts=acts)


def boot(xs, seed=7, B=2000):
    r = random.Random(seed)
    b = sorted(st.mean(r.choice(xs) for _ in xs) for _ in range(B))
    return [round(b[int(.025 * B)], 5), round(b[int(.975 * B) - 1], 5)]


def summarize(per, base=None):
    nets = [w["net"] for w in per]
    s = sorted(nets)
    d = dict(n=len(nets), net=round(st.mean(nets), 5), ci95=boot(nets),
             matched=round(st.mean(w["matched"] for w in per), 5),
             resid=round(st.mean(w["resid"] for w in per), 5),
             fees=round(st.mean(w["fees"] for w in per), 5), incentives=0.0,
             fills=round(st.mean(w["fills"] for w in per), 3),
             taker=round(st.mean(w["taker"] for w in per), 3),
             traded=round(st.mean(w["fills"] > 0 for w in per), 3),
             turnover=round(st.mean(w["turnover"] for w in per), 4),
             worst=round(s[0], 4), p1=round(s[int(.01 * len(s))], 4), p5=round(s[int(.05 * len(s))], 4),
             median=round(st.median(nets), 5), p95=round(s[int(.95 * len(s))], 4), best=round(s[-1], 4),
             breakeven_reward_per_window=round(max(0.0, -st.mean(nets)), 5))
    for k in (1, 5, 10):
        d["drop_top%d" % k] = round(st.mean(s[:-k]), 5)
    if base is not None:
        dd = [a["net"] - b["net"] for a, b in zip(per, base)]
        d["paired_vs_LIVE_SIM_APPROX"] = [round(st.mean(dd), 5)] + boot(dd, 9)
    acts = [a for w in per for a in w["acts"]]
    if acts:
        d["unified_actions"] = len(acts)
        d["unified_mean_robust_value"] = round(st.mean(a[0] for a in acts), 5)
        d["unified_mean_worst_after"] = round(st.mean(a[1] for a in acts), 4)
    return d


ARMS = ["STRADDLE", "LIVE_SIM_APPROX", "MAKER_HYBRID", "TAKER_HYBRID", "UNIFIED"]


def compare(windows, outs, q):
    res = {}
    for model in ("STRICT", "TOUCH_PROXY", "OPT"):
        per = {a: [sim(a, windows[m], outs[m], q, model) for m in sorted(windows)] for a in ARMS}
        res[model] = {a: summarize(per[a], None if a == "LIVE_SIM_APPROX" else per["LIVE_SIM_APPROX"])
                      for a in ARMS}
    return res


def nov12():
    w, o = {}, {}
    for m, rows in E.CC.load().items():
        rr = [{"t": r["t_in_window_s"], "bid": r["up"]["bid"], "ask": r["up"]["ask"]}
              for r in rows if r["up"].get("bid") is not None and r["up"].get("ask") is not None]
        w[m] = rr
        o[m] = 1.0 if rows[0]["settled_outcome"] == "UP" else 0.0
    return w, o


def untouched(path):
    by, strike = {}, {}
    for l in gzip.open(path, "rt"):
        r = json.loads(l)
        if r.get("to_beat"):
            strike[r["slug"]] = float(r["to_beat"])
        if r.get("bid") and r.get("ask") and not r.get("closed"):
            by.setdefault(r["slug"], []).append({"t": r["t"], "bid": float(r["bid"]), "ask": float(r["ask"])})
    w, o = {}, {}
    for s, rows in by.items():
        t0 = dt.datetime.strptime(s[-16:-1], "%Y-%m-%d-%H%M")
        nxt = s[:-16] + (t0 + dt.timedelta(minutes=5)).strftime("%Y-%m-%d-%H%M") + "z"
        if nxt in strike and s in strike and len(rows) >= 10:
            rows.sort(key=lambda r: r["t"])
            w[s] = rows
            o[s] = 1.0 if strike[nxt] >= strike[s] else 0.0
    return w, o


def main():
    out = {"labels": "REPLAY / THEORETICAL. Not fills, not realized. Rewards credited: $0."}
    # A. exact parity + original-model audit
    orders, series = E.CAL.load()
    k, beta, _ = E.fit(orders, series)
    base = {"beta": beta, "k_UP": k["UP"], "k_DOWN": k["DOWN"]}
    nov, nout = {}, {}
    for m, rows in E.CC.load().items():
        nov[m] = [{"t": r["t_in_window_s"], "bid": r["up"].get("bid"), "ask": r["up"].get("ask"),
                   "bid_shares": None, "ask_shares": None,
                   "_mid": None if r["up"].get("bid") is None or r["up"].get("ask") is None
                   else (r["up"]["bid"] + r["up"]["ask"]) / 2,
                   "p_up": None if E.CC.pup(r) is None else float(E.CC.pup(r))} for r in rows]
        nout[m] = 1.0 if rows[0]["settled_outcome"] == "UP" else 0.0
    A = {}
    for lab, adv in (("original", E.ADV), ("adv_zero", (0.0, 0.0, 0.0))):
        ms, per = orig_per_window(nov, nout, base, 1.0, 20, ("STRADDLE", "MAKER_HYBRID"), adv)
        A[lab] = {}
        for a in per:
            nets = [x[0] for x in per[a]]
            s = sorted(nets)
            A[lab][a] = dict(net=round(st.mean(nets), 5), ci95=boot(nets),
                             fills=round(st.mean(x[1] for x in per[a]), 3),
                             worst=round(s[0], 4), p5=round(s[int(.05 * len(s))], 4),
                             median=round(st.median(nets), 5),
                             drop_top1=round(st.mean(s[:-1]), 5), drop_top5=round(st.mean(s[:-5]), 5),
                             drop_top10=round(st.mean(s[:-10]), 5),
                             share_positive=round(st.mean(x > 0 for x in nets), 3))
    A["adv_charge_explains"] = {
        a: round(A["adv_zero"][a]["net"] - A["original"][a]["net"], 5) for a in ("STRADDLE", "MAKER_HYBRID")}
    out["A_nov12_original_model_q1"] = A
    # B. path-conditional fills on Nov-12 (exposed tape) and on the untouched tape
    nw, no = nov12()
    out["B_nov12_pathfill"] = {"windows": len(nw), "q1": compare(nw, no, 1.0)}
    if len(sys.argv) > 1:
        uw, uo = untouched(sys.argv[1])
        ms = sorted(uw)
        out["C_untouched"] = {"windows": len(uw), "first": ms[0], "last": ms[-1],
                              "up_share": round(st.mean(uo.values()), 3),
                              "q1": compare(uw, uo, 1.0), "q0.05": compare(uw, uo, 0.05)}
        # chronological halves (stability)
        h = len(ms) // 2
        out["C_untouched"]["halves_q1_TOUCH_PROXY"] = {
            nm: {a: summarize([sim(a, uw[m], uo[m], 1.0, "TOUCH_PROXY") for m in sub])["net"]
                 for a in ARMS} for nm, sub in (("first", ms[:h]), ("second", ms[h:]))}
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1)
    print(json.dumps(out, indent=1)[:200])


if __name__ == "__main__":
    main()
