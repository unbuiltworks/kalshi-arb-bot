#!/usr/bin/env python3
"""Keyless public GETs for the sports coverage ranking (5 Dec 2026). Read-only. No credentials.

    python3 -I coverage_fetch.py SLATE_JSON OUT_JSONL PER_SPORT ROUNDS GAP_S [ELIG_FROM_JSONL]

With ELIG_FROM_JSONL (an earlier OUT_JSONL), step 1 is skipped and the sample is restricted to markets that
carry an active liquidity programme in that file's incentives rows (eligible-first sampling).

Steps:
1. /v1/incentives?symbols=... for EVERY market on the slate, in batches of 20. This gives
   programme eligibility, pool, targetSize, DF and maxSpread.
2. Per sport, sample up to PER_SPORT markets: live first, then soonest start. For each round,
   fetch /v1/markets/{slug}/book and /bbo. Running more than one round lets the sharesTraded
   delta measure trade flow.
"""
import json, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

BASE = "https://gateway.polymarket.us"
SPORT = {1: "basketball", 10: "esports", 2: "soccer", 8: "tennis", 16: "table tennis"}


def get(path):
    for k in range(4):
        try:
            d = json.loads(urllib.request.urlopen(BASE + path, timeout=20).read())
            time.sleep(1.2)
            return d
        except Exception as e:  # noqa: BLE001
            last = str(e)[:80]
            time.sleep(4 * (k + 1))
    return {"_err": last}


slate = json.load(open(sys.argv[1]))
out = open(sys.argv[2], "a")
per, rounds, gap = int(sys.argv[3]), int(sys.argv[4]), float(sys.argv[5])
mk = []   # (sport, league, live, start, slug)
for lg, evs in slate["events"].items():
    sp = SPORT.get(slate["leagues"][lg]["sportId"])
    if not sp:
        continue
    for e in evs:
        for m in e["markets"]:
            mk.append((sp, lg, bool(e["live"]), e["start"], m))
slugs = [m[4] for m in mk]
elig = None
if len(sys.argv) > 6:
    elig, slugs = set(), []
    for ln in open(sys.argv[6]):
        d = json.loads(ln)
        if d["kind"] == "incentives":
            for p in (d["data"] or {}).get("programs") or []:
                if any(tp.get("programType") == "liquidityProgram" for tp in p.get("timePeriods") or []):
                    elig.add(p["marketSlug"])
for i in range(0, len(slugs), 20):
    d = get("/v1/incentives?" + "&".join("symbols=" + urllib.parse.quote(s, safe="") for s in slugs[i:i + 20]))
    out.write(json.dumps({"kind": "incentives", "t": time.time(), "slugs": slugs[i:i + 20], "data": d}) + "\n")
    out.flush()
if elig is None:
    out.write(json.dumps({"kind": "slate_markets", "rows": mk}) + "\n")
else:
    mk = [m for m in mk if m[4] in elig]
now = datetime.now(timezone.utc).isoformat()
sample = []
for sp in sorted(set(SPORT.values())):
    c = [m for m in mk if m[0] == sp and (m[2] or m[3] >= now)]
    c.sort(key=lambda m: (not m[2], m[3]))
    sample += c[:per]
for r in range(rounds):
    t0 = time.time()
    for sp, lg, live, st, s in sample:
        b = get("/v1/markets/%s/book" % urllib.parse.quote(s))
        q = get("/v1/markets/%s/bbo" % urllib.parse.quote(s))
        out.write(json.dumps({"kind": "book", "round": r, "t": time.time(), "slug": s, "sport": sp, "league": lg,
                              "live": live, "start": st, "book": b, "bbo": q}) + "\n")
        out.flush()
    if r < rounds - 1:
        time.sleep(max(0.0, gap - (time.time() - t0)))
print("done")
