"""Can a 10-a-side daily probe tell 'whole' ($150 a market) from 'equal' ($50)? Power of the ratio test
R = row / (our recorded share-seconds x $150 / 86,400) from recorded books, with cent rounding, sampling error of our
own share (block bootstrap over 10-minute blocks) and an assumed model error. MODELLED; nothing PAID.
usage: an_power.py <repo> <out.json> <label> <books.jsonl[,more]> [q]"""
import sys, json, gzip, math, random, collections
sys.path.insert(0, sys.argv[1])
from decimal import Decimal as D
from src import pmus_crypto_rewards as CR
Q = int(sys.argv[5]) if len(sys.argv) > 5 else 10
CR.RA_ON = CR.ON = True; CR.RA_PROBE = True; CR.MIN_QTY = D(1); CR.DEPTH_TICKS = 0; CR.QTY = D(Q)
CR.RA_MAX_UNPAIRED_QTY = D(Q); CR.PER_MARKET_USD = D("1e9"); CR.RA_PX_MIN = D("0.30"); CR.RA_PX_MAX = D("0.70")
PROG = {"pool": 150, "df": 0.3, "targetSize": 2000, "maxSpread": 0.05, "period_s": 86400.0, "M_program": 3}
BANDS = {"whole": (0.75, 1.35, 1.0), "equal": (0.22, 0.45, 1 / 3)}
def opn(p): return gzip.open(p, "rt") if p.endswith(".gz") else open(p)
def md(b, o): return {"bids": [{"px": {"value": str(p)}, "qty": str(q)} for p, q in b], "offers": [{"px": {"value": str(p)}, "qty": str(q)} for p, q in o]}
series = collections.defaultdict(list)
for path in sys.argv[4].split(","):
    for l in opn(path):
        r = json.loads(l)
        if r.get("err") or "-updown-1d-" not in r["slug"] or "cpc-btc" in r["slug"] or not r.get("bids") or not r.get("offers"): continue
        a = r["slug"].split("-")[1]
        q = CR.ra_quotes(book_md=md(r["bids"], r["offers"]), program=PROG, tick=D("0.01"), pos={"YES": 0, "NO": 0}, cost={"YES": 0, "NO": 0},
                         c={"clip": str(Q), "pair_cap": "0.97", "complete_max_pair": "0.97", "ignore_net": True})
        both = bool(q.get("YES") and q.get("NO")); share = float((q.get("model") or {}).get("share") or 0) if both else 0.0
        gate = max(r["bids"])[1] >= 10 and min(r["offers"])[1] >= 10
        series[a].append((r["t"], share, share if gate else 0.0))
random.seed(7)
def boot_cv(xs, block=20, n=400):
    if len(xs) < 2 * block or sum(xs) == 0: return None
    blocks = [xs[i:i + block] for i in range(0, len(xs), block)]; m = sum(xs) / len(xs); out = []
    for _ in range(n):
        s = [v for _ in blocks for v in random.choice(blocks)]
        out.append(sum(s) / len(s))
    mu = sum(out) / n
    return math.sqrt(sum((v - mu) ** 2 for v in out) / (n - 1)) / m
def power(mean_share, hours, cv_samp, sample_hours, model_sigma, truth, n=4000):
    lo, hi, k = BANDS[truth]; hits = 0
    cv = (cv_samp or 0.0) * min(1.0, math.sqrt(max(1e-9, sample_hours) / hours))   # a longer row averages more
    sig = math.sqrt(math.log(1 + cv * cv) + model_sigma ** 2)
    for _ in range(n):
        est = mean_share * hours * 150 / 24.0                               # what we would predict for 'whole'
        true = est * k * math.exp(random.gauss(0, sig))                     # what the venue computes
        row = round(true + 1e-12, 2)                                        # cent precision
        hits += lo <= (row / est if est > 0 else 0) <= hi
    return round(hits / n, 3)
out = {"label": sys.argv[3], "q": Q, "bands": BANDS, "assets": {}}
for a, xs in sorted(series.items()):
    xs.sort(); hours = len(xs) * 30 / 3600
    for name, idx in (("touch_gate_on", 2), ("touch_gate_off", 1)):
        v = [x[idx] for x in xs]; mean = sum(v) / len(v); cv_block = boot_cv(v)
        # measurement error of OUR share for a period the venue scored every second: two interleaved half-samples
        # (odd / even snapshots, 60 s apart) of the same period should agree; their gap estimates it. The lane
        # samples every 10 s, so this overstates its error.
        odd, even = v[0::2], v[1::2]
        cv = (abs(sum(odd) / max(1, len(odd)) - sum(even) / max(1, len(even))) / mean) if mean > 0 else None
        d = {"samples": len(v), "sample_hours": round(hours, 2), "mean_share": round(mean, 6), "quotable_frac": round(sum(1 for z in v if z > 0) / len(v), 3),
             "interleaved_measurement_error": None if cv is None else round(cv, 3),
             "block_bootstrap_cv_of_mean": None if cv_block is None else round(cv_block, 3), "rows": {}}
        for hrs, nm in ((5.75, "first_date_5.75h"), (17.0, "second_date_17h")):
            ew = mean * hrs * 150 / 24; ee = ew / 3
            d["rows"][nm] = {"expected_row_whole": round(ew, 3), "expected_row_equal": round(ee, 3),
                             "power": {"model_sigma_%s" % ms: {t: power(mean, hrs, cv, hours, ms, t) for t in BANDS} for ms in (0.0, 0.15, 0.25)}}
        need = None if mean <= 0 else round(0.03 / (mean * 50 / 24), 1)
        d["hours_for_equal_row_of_3_cents"] = need
        out["assets"].setdefault(a, {})[name] = d
json.dump(out, open(sys.argv[2], "w"), indent=1)
for a, v in out["assets"].items():
    for g, d in v.items():
        r1, r2 = d["rows"]["first_date_5.75h"], d["rows"]["second_date_17h"]
        print(a, g, "share", d["mean_share"], "quotable", d["quotable_frac"], "meas.err", d["interleaved_measurement_error"], "blockcv", d["block_bootstrap_cv_of_mean"], "| 17h row whole/equal", r2["expected_row_whole"], r2["expected_row_equal"],
              "power(sig .15) w/e", r2["power"]["model_sigma_0.15"], "| 5.75h", r1["expected_row_whole"], r1["expected_row_equal"], r1["power"]["model_sigma_0.15"], "| h for 3c", d["hours_for_equal_row_of_3_cents"])
