"""READ-ONLY. Public 1-minute price history (clob /prices-history, fidelity=1) for every token a trader bought as TAKER, in a
seeded random sample of conditions that contain at least one taker fill. Window: 30 min before the first taker fill of that
token in the condition to 65 min after the last one. <= ~4 requests/second.
usage: fetch_hist_sample.py <activity.jsonl.gz> <taker_trades.jsonl.gz> <n_conditions> <seed> <out_dir>"""
import concurrent.futures as cf, gzip, json, os, random, sys, threading, time, urllib.request, urllib.error
ACT, TAK, N, SEED, OUT = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
os.makedirs(OUT, exist_ok=True)
tk = {}
for l in gzip.open(TAK, "rt"):
    r = json.loads(l)
    if r.get("side") == "BUY":
        k = (r["condition_id"], r["token_id"]); a, b = tk.get(k, (9e18, 0)); tk[k] = (min(a, r["timestamp"]), max(b, r["timestamp"]))
conds = sorted({c for c, _ in tk}); random.Random(SEED).shuffle(conds); pick = set(conds[:N])
jobs = sorted((t, a, b) for (c, t), (a, b) in tk.items() if c in pick)
json.dump(sorted(pick), open(os.path.join(OUT, "_sample_conditions.json"), "w"))
lock = threading.Lock(); last = [0.0]
def get(url):
    for a in range(6):
        with lock:
            w = last[0] + 0.26 - time.time()
            if w > 0: time.sleep(w)
            last[0] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "research-client"}), timeout=40) as f:
                return json.load(f)
        except urllib.error.HTTPError as e:
            if e.code in (400, 404): return {"_error": e.code}
            time.sleep(5 * (a + 1))
        except Exception:
            time.sleep(2 * (a + 1))
    return None
def work(j):
    t, a, b = j; p = os.path.join(OUT, t + ".json.gz")
    if os.path.exists(p): return None
    d = get("https://clob.polymarket.com/prices-history?market=%s&startTs=%d&endTs=%d&fidelity=1" % (t, a - 1800, b + 3900))
    if not d or "history" not in d: return "FAILED " + t[:12]
    with gzip.open(p, "wt") as fh: json.dump([[h["t"], h["p"]] for h in d["history"]], fh)
    return None
bad = []
with cf.ThreadPoolExecutor(4) as ex:
    for i, x in enumerate(ex.map(work, jobs)):
        if x: bad.append(x)
        if i % 200 == 0: print(i, len(jobs), "failed", len(bad), flush=True)
print("DONE tokens", len(jobs), "failed", len(bad), bad[:5], flush=True)
