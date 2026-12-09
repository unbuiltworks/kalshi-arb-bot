"""Read-only ETH above-day ladder sampler (public gateway, keyless, <=1 req/s).

usage: ladder_sampler.py OUT.jsonl DATE(YYYY-MM-DD) DURATION_S [lo hi step]
First sweep discovers which strikes exist (book 200); later sweeps read only those.
No orders, no credentials, no signed requests.
"""
import json, sys, time, urllib.request
G = "https://gateway.polymarket.us"
OUT, DATE, DUR = sys.argv[1], sys.argv[2], float(sys.argv[3])
LO, HI, STEP = (int(x) for x in (sys.argv[4:7] or (1300, 2100, 20)))
last = [0.0]


def get(path):
    w = 1.1 - (time.monotonic() - last[0])
    if w > 0:
        time.sleep(w)
    last[0] = time.monotonic()
    try:
        with urllib.request.urlopen(urllib.request.Request(
                G + path, headers={"User-Agent": "research-client"}), timeout=20) as r:
            return json.load(r)
    except Exception as e:                                   # noqa: BLE001
        return {"_err": "%s:%s" % (type(e).__name__, str(e)[:80])}


out = open(OUT, "a")
slug = lambda k: "cpceth-eth-above-day-%s-%d" % (DATE, k)
strikes, t0 = [], time.time()
for k in range(LO, HI + 1, STEP):
    b = get("/v1/markets/%s/book" % slug(k))
    if "_err" in b:
        continue
    strikes.append(k)
    md = b.get("marketData") or {}
    out.write(json.dumps({"t": time.time(), "kind": "book", "strike": k,
                          "bids": [[float(x["px"]["value"]), float(x["qty"])] for x in md.get("bids") or []],
                          "asks": [[float(x["px"]["value"]), float(x["qty"])] for x in md.get("offers") or []],
                          "state": md.get("state")}) + "\n")
out.write(json.dumps({"t": time.time(), "kind": "strikes", "strikes": strikes}) + "\n")
out.flush()
while time.time() - t0 < DUR:
    ix = get("/v1/asset-prices/history?assets=crypto:eth&from=%d&to=0&bucket=ASSET_PRICE_BUCKET_1M"
             % (int(time.time()) - 180))
    try:
        c = [x for x in ix["series"][0]["candles"] if int(x.get("tickCount") or 0) > 0][-1]
        out.write(json.dumps({"t": time.time(), "kind": "index", "ts": c["timestamp"], "close": float(c["close"])}) + "\n")
    except Exception:                                        # noqa: BLE001
        pass
    for k in strikes:
        b = get("/v1/markets/%s/book" % slug(k))
        md = b.get("marketData") or {}
        out.write(json.dumps({"t": time.time(), "kind": "book", "strike": k, "err": b.get("_err"),
                              "bids": [[float(x["px"]["value"]), float(x["qty"])] for x in md.get("bids") or []],
                              "asks": [[float(x["px"]["value"]), float(x["qty"])] for x in md.get("offers") or []],
                              "state": md.get("state"),
                              "stats": {k: (v.get("value") if isinstance(v, dict) else v)
                                        for k, v in (md.get("stats") or {}).items()
                                        if k in ("sharesTraded", "lastTradePx", "lastTradeQty",
                                                 "lastTradeSetTime", "openInterest")}}) + "\n")
    out.flush()
