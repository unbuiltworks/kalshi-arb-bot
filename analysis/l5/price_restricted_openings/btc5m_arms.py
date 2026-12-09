#!/usr/bin/env python3
"""BTC5m price-restricted opening arms A-F (OFFLINE, pre-registered in PREREGISTRATION.md).

Reference traders: episode-level counterfactual (FIRST-ORDER removal/scaling) on public tapes,
chronological 70/30 per trader. Ours: 36 live windows (completion-opt LIVE_SIM parity 35/35),
FIRST-ORDER window removal. Aggregates only.

  python3 btc5m_arms.py --wallets DIR --ours ROWS.jsonl --oq OQ.json --out btc5m_results.json
"""
import argparse, bisect, json, math, random, statistics as st, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import price_buckets_lib as PB  # noqa: E402

TRADERS = ["bosona", "plypm0", "almach", "momoney"]
RANGES = {"B": (41, 60), "C": (41, 70), "D": (41, 80)}
NS = (15, 30, 60)
NB, NP = 2000, 1000


def bucket(c):
    return PB.bkt(c)


def e_weights(train):
    loss, cost, n = {}, {}, {}
    for e in train:
        b = bucket(e["c"])
        if b is None:
            continue
        n[b] = n.get(b, 0) + 1
        cost[b] = cost.get(b, 0) + e["px"] * e["open_shares"]
        if not e["paired"] and e["net"] < 0:
            loss[b] = loss.get(b, 0) - e["net"]
    L = {b: loss.get(b, 0) / cost[b] for b in cost if cost[b] > 0}
    ref = L.get("41-60") or 1e-9
    w = {}
    for lo, hi in PB.BUCKETS:
        b = f"{lo}-{hi}"
        if n.get(b, 0) < 30:
            w[b] = 0.5
        else:
            w[b] = 1.0 if L[b] <= 0 else max(0.0, min(1.0, ref / L[b]))
    return w


def against(e, N):
    """True if opened side's price fell over the prior N s (None-safe -> False)."""
    d = e.get(f"tr{N}")
    return d is not None and d < 0


def weights(eps, arm, w=None, N=None):
    out = []
    for e in eps:
        if arm == "A":
            out.append(1.0)
        elif arm in RANGES:
            lo, hi = RANGES[arm]
            out.append(1.0 if lo <= e["c"] <= hi else 0.0)
        elif arm == "E":
            out.append(w.get(bucket(e["c"]), 0.5))
        elif arm == "F":
            out.append(0.0 if against(e, N) else w.get(bucket(e["c"]), 0.5))
    return out


def metrics(eps, ws):
    n = len(eps)
    if not n:
        return None
    net = sum(w * e["net"] for e, w in zip(eps, ws))
    strand = sum(w * e["net"] for e, w in zip(eps, ws) if not e["paired"] and e["net"] < 0)
    winun = sum(w * e["net"] for e, w in zip(eps, ws) if not e["paired"] and e["net"] > 0)
    sacr = sum((1 - w) for e, w in zip(eps, ws) if e["paired"] and e["net"] > 0)
    capsec = sum(w * e["cost"] * max(e.get("trem") or 0, 0) for e, w in zip(eps, ws))
    mos = [(w, e["mo60"]) for e, w in zip(eps, ws) if w > 0 and e.get("mo60") is not None]
    mo = sum(w * m for w, m in mos) / sum(w for w, _ in mos) if mos else None
    return dict(n_avail=n, net_per_avail=net / n, net_total=net, stranded_loss=strand,
                winning_unpaired=winun, sacrificed_profitable_pairs=sacr,
                capital_seconds_per_avail=capsec / n, markout60=mo,
                fill_freq=sum(1 for w in ws if w > 0) / n,
                paired_rate_kept=(sum(w for e, w in zip(eps, ws) if e["paired"]) / sum(ws)) if sum(ws) else None)


def boot_ci(vals, rng, nb=NB):
    n = len(vals)
    if n < 2:
        return None, None
    bs = sorted(sum(vals[rng.randrange(n)] for _ in range(n)) / n for _ in range(nb))
    return [bs[int(.025 * nb)], bs[int(.975 * nb)]], st.pstdev(bs)


def delta_test(eps, ws, rng):
    d = [(w - 1.0) * e["net"] for e, w in zip(eps, ws)]   # arm minus A, per available window
    n = len(d)
    bs = [sum(d[rng.randrange(n)] for _ in range(n)) / n for _ in range(NB)]
    p = (sum(1 for x in bs if x <= 0) + 1) / (NB + 1)
    se = st.pstdev(bs)
    obs = sum(d) / n
    # placebo: remove the same total weight at random (episode-level)
    k = sum(1 - w for w in ws)
    pl = []
    for _ in range(NP):
        idx = rng.sample(range(n), int(round(k))) if k >= 1 else []
        pl.append(-sum(eps[i]["net"] for i in idx) / n)
    pct = sum(1 for x in pl if x < obs) / NP * 100
    ci = sorted(bs)
    return dict(delta_per_avail=obs, delta_ci=[ci[int(.025 * NB)], ci[int(.975 * NB)]], p_one_sided=p,
                se=se, mde80=2.8 * se, placebo_percentile=pct)


