"""Calibration of candidate p(UP) estimators on BTC5m (tuning = first 72 windows, holdout = last 48)."""
import bisect, json, math, os, pickle, statistics as S, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim

PKL, MPKL, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
WS = sim.load(PKL)
MODEL = pickle.load(open(MPKL, "rb"))
NT = 72


def phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def attach(w):
    rows = MODEL.get(w.name, [])
    w.mt = [r[0] - w.t0 for r in rows]
    w.mrows = rows


for w in WS:
    attach(w)


def p_model(w, t):
    i = bisect.bisect_right(w.mt, t) - 1
    if i < 0:
        return None
    _, ev, a, k, sg, sl = w.mrows[i]
    sl = max(sl - (t - w.mt[i]), 0.5)
    if not sg or sg <= 0:
        return None
    return min(max(phi((a - k) / (sg * math.sqrt(sl))), 0.001), 0.999)


def p_mid(w, t):
    return w.mid_up(t)


def p_micro(w, t):
    bk = w.book(t)
    if not bk or not bk[1] or not bk[2]:
        return None
    (bb, bq), (ba, aq) = bk[1][0], bk[2][0]
    if bq + aq <= 0:
        return None
    return (bb * aq + ba * bq) / (bq + aq)


EST = {"mid": p_mid, "micro": p_micro, "model": p_model,
       "blend_mid_model": lambda w, t: (None if p_mid(w, t) is None or p_model(w, t) is None
                                         else 0.5 * p_mid(w, t) + 0.5 * p_model(w, t))}


def calib(ws, f, ts=range(15, 290, 15)):
    xs = []
    for w in ws:
        for t in ts:
            p = f(w, t)
            if p is not None:
                xs.append((p, 1.0 if w.up else 0.0, t))
    brier = S.fmean((p - y) ** 2 for p, y, _ in xs)
    b05 = S.fmean((0.5 - y) ** 2 for _, y, _ in xs)
    bins = []
    for i in range(10):
        sub = [(p, y) for p, y, _ in xs if i / 10 <= p < (i + 1) / 10 or (i == 9 and p == 1.0)]
        if sub:
            bins.append({"bin": f"{i/10:.1f}-{(i+1)/10:.1f}", "n": len(sub), "mean_p": round(S.fmean(p for p, _ in sub), 3),
                         "freq_up": round(S.fmean(y for _, y in sub), 3)})
    ece = sum(b["n"] * abs(b["mean_p"] - b["freq_up"]) for b in bins) / len(xs)
    by_t = {}
    for t in (30, 90, 150, 210, 270):
        sub = [(p, y) for p, y, tt in xs if tt == t]
        if sub:
            by_t[t] = round(S.fmean((p - y) ** 2 for p, y in sub), 4)
    return {"n": len(xs), "brier": round(brier, 4), "brier_const05": round(b05, 4), "ece": round(ece, 4),
            "bins": bins, "brier_by_t": by_t}


def latency(ws, lags=range(-5, 16)):
    """corr( d model_p(t) , d mid(t+lag) ) on a 1 s grid; positive lag = book reprices after the model."""
    out = {}
    for lag in lags:
        a, b = [], []
        for w in ws:
            for t in range(10, 280):
                p0, p1 = p_model(w, t - 1), p_model(w, t)
                m0, m1 = p_mid(w, t - 1 + lag), p_mid(w, t + lag)
                if None in (p0, p1, m0, m1) or not (0 <= t + lag <= 300):
                    continue
                a.append(p1 - p0)
                b.append(m1 - m0)
        if len(a) > 10:
            ma, mb = S.fmean(a), S.fmean(b)
            cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
            va = math.sqrt(sum((x - ma) ** 2 for x in a))
            vb = math.sqrt(sum((y - mb) ** 2 for y in b))
            out[lag] = round(cov / (va * vb), 4) if va > 0 and vb > 0 else None
    return out


if __name__ == "__main__":
    tune, hold = WS[:NT], WS[NT:]
    res = {"split": {"tune": [tune[0].name[-15:], tune[-1].name[-15:]], "hold": [hold[0].name[-15:], hold[-1].name[-15:]],
                     "tune_n": len(tune), "hold_n": len(hold)}}
    for nm, f in EST.items():
        res[nm] = {"tune": calib(tune, f), "hold": calib(hold, f)}
    res["latency_corr_dmodel_vs_dmid"] = latency(tune + hold)
    json.dump(res, open(OUT, "w"), indent=1)
    for nm in EST:
        print(nm, "tune", res[nm]["tune"]["brier"], res[nm]["tune"]["ece"], "hold", res[nm]["hold"]["brier"], res[nm]["hold"]["ece"],
              "const", res[nm]["hold"]["brier_const05"], res[nm]["hold"]["brier_by_t"])
    print(res["latency_corr_dmodel_vs_dmid"])
