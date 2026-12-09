"""Bounded read-only public-gateway poller (research). BOOK STATE / PROGRAMME ROWS ONLY -- never a fill, never P&L."""
import json, sys, time, datetime as dt, urllib.parse, concurrent.futures as cf
sys.path.insert(0, sys.argv[1])
import lib
STOP=float(sys.argv[2]); D=sys.argv[1]
P={"btc":"cpc-btc","eth":"cpceth-eth","sol":"cpcsol-sol","xrp":"cpcxrp-xrp"}
fb=open(D+"/books.jsonl","a"); fi=open(D+"/incent.jsonl","a"); fm=open(D+"/mkt.jsonl","a")
ex=cf.ThreadPoolExecutor(8)
def slugs(now):
    h=now.replace(minute=0,second=0,microsecond=0)
    d=now.replace(hour=22,minute=0,second=0,microsecond=0)
    if now<d: d-=dt.timedelta(days=1)
    out={}
    for a,p in P.items():
        out[a]={"h_prev":f"{p}-updown-1h-{(h-dt.timedelta(hours=1)):%Y-%m-%d-%H%M}z","h_cur":f"{p}-updown-1h-{h:%Y-%m-%d-%H%M}z",
                "h_next":f"{p}-updown-1h-{(h+dt.timedelta(hours=1)):%Y-%m-%d-%H%M}z",
                "d_prev":f"{p}-updown-1d-{(d-dt.timedelta(days=1)):%Y-%m-%d}-2200z",
                "d_cur":f"{p}-updown-1d-{d:%Y-%m-%d}-2200z","d_next":f"{p}-updown-1d-{(d+dt.timedelta(days=1)):%Y-%m-%d}-2200z"}
    return out
def book(slug):
    t0=time.time()
    try:
        md=lib.get(f"/v1/markets/{slug}/book")["marketData"]
        lv=lambda xs:[[float(x["px"]["value"]),float(x["qty"])] for x in (xs or [])]
        return {"t":t0,"t1":time.time(),"slug":slug,"bids":lv(md.get("bids")),"offers":lv(md.get("offers")),"state":md.get("state"),
                "tt":md.get("transactTime"),"stats":md.get("stats"),"extra":{k:v for k,v in md.items() if k not in ("bids","offers","marketSlug","state","transactTime","stats")}}
    except Exception as e: return {"t":t0,"slug":slug,"err":str(e)[:200]}
def inc(kind,ss):
    t0=time.time()
    try:
        d=lib.get("/v1/incentives?"+"&".join("symbols="+urllib.parse.quote(s) for s in ss))
        return {"t":t0,"t1":time.time(),"kind":kind,"q":ss,"programs":d.get("programs"),"tok":bool(d.get("nextPageToken"))}
    except Exception as e: return {"t":t0,"kind":kind,"q":ss,"err":str(e)[:200]}
def mkt(slug):
    t0=time.time()
    try:
        m=lib.get(f"/v1/market/slug/{slug}")["market"]; a=m.get("assetPriceTerms") or {}
        return {"t":t0,"slug":slug,"status":m.get("status"),"ep3":m.get("ep3Status"),"active":m.get("active"),"closed":m.get("closed"),"op":m.get("outcomePrices"),
                "ptb":(a.get("priceToBeat") or {}).get("value"),"settle":(a.get("settlementPrice") or {}).get("value"),"ws":a.get("windowStart"),"we":a.get("windowEnd"),
                "upd":m.get("updatedAt"),"fee":m.get("feeCoefficient"),"minq":m.get("minimumTradeQty"),"apt_keys":sorted(a.keys())}
    except Exception as e: return {"t":t0,"slug":slug,"err":str(e)[:200]}
n=0
while time.time()<STOP:
    t0=time.time(); now=dt.datetime.now(dt.timezone.utc); S=slugs(now)
    bs=[S[a][k] for a in P for k in ("h_cur","d_cur")]
    for r in ex.map(book,bs): fb.write(json.dumps(r)+"\n")
    fb.flush()
    if n%2==0:
        allq=[S[a][k] for a in P for k in ("h_prev","h_cur","h_next","d_prev","d_cur","d_next")]
        jobs=[("batch_all",allq),("batch_hcur",[S[a]["h_cur"] for a in P]),("batch_dcur",[S[a]["d_cur"] for a in P])]
        jobs+=[("single",[S[a][k]]) for a in P for k in ("h_cur","d_cur")]
        jobs+=[("single_prev",[S[a]["h_prev"]]) for a in ("btc","eth")]
        for r in ex.map(lambda j:inc(*j),jobs): fi.write(json.dumps(r)+"\n")
        fi.flush()
        for r in ex.map(mkt,[S[a][k] for a in P for k in ("h_prev","h_cur","d_cur","d_prev")]): fm.write(json.dumps(r)+"\n")
        fm.flush()
    n+=1
    time.sleep(max(0.5,30-(time.time()-t0)))
