import gzip, glob, json, collections
W = collections.defaultdict(lambda: {"rows": [], "trades": [], "strike": None, "settle": None})
import datetime as dt
def ep(iso): return dt.datetime.fromisoformat(iso[:26].rstrip("Z") + "+00:00").timestamp()
for f in sorted(glob.glob("../calib/btc5m_*.jsonl.gz")):
    for line in gzip.open(f, "rt"):
        r = json.loads(line); k = r["kind"]
        if k == "depth" and r["bids"] and r["asks"]:
            W[r["slug"]]["rows"].append((r["recv_t"], r["bids"][0][0], r["asks"][0][0]))
        elif k == "trade": W[r["slug"]]["trades"].append((r["recv_t"], r["price"], r["qty"]))
        elif k in ("strike", "settle"): W[r["slug"]][k] = r
out = {}
for slug, w in sorted(W.items()):
    if not w["strike"] or not w["settle"]: continue
    s0 = w["strike"]["window_start"]; sp, kk = float(w["settle"]["settlement_price"]), float(w["settle"]["price_to_beat"])
    if sp == kk: continue
    rows, last = [], None
    for t, b, a in sorted(w["rows"]):
        if not (s0 <= t <= s0 + 300) or (b, a) == last: continue
        last = (b, a); rows.append([round(t - s0, 2), b, a])
    out[slug] = {"winner": "UP" if sp > kk else "DOWN", "rows": rows,
                 "trades": [[round(t - s0, 3), p, q] for t, p, q in sorted(w["trades"]) if s0 <= t <= s0 + 300]}
json.dump(out, open("rows239.json", "w"))
import statistics as st
print(len(out), st.median(len(v["rows"]) for v in out.values()), max(len(v["rows"]) for v in out.values()), sum(1 for v in out.values() if v["winner"] == "UP"))
