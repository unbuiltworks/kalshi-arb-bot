#!/usr/bin/env python3
"""SPORTS price-restricted opening arms A-F (OFFLINE, REPLAY/THEORETICAL, pre-registered).

Train = 21 Nov recorded PMUS slate, untouched holdout = 28 Nov.
1) src/sports_winwin_maker configs B and C: RE-SIMULATED. The opening filter runs inside the
   decision loop (path-dependent): a quote on side s is an OPENING when the inventory has no
   deficit on s (inv[other] <= inv[s]); completions (deficit > 0) are never restricted.
   Strict fill model of replay_abcd.py (through-trade, 3 s latency, displayed-size cap).
2) Existing production controller (pmus_directional_backtest LIVE_POL, queue fill model):
   FIRST-ORDER only (market removed if its first fill = opening is outside the range; E scales
   the market P&L by w; F also drops the market if the opened side's mid fell over prior N s).

    python3 analysis/l5/price_restricted_openings/sports_arms.py   (from repo root)
"""
import json, random, statistics as st, sys
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, 'analysis/l5/sports/manual_maker_reference')
import scale_common as SCM  # noqa: E402
import common as C  # noqa: E402
import replay_abcd as R  # noqa: E402
from src import sports_winwin_maker as W  # noqa: E402

OUT = "analysis/l5/price_restricted_openings/sports_results.json"
RANGES = {"B": (41, 60), "C": (41, 70), "D": (41, 80)}
BUCKETS = [(1, 10), (11, 20), (21, 30), (31, 40), (41, 60), (61, 70), (71, 80), (81, 90), (91, 99)]
NS = (15, 30, 60)
NB, NP = 2000, 1000
ORIG = W.decide
CUR = {"t": 0.0, "hist": []}


def bkt(c):
    for lo, hi in BUCKETS:
        if lo <= c <= hi:
            return f"{lo}-{hi}"
    return None


def make_decide(arm, w=None, N=None):
    def dec(cfg, venue, book, inv, resting):
        out = ORIG(cfg, venue, book, inv, resting)
        if arm == "A":
            return out
        mid = (book.yes_bid + book.yes_ask) / 2
        for s in W.SIDES:
            q = out.quotes[s]
            o = "NO" if s == "YES" else "YES"
            if q is None or inv.qty[o] > inv.qty[s]:
                continue                       # completion: never restricted
            c = int(q[0] * 100)
            if arm in RANGES:
                lo, hi = RANGES[arm]
                if not lo <= c <= hi:
                    out.quotes[s] = None
                continue
            ws = w.get(bkt(c), 0.5)
            if arm == "F":
                past = [m for t, m in CUR["hist"] if CUR["t"] - t >= N]
                if past:
                    d = mid - past[-1]
                    own = d if s == "YES" else -d
                    if own < 0:
                        out.quotes[s] = None
                        continue
            qty = (q[1] * D(str(ws))).to_integral_value(rounding="ROUND_FLOOR")
            out.quotes[s] = (q[0], qty) if qty >= 1 else None
        return out
    return dec


def frames_iter(frames):
    CUR["hist"] = []
    for f in frames:
        CUR["t"] = f["t"]
        yield f
        if f.get("yes_bid") is not None and f.get("yes_ask") is not None:
            CUR["hist"].append((f["t"], (f["yes_bid"] + f["yes_ask"]) / 2))
            if len(CUR["hist"]) > 4000:
                CUR["hist"] = CUR["hist"][-2000:]


