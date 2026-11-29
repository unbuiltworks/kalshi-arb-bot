import sys, json, time, datetime as dt, urllib.parse, collections
sys.path.insert(0, sys.argv[1]); import lib
P={"btc":"cpc-btc","eth":"cpceth-eth","sol":"cpcsol-sol","xrp":"cpcxrp-xrp"}
now=dt.datetime.now(dt.timezone.utc).replace(minute=0,second=0,microsecond=0)
t=dt.datetime(2026,11,9,0,tzinfo=dt.timezone.utc); slugs=[]
while t<=now+dt.timedelta(hours=30):
    for a,p in P.items():
        slugs.append(f"{p}-updown-1h-{t:%Y-%m-%d-%H%M}z")
        if t.hour==22: slugs.append(f"{p}-updown-1d-{t:%Y-%m-%d}-2200z")
    t+=dt.timedelta(hours=1)
rows={}; t0=time.time()
for i in range(0,len(slugs),20):
    ch=slugs[i:i+20]
    for attempt in range(3):
        try:
            d=lib.get("/v1/incentives?"+"&".join("symbols="+urllib.parse.quote(s) for s in ch)); break
        except Exception as e: time.sleep(1); d={"programs":[]}
    for r in d.get("programs") or []: rows[r["marketSlug"]]=r
    time.sleep(0.15)
json.dump({"t":t0,"queried":slugs,"rows":rows},open(sys.argv[1]+"/sweep_%d.json"%int(t0),"w"))
print(len(slugs),len(rows))