def run_set(eps, rng, tag):
    eps = sorted(eps, key=lambda e: e["t"])
    cut = int(len(eps) * 0.7)
    tr, ho = eps[:cut], eps[cut:]
    w = e_weights(tr)
    # N for F chosen on train
    best = max(NS, key=lambda N: metrics(tr, weights(tr, "F", w, N))["net_per_avail"])
    res = dict(n_train=len(tr), n_holdout=len(ho), e_weights=w, F_N=best, train={}, holdout={})
    for arm in "ABCDEF":
        for split, ee in (("train", tr), ("holdout", ho)):
            ws = weights(ee, arm, w, best)
            m = metrics(ee, ws)
            ci, _ = boot_ci([wi * e["net"] for e, wi in zip(ee, ws)], rng)
            m["net_per_avail_ci"] = ci
            sl = [wi * e["net"] if (not e["paired"] and e["net"] < 0) else 0 for e, wi in zip(ee, ws)]
            m["stranded_loss_per_avail_ci"] = boot_ci(sl, rng)[0]
            wu = [wi * e["net"] if (not e["paired"] and e["net"] > 0) else 0 for e, wi in zip(ee, ws)]
            m["winning_unpaired_per_avail_ci"] = boot_ci(wu, rng)[0]
            if arm != "A":
                m["vs_A"] = delta_test(ee, ws, rng)
            res[split][arm] = m
        print(tag, arm, round(res["holdout"][arm]["net_per_avail"], 4), flush=True)
    return res


def add_trend(eps, tape):
    for e in eps:
        tp = tape.get(e["m"], []); ts = [x[0] for x in tp]
        sgn = 1 if e["side"] == "Up" else -1
        p0 = e["px"] if e["side"] == "Up" else 1 - e["px"]
        for N in NS:
            i = bisect.bisect_left(ts, e["t"] - N); j = bisect.bisect_left(ts, e["t"])
            e[f"tr{N}"] = sgn * (p0 - tp[i][1]) if i < j else None


def ours(rows_path, oq_path):
    eps = PB.load_ours(rows_path)
    oq = json.load(open(oq_path))
    # oq rows: campaign/window/side/price; match the filled opening to get prior mid drift
    for e in eps:
        cand = [r for r in oq if r.get("filled") and r["side"] == e["side"] and abs(r["price"] - e["px"]) < 1e-9
                and e["m"].endswith(r["window"] + "z")]
        r = cand[0] if cand else {}
        for N, k in ((15, "dmid_15s"), (30, "dmid_30s"), (60, "dmid_30s")):
            v = r.get(k) if r.get(k) is not None else r.get("dmid_5s")
            # dmid is of the opened side's book (UP/DOWN lane); sign = own-side move
            e[f"tr{N}"] = v
    return eps


def holm(ps):
    idx = sorted(range(len(ps)), key=lambda i: ps[i]); m = len(ps); out = [None] * m; run = 0
    for r, i in enumerate(idx):
        run = max(run, min(1, (m - r) * ps[i])); out[i] = run
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wallets"); ap.add_argument("--ours"); ap.add_argument("--oq"); ap.add_argument("--out")
    a = ap.parse_args()
    rng = random.Random(20261209)
    outcomes = json.load(open(os.path.join(a.wallets, "outcomes.json")))
    paths = [os.path.join(a.wallets, t + ".jsonl") for t in TRADERS]
    tape = PB.pseudo_tape(paths)
    res = {"label": "FIRST-ORDER COUNTERFACTUAL on public tapes / live-parity replay windows; not realized P&L"}
    for t, p in zip(TRADERS, paths):
        eps = PB.load_wallet(p, outcomes, t)
        PB.add_markouts(eps, tape); add_trend(eps, tape)
        if len(eps) < 100:
            res[t] = {"skipped": f"only {len(eps)} episodes"}; continue
        res[t] = run_set(eps, rng, t)
    oe = ours(a.ours, a.oq)
    res["ours_btc5m"] = run_set(oe, rng, "ours")
    tests = [(k, arm) for k in res if isinstance(res[k], dict) and "holdout" in res[k] for arm in "BCDEF"]
    adj = holm([res[k]["holdout"][arm]["vs_A"]["p_one_sided"] for k, arm in tests])
    for (k, arm), q in zip(tests, adj):
        res[k]["holdout"][arm]["vs_A"]["p_holm"] = q
    json.dump(res, open(a.out, "w"), indent=1, default=float)


if __name__ == "__main__":
    main()
