import json,urllib.request,time,email.utils,statistics as S
G="https://gateway.polymarket.us"
first={};dates=[];vals={}
end=time.time()+45
while time.time()<end:
    t0=time.time(); f=int(t0)-5
    with urllib.request.urlopen(G+f"/v1/asset-prices/history?assets=crypto:btc&bucket=ASSET_PRICE_BUCKET_1S&from={f}&to={f+10}",timeout=5) as r:
        b=json.loads(r.read()); d=r.headers.get("Date")
    t1=time.time()
    dates.append((t0,t1,email.utils.parsedate_to_datetime(d).timestamp()))
    for c in b["series"][0]["candles"]:
        ts=c["timestamp"]
        if ts not in first: first[ts]=(t1,t0,c["close"])
        vals.setdefault(ts,set()).add(c["close"])
    time.sleep(0.05)
lag=[first[t][0]-(t+1) for t in sorted(first)[6:]]   # skip ones present at start
lag0=[first[t][1]-t for t in sorted(first)[6:]]
print("n",len(lag),"t1-(ts+1) med",round(S.median(lag),3),"min",round(min(lag),3),"max",round(max(lag),3))
print("t0(request send)-ts med",round(S.median(lag0),3),"min",round(min(lag0),3))
print("revised candles",sum(len(v)>1 for v in vals.values()))
# Date header has 1s resolution: server clock offset bound
lo=max(dd-t1 for t0,t1,dd in dates); hi=min(dd+1-t0 for t0,t1,dd in dates)
print("server-local offset in [%.3f, %.3f] s"%(lo,hi), "rtt med",round(S.median([t1-t0 for t0,t1,_ in dates]),3))
