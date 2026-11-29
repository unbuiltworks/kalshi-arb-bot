"""Bounded read-only capture of PMUS crypto strike/range/updown books + index.
BOOK STATE ONLY -- never a fill, never P&L. Public unsigned GETs, no credentials.
Usage: python3 capture_ladders.py OUTDIR UNTIL_UNIX
"""
import gzip, json, sys, time, urllib.request, concurrent.futures as cf
G = "https://gateway.polymarket.us"
out, until = sys.argv[1], float(sys.argv[2])
def g(p):
    with urllib.request.urlopen(G + p, timeout=20) as r:
        return json.loads(r.read())
def events():
    ev = []
    for off in (0, 100):
        try: ev += g(f"/v1/events?limit=100&offset={off}&active=true&closed=false&tag_slug=crypto").get("events", [])
        except Exception: pass
    return [e for e in ev if any(k in e["slug"] for k in ("-hr-", "-day-", "updown-1h", "updown-1d"))]
fb = gzip.open(f"{out}/books.jsonl.gz", "at"); fm = gzip.open(f"{out}/markets.jsonl.gz", "at")
fi = gzip.open(f"{out}/index_1s.jsonl.gz", "at")
sel, last_ev, last_ix = [], 0, 0
def book(s):
    try:
        b = g(f"/v1/markets/{s}/book").get("marketData", {})
        return {"t": time.time(), "slug": s, "bids": b.get("bids", [])[:4], "offers": b.get("offers", [])[:4],
                "state": b.get("state"), "stats": b.get("stats")}
    except Exception as e:
        return {"t": time.time(), "slug": s, "err": str(e)[:80]}
while time.time() < until:
    now = time.time()
    if now - last_ev > 240:
        last_ev = now; sel = []
        for e in events():
            for m in e.get("markets", []):
                try: px = float(m["marketSides"][0]["price"])
                except Exception: px = 0.5
                fm.write(json.dumps({"t": now, "ev": e["slug"], "slug": m["slug"], "apt": m.get("assetPriceTerms"), "px": px}) + "\n")
                if 0.02 <= px <= 0.98: sel.append(m["slug"])
        fm.flush()
    if now - last_ix > 20:
        last_ix = now
        for a in ("btc", "eth", "sol", "xrp"):
            try:
                d = g(f"/v1/asset-prices/history?assets=crypto:{a}&from={int(now)-40}&to=0&bucket=ASSET_PRICE_BUCKET_1S")
                fi.write(json.dumps({"t": now, "a": a, "d": d}) + "\n")
            except Exception: pass
        fi.flush()
    with cf.ThreadPoolExecutor(8) as ex:
        for r in ex.map(book, sel): fb.write(json.dumps(r) + "\n")
    fb.flush()
    time.sleep(max(0, 30 - (time.time() - now)))
fb.close(); fm.close(); fi.close()
