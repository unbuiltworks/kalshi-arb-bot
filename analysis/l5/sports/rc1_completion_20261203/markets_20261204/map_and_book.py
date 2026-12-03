import gzip, json, sys, time, urllib.request
sys.path.insert(0, sys.argv[1])
from src import pmus_sports_xv as XV
S = sys.argv[2]
d = json.load(gzip.open(S + "/elig4/eligible_markets_20261203.json.gz", "rt"))
GW = "https://gateway.polymarket.us"
last = [0.0]
def get(url):
    w = 1.05 - (time.time() - last[0])
    if w > 0: time.sleep(w)
    last[0] = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": "public-read", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())
def gg(path):
    return get(XV.GAMMA + path)
rows = [r for r in d["rows"] if r["league"] in ("atp", "wta") and str(r["event_start"]) >= "2026-12-04T06:15"]
evm = {}
for page in range(4):
    ev = get(GW + "/v1/events?active=true&closed=false&categories=sports&startDateMin=2026-12-04T06:00:00Z&startDateMax=2026-12-05T06:00:00Z&limit=500&offset=%d" % (page * 500))
    evs = ev.get("events") if isinstance(ev, dict) else ev
    for e in evs or []:
        for mm in e.get("markets") or []:
            evm[str(mm.get("slug"))] = (mm, e.get("startDate"))
    if len(evs or []) < 500:
        break
print("events markets", len(evm))
out = []
for r in sorted(rows, key=lambda r: str(r["event_start"])):
    s = r["slug"]
    rec = {"slug": s, "event_start": r["event_start"], "periods": r["periods"]}
    try:
        m = evm.get(s, (None, None))[0]
        if m is None:
            raise KeyError("not_in_events_listing")
        rec["pm_keys"] = sorted(m)[:40] if isinstance(m, dict) else None
        try:
            tok = XV.resolve_market(gg, s, m)
        except Exception as e:
            tok = "ERR:%s" % type(e).__name__
        rec["intl_token"] = None if tok is None else str(tok)[:20]
        rec["intl_meta"] = None
        b = get(GW + "/v1/markets/%s/book" % s)
        md = (b or {}).get("marketData") or {}
        bids = sorted(((float((x["px"] or {}).get("value") if isinstance(x["px"], dict) else x["px"]), float(x["qty"])) for x in md.get("bids") or []), reverse=True)[:3]
        asks = sorted((float((x["px"] or {}).get("value") if isinstance(x["px"], dict) else x["px"]), float(x["qty"])) for x in md.get("offers") or [])[:3]
        rec["book_top3"] = {"bids": bids, "asks": asks, "read_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    except Exception as e:
        rec["err"] = "%s:%s" % (type(e).__name__, str(e)[:100])
    print(json.dumps({k: rec.get(k) for k in ("slug", "event_start", "intl_token", "book_top3", "err")}))
    sys.stdout.flush()
    out.append(rec)
json.dump(out, open(S + "/map4/atp_4dec_map.json", "w"), indent=1, default=str)
