"""usage: fetch.py wallet start_iso end_iso out.jsonl  (public data-api v2 activity, time-ranged, cursor paginated)"""
import datetime as dt, json, sys, time, urllib.parse, urllib.request
W, a, b, out = sys.argv[1:5]
ts=lambda s: int(dt.datetime.fromisoformat(s.replace("Z","+00:00")).timestamp())
S,E=ts(a),ts(b)
DROP={"icon","bio","profile_image","profile_image_optimized","name","pseudonym","proxy_wallet","title"}
cur=None;n=0;p=0
with open(out,"w") as fh:
    while True:
        q={"user":W,"limit":1000,"start":S,"end":E}
        if cur: q["cursor"]=cur
        url="https://data-api.polymarket.com/v2/activity?"+urllib.parse.urlencode(q)
        for k in range(6):
            try:
                with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"research-client"}),timeout=60) as r:
                    d=json.loads(r.read()); break
            except Exception as e:
                print("retry",k,e,flush=True); time.sleep(3*(k+1))
        else: print("GAVE_UP",p); sys.exit(1)
        rows=d.get("data") or []; p+=1
        for r in rows:
            fh.write(json.dumps({k:v for k,v in r.items() if k not in DROP},separators=(",",":"))+"\n"); n+=1
        pg=d.get("pagination") or {}; cur=pg.get("next_cursor")
        if p%20==0: print(p,n,rows[-1]["timestamp"] if rows else None,flush=True)
        if not rows or not pg.get("has_more") or not cur: break
        time.sleep(0.3)
print("DONE",p,n)
