"""Fetch PUBLIC market data for Polymarket BTC up/down windows, saving raw
pages with sha256: (1) gamma markets by slug (outcome, fees flags),
(2) full public trade tape per condition via data-api /v2/trades (cursor).
usage: fetch_aux.py OUTDIR SLUG [SLUG ...]   (condition ids are read from gamma)"""
import hashlib
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

od = Path(sys.argv[1]); od.mkdir(parents=True, exist_ok=True)
slugs = sys.argv[2:]
man = []


def get(url):
    for k in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "research-client"}), timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            print("retry", k, e, flush=True); time.sleep(3 * (k + 1))
    sys.exit("GAVE_UP " + url)


def save(name, raw):
    (od / name).write_bytes(raw)
    man.append({"file": name, "sha256": hashlib.sha256(raw).hexdigest()})


for s in slugs:
    raw = get("https://gamma-api.polymarket.com/markets?" + urllib.parse.urlencode({"slug": s, "closed": "true"}))
    save(f"gamma_{s}.json", raw)
    mk = json.loads(raw)
    if not mk:
        continue
    cid, cur, p = mk[0]["conditionId"], None, 0
    while True:
        q = {"condition": cid, "limit": 1000}
        if cur:
            q["cursor"] = cur
        raw = get("https://data-api.polymarket.com/v2/trades?" + urllib.parse.urlencode(q))
        save(f"tape_{s}_p{p:03d}.json", raw); p += 1
        d = json.loads(raw); pg = d.get("pagination") or {}; cur = pg.get("next_cursor")
        if not d.get("data") or not pg.get("has_more") or not cur:
            break
        time.sleep(0.2)
    print(s, p, flush=True)
(od / f"aux_manifest_{slugs[0]}_{len(slugs)}.json").write_text(json.dumps(man, indent=1))
