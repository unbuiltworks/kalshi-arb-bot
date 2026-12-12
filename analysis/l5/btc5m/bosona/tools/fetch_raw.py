"""Fetch PUBLIC Polymarket (international) wallet activity, saving every raw
response page byte-for-byte with its sha256 (OFFLINE research; third-party
public wallets only).  usage: fetch_raw.py LABEL WALLET START_ISO END_ISO OUTDIR
Endpoint: https://data-api.polymarket.com/v2/activity (cursor paging; v1 = 410)."""
import datetime as dt
import hashlib
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

lab, W, a, b, od = sys.argv[1:6]
od = Path(od); od.mkdir(parents=True, exist_ok=True)
ts = lambda s: int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
S, E = ts(a), ts(b)
cur, p, n, man = None, 0, 0, []
while True:
    q = {"user": W, "limit": 1000, "start": S, "end": E}
    if cur:
        q["cursor"] = cur
    url = "https://data-api.polymarket.com/v2/activity?" + urllib.parse.urlencode(q)
    for k in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "research-client"}), timeout=60) as r:
                raw = r.read(); break
        except Exception as e:  # noqa: BLE001
            print("retry", k, e, flush=True); time.sleep(3 * (k + 1))
    else:
        sys.exit("GAVE_UP page %d" % p)
    f = od / f"{lab}_{S}_{E}_p{p:04d}.json"
    f.write_bytes(raw)
    d = json.loads(raw); rows = d.get("data") or []
    man.append({"file": f.name, "sha256": hashlib.sha256(raw).hexdigest(), "rows": len(rows)})
    n += len(rows); p += 1
    pg = d.get("pagination") or {}; cur = pg.get("next_cursor")
    if not rows or not pg.get("has_more") or not cur:
        break
    time.sleep(0.3)
(od / f"{lab}_{S}_{E}_manifest.json").write_text(json.dumps({"wallet_label": lab, "start": a, "end": b,
    "endpoint": "data-api.polymarket.com/v2/activity", "pages": man, "rows": n}, indent=1))
print("DONE", lab, p, n)
