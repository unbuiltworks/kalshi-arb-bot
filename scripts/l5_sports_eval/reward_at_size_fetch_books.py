#!/usr/bin/env python3
"""Keyless public GETs only: liquidity-programme rows and full books for sports markets.

    python3 -I reward_at_size_fetch_books.py SLUGS_JSON OUT_JSONL ROUNDS GAP_S

Once per run: GET /v1/incentives?symbols=... for every slug, to verify pool, targetSize,
discountFactor, maxSpread and period. Every round: GET /v1/markets/{slug}/book and
/v1/markets/{slug}/bbo for each slug. Each row is appended to OUT_JSONL. Requests are paced at
1.5 s, with backoff on 429. No credentials, no orders.
"""
import json, sys, time, urllib.parse, urllib.request

BASE = "https://gateway.polymarket.us"
slugs, out_fn, rounds, gap = json.load(open(sys.argv[1])), sys.argv[2], int(sys.argv[3]), float(sys.argv[4])


def get(path):
    for k in range(4):
        try:
            r = urllib.request.urlopen(BASE + path, timeout=15)
            time.sleep(1.5)
            return json.loads(r.read())
        except Exception as e:  # noqa: BLE001
            last = str(e)[:80]
            time.sleep(5 * (k + 1))
    return {"_err": last}


out = open(out_fn, "a")
for i in range(0, len(slugs), 20):
    d = get("/v1/incentives?" + "&".join("symbols=" + urllib.parse.quote(s, safe="") for s in slugs[i:i + 20]))
    out.write(json.dumps({"kind": "incentives", "t": time.time(), "slugs": slugs[i:i + 20], "data": d}) + "\n")
    out.flush()
for r in range(rounds):
    t0 = time.time()
    for s in slugs:
        b = get("/v1/markets/%s/book" % urllib.parse.quote(s))
        q = get("/v1/markets/%s/bbo" % urllib.parse.quote(s))
        out.write(json.dumps({"kind": "book", "round": r, "t": time.time(), "slug": s, "book": b, "bbo": q}) + "\n")
        out.flush()
    if r < rounds - 1:
        time.sleep(max(0.0, gap - (time.time() - t0)))
print("done")
