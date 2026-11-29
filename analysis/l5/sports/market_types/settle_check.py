"""HARD GATE (a): did every recorded, strictly resolved pair SETTLE THE SAME WAY on both venues? For each recorded US
market that the venue has settled, read the mapped international market's resolution and compare the mapped token's
payout with the US long side's. A single disagreement means a mapping / orientation / settlement-rule error.
Public GETs. usage (repo root): settle_check.py <rec_dir> [--from <epoch>]"""
import glob, json, sys, time, urllib.request
from collections import defaultdict
sys.path.insert(0, '.')
from src import pmus_directional_backtest as B
def get(u):
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research-client"}), timeout=20) as r: return json.load(r)
        except Exception as e: err = e; time.sleep(1.5)
    return None
rec = sys.argv[1]; t0 = float(sys.argv[sys.argv.index("--from") + 1]) if "--from" in sys.argv else 0
pairs = {}
for p in sorted(glob.glob(rec + "/pairs_*.json")):
    for x in json.load(open(p)):
        if x.get("start", 0) >= t0 - 4 * 3600: pairs[x["us"]] = x
meta = B.fetch_meta(sorted(pairs), rec + "/market_meta.json")
res = defaultdict(lambda: [0, 0, 0, 0]); bad = []
for us, x in pairs.items():
    k = (us.split("-")[1], x["kind"], x["period"]); res[k][0] += 1
    out = meta.get(us, {}).get("outcome_yes")
    if out is None: continue
    res[k][1] += 1
    m = get("https://gamma-api.polymarket.com/markets?closed=true&slug=" + x["intl"]) or get("https://gamma-api.polymarket.com/markets?slug=" + x["intl"])
    try:
        m = m[0]; px = json.loads(m["outcomePrices"]); v = float(px[x["idx"]])
        if not m.get("closed") or v not in (0.0, 1.0): continue
    except Exception: continue
    res[k][2] += 1
    if int(v) == int(out): res[k][3] += 1
    else: bad.append((us, x["intl"], x["idx"], out, v))
print("| sport | type | period | recorded pairs | US settled | both settled | settled the same way |"); print("|---|---|---|---|---|---|---|")
for k in sorted(res): print("| %s | %s | %s | %d | %d | %d | %d |" % (k + tuple(res[k])))
tot = [sum(v[i] for v in res.values()) for i in range(4)]
print("\nTOTAL both settled %d, same way %d, DISAGREEMENTS %d" % (tot[2], tot[3], len(bad)))
for b in bad: print("  DISAGREE", b)
