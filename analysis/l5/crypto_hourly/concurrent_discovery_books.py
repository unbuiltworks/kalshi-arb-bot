import json,urllib.request,sys,statistics as st
B="https://gateway.polymarket.us"
def g(p):
    r=urllib.request.Request(B+p,headers={"User-Agent":"research-client/1.0"})
    return json.load(urllib.request.urlopen(r,timeout=20))
d=json.load(open(sys.argv[1]))
first=True
for ss,v in d.items():
    if not any(a in ss for a in("btc","eth","sol","xrp")): continue
    p=v["inc"].get("programs",[]) if isinstance(v["inc"],dict) else []
    ms=dict((r["marketSlug"],r["timePeriods"][0]) for r in p if r.get("timePeriods"))
    slugs=list(ms) or v["sample"]
    res=[];fee=None
    for s in slugs[:30]:
        try: b=g(f"/v1/markets/{s}/book")
        except Exception as e: continue
        if first: print(json.dumps(b)[:600]); first=False
        bk=b.get("marketData",b)
        bids=bk.get("bids") or [];offs=bk.get("offers") or bk.get("asks") or []
        px=lambda l:float((l.get("px") or {}).get("value") if isinstance(l.get("px"),dict) else l.get("px") or l.get("price"))
        qt=lambda l:float(l.get("qty") or l.get("size") or 0)
        if not bids or not offs: res.append((s,None,0,0));continue
        bb=max(px(x) for x in bids); ba=min(px(x) for x in offs); mid=(bb+ba)/2
        ms_=(ms.get(s) or {}).get("maxSpread") or 0.05
        db=sum(qt(x) for x in bids if px(x)>=mid-ms_); da=sum(qt(x) for x in offs if px(x)<=mid+ms_)
        res.append((s,round(mid,3),db,da))
    q=[r for r in res if r[1] and 0.1<r[1]<0.9]
    tg=(next(iter(ms.values()),{}) or {}).get("targetSize")
    print(f"{ss:22s} books={len(res)} mid10-90={len(q)} target={tg} medYESdepth={st.median([r[2] for r in q]) if q else '-'} medNOdepth={st.median([r[3] for r in q]) if q else '-'} min={min([min(r[2],r[3]) for r in q]) if q else '-'}")
