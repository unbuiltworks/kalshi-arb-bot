"""Record settlement of resolved PMUS markets (public GET /v1/market/slug). Read-only.
Usage: fetch_outcomes.py OUT.json SLUGFILE_OR_DIR...  (keeps existing entries)"""
import gzip, json, sys, os, urllib.request
out = sys.argv[1]; R = json.load(open(out)) if os.path.exists(out) else {}
slugs = set()
for p in sys.argv[2:]:
    for f in ("books.jsonl.gz",):
        fp = os.path.join(p, f)
        try:
            for x in gzip.open(fp, "rt"): slugs.add(json.loads(x).get("slug"))
        except EOFError: pass
for s in sorted(x for x in slugs if x and x not in R):
    try:
        m = json.loads(urllib.request.urlopen(f"https://gateway.polymarket.us/v1/market/slug/{s}", timeout=20).read())["market"]
    except Exception: continue
    if m.get("status") != "MARKET_STATUS_RESOLVED": continue
    op = json.loads(m["outcomePrices"]); ap = m.get("assetPriceTerms") or {}
    R[s] = {"yes": 1 if op[0] in ("1", "1.0000") else 0, "settle": ap.get("settlementPrice")}
json.dump(R, open(out, "w"), indent=0, sort_keys=True); print(len(R))
