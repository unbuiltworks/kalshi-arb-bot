"""Keyless public settlement fetch for every market of a recorder tree (rec_fetch.py --unpack
layout). GET gateway.polymarket.us/v1/markets/{slug}/bbo (no auth, generic user agent); keeps
state and settlementPx only; existing entries with a state are kept.

    python3 scripts/intl_lead/il_settle_fetch.py <legacy_dir> <settlements.json> [seed.json]
seed.json (optional, e.g. reports/evidence/rn1_g1_taker_20261205/settlements.json) is merged first.
"""
import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import il_data as L  # noqa: E402

legacy, out_fn = sys.argv[1], sys.argv[2]
res = json.load(open(out_fn)) if os.path.exists(out_fn) else {}
if len(sys.argv) > 3 and os.path.exists(sys.argv[3]):
    for k, v in json.load(open(sys.argv[3])).items():
        res.setdefault(k, v)
slugs = sorted({s for m in L.load_rec(legacy).values() for s in m})
n_new = 0
for s in slugs:
    v = res.get(s) or {}
    if v.get("state") == "MARKET_STATE_EXPIRED" and v.get("settlementPx") is not None:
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
    n_new += 1
    time.sleep(0.4)
json.dump(res, open(out_fn, "w"), indent=0, sort_keys=True)
print("markets %d, fetched %d, with settlementPx %d" % (
    len(slugs), n_new, sum(1 for s in slugs if (res.get(s) or {}).get("settlementPx") is not None)))
