"""ETH tail probabilities for the above-day strikes, from the venue's public
index copy (index_closes.json). MODELED; no money. usage: eth_tail.py DIR"""
import json, math, sys, statistics as st, datetime as dt
D = sys.argv[1]
S = json.load(open(D + "/index_closes.json"))["series"]
h1 = S["eth_1h_eth"]
px = [p for _, p in h1]
ts = [t for t, _ in h1]
r1 = [math.log(px[i + 1] / px[i]) for i in range(len(px) - 1)]
sig_h = st.pstdev(r1)
kurt = sum((x - st.mean(r1)) ** 4 for x in r1) / len(r1) / sig_h ** 4
out = {"hours": len(r1), "first": dt.datetime.utcfromtimestamp(ts[0]).isoformat() + "Z",
       "last": dt.datetime.utcfromtimestamp(ts[-1]).isoformat() + "Z",
       "sigma_hourly": sig_h, "sigma_annual": sig_h * math.sqrt(8760),
       "excess_kurtosis_hourly": kurt - 3}


def ncdf(z):
    return 0.5 * math.erfc(-z / math.sqrt(2))


def emp(h):
    """overlapping h-hour log returns"""
    return [math.log(px[i + h] / px[i]) for i in range(len(px) - h)]


def t_cdf(z, nu):
    # Student-t cdf scaled to unit variance, by numeric integration
    s = math.sqrt(nu / (nu - 2))
    x = z * s
    c = math.gamma((nu + 1) / 2) / (math.sqrt(nu * math.pi) * math.gamma(nu / 2))
    n, lo = 4000, -60.0
    if x <= lo:
        return 0.0
    step = (x - lo) / n
    tot = 0.0
    for i in range(n + 1):
        u = lo + i * step
        w = 0.5 if i in (0, n) else 1.0
        tot += w * c * (1 + u * u / nu) ** (-(nu + 1) / 2)
    return tot * step


rows = []
for h in (1, 3, 5, 12, 25):
    e = emp(h)
    sh = st.pstdev(e)
    for dist in (-0.12, -0.09, -0.066, -0.04, -0.02, 0.017, 0.04, 0.066, 0.09, 0.12):
        k = math.log(1 + dist)
        if dist < 0:
            p_ln = ncdf(k / (sig_h * math.sqrt(h)))
            p_t = t_cdf(k / (sig_h * math.sqrt(h)), 4)
            p_emp = sum(1 for x in e if x < k) / len(e)
        else:
            p_ln = 1 - ncdf(k / (sig_h * math.sqrt(h)))
            p_t = 1 - t_cdf(k / (sig_h * math.sqrt(h)), 4)
            p_emp = sum(1 for x in e if x >= k) / len(e)
        rows.append({"h": h, "strike_dist": dist, "sigma_h_emp": sh,
                     "p_cross_lognormal": p_ln, "p_cross_t4": p_t,
                     "p_cross_empirical": p_emp, "n_emp": len(e)})
out["tail"] = rows
# same-day analogue: spot at 21:00Z D-1 -> 22:00Z D, every day in the data
byts = dict(h1)
ana = []
for t in ts:
    d = dt.datetime.utcfromtimestamp(t)
    if d.hour == 21 and (t + 25 * 3600) in byts:
        ana.append(math.log(byts[t + 25 * 3600] / byts[t]))
out["window_25h_analogue"] = {"n": len(ana), "min": min(ana), "max": max(ana),
                              "sd": st.pstdev(ana),
                              "worst5": sorted(ana)[:5], "best5": sorted(ana)[-5:]}
# ETH-BTC daily correlation (overlap)
e1 = dict(S["1d_eth"]); b1 = dict(S["1d_btc"])
common = sorted(set(e1) & set(b1))
re = [math.log(e1[common[i + 1]] / e1[common[i]]) for i in range(len(common) - 1)]
rb = [math.log(b1[common[i + 1]] / b1[common[i]]) for i in range(len(common) - 1)]
me, mb = st.mean(re), st.mean(rb)
cov = sum((a - me) * (b - mb) for a, b in zip(re, rb)) / len(re)
out["eth_btc_daily_corr"] = {"n": len(re), "corr": cov / (st.pstdev(re) * st.pstdev(rb)),
                             "worst_eth_day": min(re), "btc_same_day": rb[re.index(min(re))]}
json.dump(out, open(D + "/eth_tail.json", "w"), indent=1)
print(json.dumps({k: v for k, v in out.items() if k != "tail"}, indent=1))
for r in rows:
    if r["h"] in (5, 25):
        print("h=%2d dist=%+.3f  LN %.2e  t4 %.2e  emp %.4f (n=%d)" % (
            r["h"], r["strike_dist"], r["p_cross_lognormal"], r["p_cross_t4"],
            r["p_cross_empirical"], r["n_emp"]))
