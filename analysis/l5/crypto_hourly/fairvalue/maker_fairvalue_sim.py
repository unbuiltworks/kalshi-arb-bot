"""Independent fair-value maker accumulation replay (no pair completion).
THEORETICAL -- book state only; fills are MODELLED, never P&L.

Policy: at each book snapshot, for each market compute the spot/vol fair
probability p (driftless normal on log price; sigma = past-only EWMA of 1-min
log returns from fetch_index_history.py, tail scale c). If p - best_bid >= E
rest a maker bid at best_bid (join, never improve); if best_offer - p >= E
rest a maker NO bid at 1 - best_offer. Hold every fill to settlement.
Conservative fill: an order is filled only if a LATER snapshot within TTL
shows the opposite side trading THROUGH our price by >= 1 tick (offer <=
price - 0.01 for a YES bid). 'touch' variant (offer <= price) is optimistic.
One resting order per market and side; 1 contract per fill; maker fee 0,
maker rebate 0 (unverified), rewards 0 (no paid crypto row).
Usage: maker_fairvalue_sim.py HISTDIR OUTCOMES.json OUT.json DATASET...
DATASET = old:<dir> (2026-11-28/29 updown captures) | new:<dir> (ladder capture)"""
import gzip, json, math, sys, bisect, datetime as dt
from statistics import NormalDist
N = NormalDist(); HL = 24 * 60
hist, outf, outp = sys.argv[1], sys.argv[2], sys.argv[3]
OUT = json.load(open(outf))   # slug -> settlement value (float) or {"yes":0/1}
def rows(p):
    try:
        for x in gzip.open(p, "rt"):
            if x.strip(): yield json.loads(x)
    except (EOFError, json.JSONDecodeError): return
def iso(s): return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
SIG = {}
for a in ("btc", "eth", "sol", "xrp"):
    px = {int(t): v for t, v in json.load(gzip.open(f"{hist}/{a}.json.gz", "rt"))["1M"]}
    ts = sorted(px); lam = 0.5 ** (1 / HL); v = None; tt, ss = [], []
    for x, y in zip(ts, ts[1:]):
        if y - x != 60: continue
        r = math.log(px[y] / px[x]); v = r * r if v is None else lam * v + (1 - lam) * r * r
        tt.append(y); ss.append(math.sqrt(v))
    SIG[a] = (tt, ss)
def sigma(a, t):
    tt, ss = SIG[a]; i = bisect.bisect_right(tt, t) - 1; return ss[max(i, 0)]
def asset(slug):
    for a in ("btc", "eth", "sol", "xrp"):
        if f"-{a}-" in slug or slug.startswith(a + "-"): return a
def yes_outcome(m, S):
    k = m["kind"]
    if k == "updown": return 1.0 if S >= m["ptb"] else 0.0
    if k == "above": return 1.0 if S >= m["K"] else 0.0
    lo, hi = m.get("L"), m.get("U")
    return 1.0 if (lo is None or S >= lo) and (hi is None or S <= hi) else 0.0
def fair(m, S, t, c):
    tau = (m["T"] - t) / 60
    if tau <= 0: return None
    s = sigma(m["a"], t) * c * math.sqrt(tau)
    P = lambda K: 1 - N.cdf(math.log(K / S) / s)
    if m["kind"] == "updown": return P(m["ptb"])
    if m["kind"] == "above": return P(m["K"])
    lo, hi = m.get("L"), m.get("U")
    return (P(lo) if lo else 1.0) - (P(hi + 0.005) if hi else 0.0)
def spot_series(path):
    sp = {}
    for r in rows(path):
        if "c" in r:
            for ts, cl, _ in r["c"]: sp.setdefault(r["a"], {})[int(ts)] = float(cl)
        else:
            for s in r["d"].get("series", []):
                for cdl in s["candles"]: sp.setdefault(r["a"], {})[int(cdl["timestamp"])] = float(cdl["close"])
    return {a: (sorted(d), [d[k] for k in sorted(d)]) for a, d in sp.items()}
def spot(SP, a, t):
    tt, vv = SP[a]; i = bisect.bisect_right(tt, t) - 1
    return vv[i] if i >= 0 and t - tt[i] < 30 else None
def lvl(x):
    return (float(x[0]), float(x[1])) if isinstance(x, list) else (float(x["px"]["value"]), float(x["qty"]))
