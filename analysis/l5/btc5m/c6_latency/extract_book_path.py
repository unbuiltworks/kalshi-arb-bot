import json, sys, datetime as dt
src, hhmm, out = sys.argv[1], sys.argv[2], sys.argv[3]
mk = "cpc-btc-updown-5m-2026-12-13-%sz" % hhmm
ws = dt.datetime(2026,12,13,int(hhmm[:2]),int(hhmm[2:]),tzinfo=dt.timezone.utc).timestamp()
doc = json.load(open(src))
rows = []
for l in doc["data"]["deploymentLogs"]:
    m = l["message"]
    if not m.startswith("PMUS_LADDER_ROWS "): continue
    d = json.loads(m[len("PMUS_LADDER_ROWS "):])
    for r in (d.get("markets") or {}).get(mk) or []:
        if r.get("bid") and r.get("ask"):
            rows.append({"t": round(r["t"]-ws,3), "bid": r["bid"], "ask": r["ask"]})
rows = sorted({r["t"]: r for r in rows}.values(), key=lambda r: r["t"])
rows = [r for r in rows if -5 <= r["t"] <= 300]
json.dump(rows, open(out,"w"))
print(hhmm, len(rows), rows[0] if rows else None, rows[-1] if rows else None)
