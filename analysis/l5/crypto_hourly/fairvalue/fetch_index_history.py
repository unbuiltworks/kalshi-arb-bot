"""Fetch PMUS reference index candles (public /v1/asset-prices/history). Read-only.
Usage: python3 fetch_index_history.py OUTDIR"""
import json, sys, time, urllib.request, gzip
G = "https://gateway.polymarket.us"; out = sys.argv[1]; now = int(time.time())
def g(p):
    for _ in range(3):
        try:
            with urllib.request.urlopen(G + p, timeout=30) as r: return json.loads(r.read())
        except Exception: time.sleep(2)
    return {"series": []}
for a in ("btc", "eth", "sol", "xrp"):
    rows = {}
    for bucket, span, n in (("1H", 3600 * 3600, 1), ("1M", 3600 * 60, 12)):
        to = now
        for _ in range(n):
            d = g(f"/v1/asset-prices/history?assets=crypto:{a}&from={to-span}&to={to}&bucket=ASSET_PRICE_BUCKET_{bucket}")
            for s in d.get("series", []):
                for c in s["candles"]: rows.setdefault(bucket, {})[c["timestamp"]] = float(c["close"])
            to -= span
    with gzip.open(f"{out}/{a}.json.gz", "wt") as f:
        json.dump({b: sorted(v.items()) for b, v in rows.items()}, f)
    print(a, {b: (len(v), min(v), max(v)) for b, v in rows.items()})
