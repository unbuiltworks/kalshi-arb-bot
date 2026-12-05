#!/usr/bin/env python3
"""Keyless public settlement refresh for recorder-tape markets. Read-only research.

    python3 -I refresh_settlements.py SLUGS_JSON OUT_JSON

One GET gateway.polymarket.us/v1/markets/{slug}/bbo per slug, paced at 0.6 s, backoff on error.
No credentials, no orders. Output format matches the earlier evidence files
({"fetched_utc", "source", "markets": {slug: {state, settlementPx, bestBid, bestAsk}}}), so
reward_at_size.py / reward_refresh.py read it unchanged.
"""
import datetime as dt
import json
import sys
import time
import urllib.parse
import urllib.request

BASE = "https://gateway.polymarket.us"


def get(path):
    last = ""
    for k in range(4):
        try:
            r = urllib.request.urlopen(BASE + path, timeout=15)
            time.sleep(0.6)
            return json.loads(r.read())
        except Exception as e:  # noqa: BLE001
            last = str(e)[:80]
            time.sleep(3 * (k + 1))
    return {"_err": last}


def val(v):
    return v.get("value") if isinstance(v, dict) else v


slugs = json.load(open(sys.argv[1]))
out = {"fetched_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
       "source": "keyless GET gateway.polymarket.us/v1/markets/{slug}/bbo", "markets": {}}
for s in slugs:
    d = get("/v1/markets/%s/bbo" % urllib.parse.quote(s))
    md = d.get("marketData") or {}
    out["markets"][s] = {"state": md.get("state"), "settlementPx": val(md.get("settlementPx")),
                         "bestBid": val(md.get("bestBid")), "bestAsk": val(md.get("bestAsk")),
                         "err": d.get("_err")}
out["fetched_end_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
json.dump(out, open(sys.argv[2], "w"), indent=0)
st = {}
for v in out["markets"].values():
    st[v["state"]] = st.get(v["state"], 0) + 1
print(st)
