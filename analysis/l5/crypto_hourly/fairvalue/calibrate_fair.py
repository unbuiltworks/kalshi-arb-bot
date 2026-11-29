"""Held-out calibration of a spot/vol fair model for PMUS crypto hourly and
daily (5pm ET = 22:00Z) above-strike / range / up-down contracts. THEORETICAL.
Input: index candles from fetch_index_history.py. Model: driftless normal on
log price, sigma = EWMA (past-only) of 1-min squared log returns, times a
tail-scale c fitted on TRAIN (first 40% of time) only. Scores on TEST only.
A range bucket [L,U) is P(>=L)-P(>=U); its calibration follows from the CDF,
so the CDF is scored over a strike grid at k sigma-units from spot.
Usage: python3 calibrate_fair.py HISTDIR OUT.json"""
import gzip, json, math, sys
from statistics import NormalDist
N = NormalDist()
HL_MIN = 24 * 60
K_GRID = (-2.0, -1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5, 2.0)
BUCKET = "1M"
def load(p):
    d = json.load(gzip.open(p, "rt")); return {int(t): v for t, v in d[BUCKET]}
def ewma_sig(px):
    ts = sorted(px); lam = 0.5 ** (1 / HL_MIN); v = None; out = {}
    for a, b in zip(ts, ts[1:]):
        if b - a != 60: continue
        r = math.log(px[b] / px[a]); v = r * r if v is None else lam * v + (1 - lam) * r * r
        out[b] = math.sqrt(v)
    return out
def samples(px, sig, kind):
    ts = sorted(px); t0 = ts[0] + 3 * 86400; S = []
    for t in ts:
        if t < t0 or t not in sig: continue
        if kind == "hourly":
            m = (t % 3600) // 60
            if m % 5 or m == 0: continue
            T = t - t % 3600 + 3600
        else:
            if t % 3600: continue
            T = t - (t - 22 * 3600) % 86400 + 86400
            if T - t > 23 * 3600: continue
        if T not in px: continue
        tau = (T - t) / 60
        z = math.log(px[T] / px[t]) / (sig[t] * math.sqrt(tau))
        S.append((t, (T - t) // (60 if kind == "hourly" else 3600), z))
    return S
def score(S, c):
    br = []; cov = {1: 0, 2: 0}; bins = {}
    for t, h, z in S:
        zz = z / c; cov[1] += abs(zz) < 1; cov[2] += abs(zz) < 2
        for k in K_GRID:
            p = 1 - N.cdf(k); y = 1.0 if zz >= k else 0.0
            br.append((p - y) ** 2); b = round(p, 1); x = bins.setdefault(b, [0, 0, 0]); x[0] += 1; x[1] += p; x[2] += y
    n = len(S)
    return {"n": n, "frac_abs_z_lt_1": round(cov[1] / n, 3), "frac_abs_z_lt_2": round(cov[2] / n, 3),
            "brier_strike_grid": round(sum(br) / len(br), 4),
            "max_calib_gap": round(max(abs(x[1] / x[0] - x[2] / x[0]) for x in bins.values() if x[0] > 50), 3),
            "calib": {str(b): [x[0], round(x[1] / x[0], 3), round(x[2] / x[0], 3)] for b, x in sorted(bins.items())}}
res = {"labels": "THEORETICAL -- calibration only, never P&L"}
for a in ("btc", "eth", "sol", "xrp"):
    px = load(f"{sys.argv[1]}/{a}.json.gz"); sig = ewma_sig(px); res[a] = {}
    for kind in ("hourly", "daily"):
        S = samples(px, sig, kind); cut = S[int(len(S) * 0.4)][0]
        tr = [s for s in S if s[0] < cut]; te = [s for s in S if s[0] >= cut]
        c = math.sqrt(sum(z * z for _, _, z in tr) / len(tr))
        # tail shape on train: fraction beyond 2 after scaling
        res[a][kind] = {"train_n": len(tr), "test_n": len(te), "c_train": round(c, 3),
                        "test_raw_std": round(math.sqrt(sum(z * z for *_, z in te) / len(te)), 3),
                        "test": score(te, c), "test_c1_unfitted": score(te, 1.0),
                        "windows_test": len({s[0] - s[0] % (3600 if kind == 'hourly' else 86400) for s in te})}
        print(a, kind, res[a][kind]["test_c1_unfitted"]["max_calib_gap"], res[a][kind]["test_c1_unfitted"]["brier_strike_grid"], res[a][kind]["c_train"], res[a][kind]["test_raw_std"], {k: v for k, v in res[a][kind]["test"].items() if k != "calib"}, res[a][kind]["windows_test"])
json.dump(res, open(sys.argv[2], "w"), indent=1)