def run_maker(data, cfg, arm, w=None, N=None):
    fr, meta = data
    W.decide = make_decide(arm, w, N)
    per = []
    try:
        for s, frames in sorted(fr.items()):
            oc = (meta.get(s) or {}).get("outcome_yes")
            if oc is None:
                continue
            feats, marks = [], []
            e, cnt, pd, fd = R.sim(frames_iter(frames), oc, cfg, feats=feats, marks=marks)
            net = float(e["net"]) if cnt["fills"] else 0.0
            # opening fills (first unit per side when flat) and stranded units
            lone = e["lone_units"]
            strand = win_un = 0.0
            pxs = {(sd, t): px for t, sd, px, q in marks}
            open_px = []
            for sd, t0, k in lone:
                px = float(pxs.get((sd, t0), 0))
                won = (oc == 1) == (sd == "YES")
                v = float(k) * ((1 - px) if won else -px)
                if v < 0:
                    strand += v
                else:
                    win_un += v
                open_px.append((px, v, float(k)))
            # capital-seconds: cost held from fill to end of tape (settlement proxy)
            tend = frames[-1]["t"] if frames else 0
            capsec = sum(float(px * q) * (tend - t) for t, sd, px, q in marks)
            # 60 s markout of every fill on own side
            mos = []
            ts = [f["t"] for f in frames]
            import bisect
            for t, sd, px, q in marks:
                i = bisect.bisect_left(ts, t + 60)
                if i < len(frames):
                    f = frames[i]; m = (f["yes_bid"] + f["yes_ask"]) / 2
                    own = m if sd == "YES" else 1 - m
                    mos.append(float(own - px))
            per.append(dict(m=s, net=net, fills=cnt["fills"], strand=strand, win_un=win_un,
                            matched=float(e.get("matched_gross") or 0), capsec=capsec,
                            mo60=st.mean(mos) if mos else None, lone=open_px,
                            pairs=float(e.get("matched_contracts") or 0),
                            pair_profit=float(e.get("matched_gross") or 0)))
    finally:
        W.decide = ORIG
    return per


def e_weights(per_trainA):
    loss, cost = {}, {}
    # stranded loss per opened $ by bucket, from train arm-A lone units; denominator = all lone $
    for p in per_trainA:
        for px, v, k in p["lone"]:
            b = bkt(int(round(px * 100)))
            cost[b] = cost.get(b, 0) + px * k
            if v < 0:
                loss[b] = loss.get(b, 0) - v
    n = {b: sum(1 for p in per_trainA for px, v, k in p["lone"] if bkt(int(round(px * 100))) == b) for b in cost}
    L = {b: loss.get(b, 0) / cost[b] for b in cost if cost[b] > 0}
    ref = L.get("41-60")
    w = {}
    for lo, hi in BUCKETS:
        b = f"{lo}-{hi}"
        if n.get(b, 0) < 30 or ref is None:
            w[b] = 0.5
        else:
            w[b] = 1.0 if L[b] <= 0 else max(0.0, min(1.0, ref / L[b]))
    return w


def summarize(per, base, rng):
    n = len(per)
    nets = [p["net"] for p in per]
    bs = sorted(sum(nets[rng.randrange(n)] for _ in range(n)) / n for _ in range(NB))
    out = dict(n_avail=n, net_per_avail=sum(nets) / n, net_per_avail_ci=[bs[int(.025 * NB)], bs[int(.975 * NB)]],
               stranded_loss=sum(p["strand"] for p in per), winning_unpaired=sum(p["win_un"] for p in per),
               matched_gross=sum(p["matched"] for p in per),
               capital_seconds_per_avail=sum(p["capsec"] for p in per) / n,
               markout60=st.mean([p["mo60"] for p in per if p["mo60"] is not None]) if any(p["mo60"] is not None for p in per) else None,
               fills_per_avail=sum(p["fills"] for p in per) / n,
               traded=sum(1 for p in per if p["fills"]))
    for k, key in (("stranded_loss_ci", "strand"), ("winning_unpaired_ci", "win_un")):
        v = [p[key] for p in per]
        b2 = sorted(sum(v[rng.randrange(n)] for _ in range(n)) / n for _ in range(NB))
        out[k + "_per_avail"] = [b2[int(.025 * NB)], b2[int(.975 * NB)]]
    if base is not None:
        bm = {p["m"]: p for p in base}
        d = [p["net"] - bm[p["m"]]["net"] for p in per]
        bsd = [sum(d[rng.randrange(n)] for _ in range(n)) / n for _ in range(NB)]
        se = st.pstdev(bsd); sd = sorted(bsd)
        # sacrificed profitable pairs: matched contracts lost in markets where A's pairs were profitable
        sacr = sum(max(0.0, bm[p["m"]]["pairs"] - p["pairs"]) for p in per if bm[p["m"]]["pair_profit"] > 0)
        # placebo: zero the net of as many A-traded markets as the arm stopped trading
        k = max(0, sum(1 for p in base if p["fills"]) - out["traded"])
        tradedA = [i for i, p in enumerate(base) if p["fills"]]
        pl = []
        for _ in range(NP):
            idx = rng.sample(tradedA, k) if k <= len(tradedA) else tradedA
            pl.append(-sum(base[i]["net"] for i in idx) / n)
        obs = sum(d) / n
        out["vs_A"] = dict(delta_per_avail=obs, delta_ci=[sd[int(.025 * NB)], sd[int(.975 * NB)]],
                           p_one_sided=(sum(1 for x in bsd if x <= 0) + 1) / (NB + 1), se=se, mde80=2.8 * se,
                           placebo_percentile=sum(1 for x in pl if x < obs) / NP * 100,
                           sacrificed_matched_contracts_in_profitable_markets=sacr)
    return out


