"""Keyless public settlement fetch for every tape market (run AFTER the
pre-registration commit). GET gateway.polymarket.us/v1/markets/{slug}/bbo;
keeps state and settlementPx only. Usage:
    G1_IN=<dir> python3 scripts/rn1_g1/g1_settle_fetch.py OUT.json
"""
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import g1_data as G  # noqa: E402

out_fn = sys.argv[1]
slugs = sorted({s for m in G.load_all().values() for s in m})
res = json.load(open(out_fn)) if os.path.exists(out_fn) else {}
for s in slugs:
    if s in res and res[s].get("state"):
        continue
    url = "https://gateway.polymarket.us/v1/markets/%s/bbo" % s
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "research-client"})
        d = json.load(urllib.request.urlopen(req, timeout=15))["marketData"]
        sp = (d.get("settlementPx") or {}).get("value")
        res[s] = {"state": d.get("state"), "settlementPx": sp,
                  "fetched": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    except Exception as e:  # noqa: BLE001
        res[s] = {"state": None, "error": str(e)[:80]}
    time.sleep(0.4)
json.dump(res, open(out_fn, "w"), indent=0, sort_keys=True)
print(len(res), sum(1 for v in res.values() if v.get("settlementPx") is not None))
