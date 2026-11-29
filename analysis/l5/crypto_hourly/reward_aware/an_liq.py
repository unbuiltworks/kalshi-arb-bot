"""Competing liquidity and modelled share from recorded public books, with the repo's own scoring
(src/pmus_crypto_rewards.assess). MODELLED; BOOK STATE ONLY -- never a fill, never a reward."""
import sys, json, collections, statistics as st, math
sys.path.insert(0, sys.argv[1])
from decimal import Decimal as D
from src import pmus_crypto_rewards as CR
PROG={("btc","1h"):dict(pool=25,targetSize=5000,maxSpread=0.03),("alt","1h"):dict(pool=8,targetSize=1000,maxSpread=0.05),
      ("btc","1d"):dict(pool=400,targetSize=10000,maxSpread=0.03),("alt","1d"):dict(pool=150,targetSize=2000,maxSpread=0.05)}
def key(slug):
    a=slug.split("-updown-")[0]; a={"cpc-btc":"btc","cpceth-eth":"eth","cpcsol-sol":"sol","cpcxrp-xrp":"xrp"}[a]
    return a, slug.split("-updown-")[1][:2]
def prog(a,ser):
    p=dict(PROG[("btc" if a=="btc" else "alt",ser)]); p.update(df=0.3,period_s=86400.0,M_program=1); return p
def md(r): return {"bids":[{"px":{"value":str(p)},"qty":str(q)} for p,q in r["bids"]],"offers":[{"px":{"value":str(p)},"qty":str(q)} for p,q in r["offers"]]}
def share(book,p,q,d):
    b=max(x[0] for x in book["bids_raw"]); a=min(x[0] for x in book["offers_raw"])
    yb=round(b-0.01*d,2); nb=round(1-a-0.01*d,2)
    if yb<=0 or nb<=0: return 0.0,None
    m=CR.assess(book["md"],p,D("0.01"),[("YES",D(str(yb)),q),("NO",D(str(nb)),q)])
    return m["share"],m
rows=[json.loads(l) for l in open(sys.argv[2])]
out=collections.defaultdict(lambda: collections.defaultdict(list))
SIZES=(2,10,50,100,500,1000)
for r in rows:
    if r.get("err") or not r.get("bids") or not r.get("offers"): 
        if not r.get("err"): out[key(r["slug"])]["onesided"].append(1)
        continue
    a,ser=key(r["slug"]); p=prog(a,ser); k=(a,ser)
    bk={"md":md(r),"bids_raw":r["bids"],"offers_raw":r["offers"]}
    bb=max(x[0] for x in r["bids"]); ba=min(x[0] for x in r["offers"])
    if bb>=ba: continue
    mid=(bb+ba)/2; ms=p["maxSpread"]
    base=CR.assess(bk["md"],p,D("0.01"),())
    o=out[k]
    o["t"].append(r["t"]); o["spread"].append(ba-bb); o["mid"].append(mid)
    o["bid_in"].append(sum(q for px,q in r["bids"] if px>=mid-ms-1e-9)); o["ask_in"].append(sum(q for px,q in r["offers"] if px<=mid+ms+1e-9))
    o["pays"].append(1 if base["pays"] else 0); o["why"].append(base["why_not"])
    o["bid_raw"].append(base["bid_raw"]); o["ask_raw"].append(base["ask_raw"])
    tok=r["slug"].split("-updown-")[1]
    import datetime as _dt
    ws_=_dt.datetime.strptime(tok[3:],"%Y-%m-%d-%H%Mz").replace(tzinfo=_dt.timezone.utc).timestamp()
    left=(ws_+(3600 if ser=="1h" else 86400)-r["t"])/60
    if ser=="1h": bucket="60-30" if left>30 else "30-10" if left>10 else "10-5" if left>5 else "5-1.5" if left>1.5 else "last90s"
    else: bucket="first2h" if r["t"]-ws_<7200 else "last2h" if left<120 else "mid"
    ob=out[k]["bk_"+bucket]; ob.append((ba-bb, min(o["bid_in"][-1],o["ask_in"][-1]), 1 if base["pays"] else 0, abs(mid-0.5)))
    t2=CR.assess(bk["md"],p,D("0.01"),[("YES",D(str(bb)),2),("NO",D(str(round(1-ba,2))),2)])["share"]; ob[-1]=ob[-1]+(t2,)
    for d in (0,1):
        for q in SIZES:
            s,_=share(bk,p,q,d); o[f"s{d}_{q}"].append(s)
    # size needed for 1% / 5% (join the touch), by bisection on a paying book incl. our size
    for tgt in (0.01,0.05):
        lo,hi=0.0,2e5
        if share(bk,p,hi,0)[0]<tgt: o[f"need{tgt}"].append(float("inf")); continue
        for _ in range(28):
            m_=(lo+hi)/2
            if share(bk,p,m_,0)[0]>=tgt: hi=m_
            else: lo=m_
        o[f"need{tgt}"].append(hi)
res={}
def med(x): 
    x=[v for v in x if v==v]; return round(st.median(x),4) if x else None
for k,o in sorted(out.items()):
    n=len(o["t"]); 
    if not n: continue
    hrs=(max(o["t"])-min(o["t"]))/3600
    d={"n":n,"hours":round(hrs,2),"spread_med":med(o["spread"]),"spread_p90":round(sorted(o["spread"])[int(.9*n)],3),
       "bid_within_maxspread_med":med(o["bid_in"]),"ask_within_maxspread_med":med(o["ask_in"]),
       "walk_bid_raw_med":med(o["bid_raw"]),"walk_ask_raw_med":med(o["ask_raw"]),
       "qualifying_frac":round(sum(o["pays"])/n,3),"why_not":dict(collections.Counter(w for w in o["why"] if w)),
       "share_touch":{q:round(sum(o[f"s0_{q}"])/n,6) for q in SIZES},"share_1tick":{q:round(sum(o[f"s1_{q}"])/n,6) for q in SIZES},
       "need_1pct_med":med([v for v in o["need0.01"]]),"need_5pct_med":med([v for v in o["need0.05"]]),
       "need_inf_frac":round(sum(1 for v in o["need0.01"] if v==float("inf"))/n,3)}
    d["by_time"]={b[3:]:{"n":len(v),"spread_med":med([x[0] for x in v]),"min_side_depth_in_maxspread_med":med([x[1] for x in v]),
                  "qualifying_frac":round(sum(x[2] for x in v)/len(v),3),"abs_mid_minus_half_med":med([x[3] for x in v]),"share_2_touch":round(sum(x[4] for x in v)/len(v),6)} for b,v in o.items() if b.startswith("bk_")}
    res["%s_%s"%k]=d
json.dump(res,open(sys.argv[3],"w"),indent=1)
for k,d in res.items():
    print(k,{x:d[x] for x in ("n","hours","spread_med","spread_p90","bid_within_maxspread_med","ask_within_maxspread_med","qualifying_frac","why_not")})
    for b,v in sorted(d["by_time"].items()): print("     ",b,v)
    print("   share@touch",d["share_touch"]); print("   share@1tick",d["share_1tick"],"need1%",d["need_1pct_med"],"need5%",d["need_5pct_med"],"inf",d["need_inf_frac"])