def production(data, rng, w, N):
    """FIRST-ORDER on the existing production controller's fills."""
    r = C.run(data, SCM.LIVE_POL, dict(SCM.UNL, keep_fills=True), "queue")
    fr, meta = data
    rows = [x for x in r["rows"] if x["trading_pnl"] is not None]
    res = {}
    for arm in "ABCDEF":
        per = []
        for x in rows:
            net = float(x["trading_pnl"] or 0)
            fl = sorted(x.get("fill_list") or [], key=lambda f: f["t"])
            wgt = 1.0
            if fl and arm != "A":
                f0 = fl[0]; c = int(f0["px"] * 100)
                if arm in RANGES:
                    lo, hi = RANGES[arm]; wgt = 1.0 if lo <= c <= hi else 0.0
                else:
                    wgt = w.get(bkt(c), 0.5)
                    if arm == "F":
                        frs = fr.get(x["slug"], [])
                        pre = [f for f in frs if f["t"] <= f0["t"] - N]
                        now = [f for f in frs if f["t"] <= f0["t"]]
                        if pre and now:
                            d = (now[-1]["yes_bid"] + now[-1]["yes_ask"] - pre[-1]["yes_bid"] - pre[-1]["yes_ask"]) / 2
                            if (d if f0["side"] == "YES" else -d) < 0:
                                wgt = 0.0
            per.append(dict(m=x["slug"], net=wgt * net, fills=int(x["fills"]) if wgt > 0 else 0,
                            strand=wgt * float(x["residual_pnl"] or 0) if float(x["residual_pnl"] or 0) < 0 else 0.0,
                            win_un=wgt * float(x["residual_pnl"] or 0) if float(x["residual_pnl"] or 0) > 0 else 0.0,
                            matched=wgt * float(x["matched_pnl"] or 0), capsec=0.0, mo60=None, lone=[],
                            pairs=wgt * float(x["matched_qty"] or 0), pair_profit=float(x["matched_pnl"] or 0)))
        res[arm] = per
    return {arm: summarize(res[arm], None if arm == "A" else res["A"], rng) for arm in res}


def main():
    rng = random.Random(20261209)
    tr, ho = SCM.load("IS_21nov"), SCM.load("OOS_28nov")
    out = {"label": "REPLAY/THEORETICAL; maker configs re-simulated (path-dependent); production controller FIRST-ORDER; rewards 0 credited"}
    wsets = {}
    for cfg in (W.CONFIG_B, W.CONFIG_C):
        baseT = run_maker(tr, cfg, "A")
        w = e_weights(baseT)
        Nbest = max(NS, key=lambda N: sum(p["net"] for p in run_maker(tr, cfg, "F", w, N)))
        wsets[cfg.name] = (w, Nbest)
        res = {"e_weights": w, "F_N": Nbest, "train": {}, "holdout": {}}
        for split, data in (("train", tr), ("holdout", ho)):
            base = baseT if split == "train" else run_maker(data, cfg, "A")
            for arm in "ABCDEF":
                per = base if arm == "A" else run_maker(data, cfg, arm, w, Nbest)
                res[split][arm] = summarize(per, None if arm == "A" else base, rng)
                print(cfg.name, split, arm, round(res[split][arm]["net_per_avail"], 4), flush=True)
        out["maker_cfg_" + cfg.name] = res
    w, N = wsets["C"]
    out["production_controller_first_order"] = {"e_weights_from": "maker_cfg_C train", "F_N": N,
                                                "train": production(tr, rng, w, N),
                                                "holdout": production(ho, rng, w, N)}
    json.dump(out, open(OUT, "w"), indent=1, default=float)


if __name__ == "__main__":
    main()