snaps = {}; META = {}
for ds in sys.argv[4:]:
    kind, d = ds.split(":", 1)
    SP = spot_series(f"{d}/index_1s.jsonl.gz")
    if kind == "old":
        for r in rows(f"{d}/mkt.jsonl.gz"):
            if r.get("ptb") and r.get("we"):
                META[r["slug"]] = {"kind": "updown", "ptb": float(r["ptb"]), "T": iso(r["we"]), "a": asset(r["slug"]),
                                   "fam": "updown-1h" if "-1h-" in r["slug"] else "updown-1d"}
    else:
        for r in rows(f"{d}/markets.jsonl.gz"):
            ap = r.get("apt") or {}; s = r["slug"]
            if s in META or not ap.get("windowEnd"): continue
            mt = ap.get("marketType", ""); m = {"T": iso(ap["windowEnd"]), "a": asset(s)}
            hz = ap.get("horizon") or ("hourly" if "-1h-" in s else "daily")
            if "UP_DOWN" in mt:
                if not ap.get("priceToBeat"): continue
                pt = ap["priceToBeat"]; m.update(kind="updown", ptb=float(pt["value"] if isinstance(pt, dict) else pt), fam="updown-" + ("1h" if "-1h-" in s else "1d"))
            elif "ABOVE" in mt:
                m.update(kind="above", K=float(ap["strike"]["value"]), fam="above-" + hz)
            elif "RANGE" in mt:
                lo, hi = ap.get("rangeLower"), ap.get("rangeUpper")
                g = lambda v: float(v["value"] if isinstance(v, dict) else v) if v else None
                m.update(kind="range", L=g(lo), U=g(hi), fam="range-" + hz)
            else: continue
            META[s] = m
    for r in rows(f"{d}/books.jsonl.gz"):
        s = r.get("slug")
        if s not in META or not r.get("bids") or not r.get("offers"): continue
        a = META[s]["a"]; S = spot(SP, a, r["t"])
        if S is None: continue
        b = max(lvl(v)[0] for v in r["bids"]); o = min(lvl(v)[0] for v in r["offers"])
        snaps.setdefault(s, []).append((r["t"], b, o, S))
def run(E, c, ttl, through, min_left):
    fills = []
    for s, L in snaps.items():
        m = META[s]; y = OUT.get(s)
        if y is None: continue
        y = float(y["yes"]) if isinstance(y, dict) else yes_outcome(m, float(y))
        L.sort(); busy = {"Y": -1, "N": -1}
        for i, (t, b, o, S) in enumerate(L):
            if m["T"] - t < min_left: break
            p = fair(m, S, t, c)
            if p is None: continue
            for side, edge, px in (("Y", p - b, b), ("N", o - p, 1 - o)):
                if edge < E or t < busy[side] or px <= 0.0 or px >= 1: continue
                for t2, b2, o2, S2 in L[i + 1:]:
                    if t2 - t > ttl or m["T"] - t2 < 60: break
                    hit = (o2 <= b - through) if side == "Y" else (b2 >= o + through)
                    if hit:
                        p2 = fair(m, S2, t2, c)
                        pay = (y if side == "Y" else 1 - y) - px
                        fills.append({"slug": s, "fam": m["fam"], "side": side, "t": t, "px": px, "p_sig": p if side == "Y" else 1 - p,
                                      "p_fill": (p2 if side == "Y" else 1 - p2) if p2 is not None else None, "pay": pay,
                                      "win": s.rsplit("-", 1)[0] if m["kind"] != "updown" else s})
                        busy[side] = t2; break
                else:
                    busy[side] = t + ttl
    return fills
def summ(F):
    if not F: return {"fills": 0}
    n = len(F); pay = [f["pay"] for f in F]; mu = sum(pay) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in pay) / max(n - 1, 1))
    wins = {}
    for f in F: wins[f["win"]] = wins.get(f["win"], 0) + f["pay"]
    return {"fills": n, "windows": len(wins), "mean_pay": round(mu, 4), "sum_pay": round(sum(pay), 2),
            "se_naive": round(sd / math.sqrt(n), 4),
            "edge_at_signal": round(sum(f["p_sig"] - f["px"] for f in F) / n, 4),
            "edge_at_fill": round(sum((f["p_fill"] or 0) - f["px"] for f in F if f["p_fill"] is not None) / n, 4),
            "pos_windows": sum(v > 0 for v in wins.values())}
res = {"labels": "THEORETICAL -- modelled maker fills on BOOK STATE ONLY; never P&L",
       "markets_with_books": len(snaps), "markets_with_outcome": sum(s in OUT for s in snaps), "runs": {}}
for c in (1.0, 1.15):
    for E in (0.03, 0.05, 0.08, 0.12):
        for through, tag in ((0.01, "through"), (0.0, "touch")):
            F = run(E, c, 120, through, 120); key = f"c{c}_E{E}_{tag}"
            fams = sorted({f["fam"] for f in F})
            res["runs"][key] = {"all": summ(F), **{fm: summ([f for f in F if f["fam"] == fm]) for fm in fams}}
            a = res["runs"][key]["all"]; print(key, a)
json.dump(res, open(outp, "w"), indent=1)
