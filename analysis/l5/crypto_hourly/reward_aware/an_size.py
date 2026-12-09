"""Size sweep: replay the reward-aware lane's OWN quoting rule (src/pmus_crypto_rewards.ra_quotes) over recorded
public books at order size q a side, with an unpaired cap, and report modelled reward share, modelled fills,
settled (or marked) trading result, capital and worst case. MODELLED on 30 s snapshots; fills are an UPPER BOUND
(any trade at or through our price fills us, queue ignored). Never a fill of ours, never a reward.

usage: an_size.py <repo> <libdir> <out.json> <books.jsonl[,more]> [q,q,...]
"""
import sys, json, gzip, collections, math, time, datetime as dt
sys.path.insert(0, sys.argv[1]); sys.path.insert(0, sys.argv[2])
from decimal import Decimal as D
from src import pmus_crypto_rewards as CR
import lib
QS=[int(x) for x in (sys.argv[5].split(",") if len(sys.argv)>5 else "2,5,10,25,50,100,250,500,1000".split(","))]
PROG={("btc","1h"):dict(pool=25,targetSize=5000,maxSpread=0.03,n=1),("alt","1h"):dict(pool=8,targetSize=1000,maxSpread=0.05,n=3),
      ("btc","1d"):dict(pool=400,targetSize=10000,maxSpread=0.03,n=1),("alt","1d"):dict(pool=150,targetSize=2000,maxSpread=0.05,n=3)}
PAIR_CAP="0.97"; T=D("0.01")
CR.RA_ON=True; CR.ON=True; CR.MIN_QTY=D(1); CR.DEPTH_TICKS=0; CR.RA_PROBE=True
CR.PER_MARKET_USD=D("1e9"); CR.RA_PX_MIN=D("0.05"); CR.RA_PX_MAX=D("0.95")
def key(slug):
    a={"cpc-btc":"btc","cpceth-eth":"eth","cpcsol-sol":"sol","cpcxrp-xrp":"xrp"}[slug.split("-updown-")[0]]
    return a, slug.split("-updown-")[1][:2]
def opn(p): return gzip.open(p,"rt") if p.endswith(".gz") else open(p)
snaps=collections.defaultdict(list)
for path in sys.argv[4].split(","):
    for l in opn(path):
        r=json.loads(l)
        if r.get("err") or "bids" not in r: continue
        s=r.get("stats") or {}
        snaps[r["slug"]].append((r["t"],r["bids"],r["offers"],float(s.get("sharesTraded") or 0),float((s.get("lastTradePx") or {}).get("value") or "nan")))
meta={}
for slug in snaps:
    try:
        m=lib.get("/v1/market/slug/"+slug)["market"]; a=m.get("assetPriceTerms") or {}
        f=lambda x: dt.datetime.fromisoformat(x.replace("Z","+00:00")).timestamp()
        op=json.loads(m.get("outcomePrices") or "[]")
        meta[slug]=(f(a["windowStart"]),f(a["windowEnd"]),(1.0 if op[0]=="1" else 0.0) if (m.get("status")=="MARKET_STATUS_RESOLVED" and op in (["1","0"],["0","1"])) else None)
    except Exception as e: print("meta err",slug,e)
    time.sleep(0.12)
def md(b,o): return {"bids":[{"px":{"value":str(p)},"qty":str(q)} for p,q in b],"offers":[{"px":{"value":str(p)},"qty":str(q)} for p,q in o]}
def replay(slug,q,ucap):
    a,ser=key(slug); pr=PROG[("btc" if a=="btc" else "alt",ser)]
    program={"pool":pr["pool"],"df":0.3,"targetSize":pr["targetSize"],"maxSpread":pr["maxSpread"],"period_s":86400.0,"M_program":pr["n"]}
    ws,we,out=meta[slug]; ss=sorted(snaps[slug])
    CR.QTY=D(q); CR.RA_MAX_UNPAIRED_QTY=D(ucap)
    pos={"YES":D(0),"NO":D(0)}; cost={"YES":D(0),"NO":D(0)}
    R=dict(share_s=0.0,quote_s=0.0,obs_s=0.0,fills=0,contracts=0.0,max_cap=0.0,max_unpaired_usd=0.0,max_rest=0.0,qual_s=0.0)
    for i in range(len(ss)-1):
        t0,b0,o0,v0,L0=ss[i]; t1,b1,o1,v1,L1=ss[i+1]
        if t1-t0>50 or not b0 or not o0: continue
        if t0<ws+60 or t0>we-90: continue
        dtm=t1-t0; R["obs_s"]+=dtm
        book=md(b0,o0)
        # the account's minimum-liquidity gate, as the lane applies it: no NEW bid while either best price shows
        # fewer than 10 contracts (completions are not gated)
        gate=max(b0)[1]<10 or min(o0)[1]<10
        qq=CR.ra_quotes(book_md=book,program=program,tick=T,pos=pos,cost=cost,slug=slug,seconds_left=we-t0,paid_fraction=1,
                        c={"clip":str(q),"pair_cap":PAIR_CAP,"complete_max_pair":PAIR_CAP,"ignore_net":True})
        live=[(s,qq[s]["px"],qq[s]["qty"],qq[s]["role"]) for s in ("YES","NO") if qq.get(s) and not (gate and qq[s]["role"]=="open")]
        if not live: continue
        m=CR.assess(book,program,T,[(s,p,z) for s,p,z,_ in live])
        R["quote_s"]+=dtm; R["share_s"]+=m["share"]*dtm      # a resting completion scores too
        if m["pays"]: R["qual_s"]+=dtm
        rest=sum(float(p)*float(z) for _,p,z,_ in live); held=float(cost["YES"]+cost["NO"])
        R["max_rest"]=max(R["max_rest"],rest); R["max_cap"]=max(R["max_cap"],rest+held)
        dv=v1-v0
        if dv<=0 or not b1 or not o1: continue
        bb1=max(x[0] for x in b1); ba1=min(x[0] for x in o1)
        for s,p,z,_ in live:
            p=float(p)
            if s=="YES": hit=(L1<=p+1e-9) or (bb1<p-1e-9)
            else:
                ya=1-p; hit=(L1>=ya-1e-9) or (ba1>ya+1e-9)
            if not hit: continue
            f=min(float(z),dv)
            pos[s]+=D(str(f)); cost[s]+=D(str(f))*D(str(p)); R["fills"]+=1; R["contracts"]+=f
        y,n=float(pos["YES"]),float(pos["NO"])
        if y!=n:
            h="YES" if y>n else "NO"; R["max_unpaired_usd"]=max(R["max_unpaired_usd"],abs(y-n)*float(cost[h])/float(pos[h]))
    y,n=float(pos["YES"]),float(pos["NO"]); paid=float(cost["YES"]+cost["NO"])
    last=ss[-1]; mid=(max(x[0] for x in last[1])+min(x[0] for x in last[2]))/2 if last[1] and last[2] else None
    R["settled"]=out is not None
    px=out if out is not None else mid
    R["pnl"]=(y*px+n*(1-px)-paid) if px is not None else None
    R["pairs"]=min(y,n); R["pair_edge"]=None
    if min(y,n)>0:
        hy="YES" if y>=n else "NO"; ly="NO" if hy=="YES" else "YES"
        R["pair_edge"]=min(y,n)-(float(cost[ly])+float(cost[hy])*min(y,n)/float(pos[hy]))
    R["residual"]=abs(y-n); R["worst_residual_usd"]=R["max_unpaired_usd"]
    return R
res={}
for slug in sorted(snaps):
    if slug not in meta: continue
    for q in QS:
        for ucap in (q,2*q):
            res.setdefault(slug,{})["%d_%d"%(q,ucap)]=replay(slug,q,ucap)
json.dump({"meta":meta,"res":res,"label":"MODELLED replay of the lane's own rule; fills are an upper bound; not money"},open(sys.argv[3],"w"))
# summary per (asset, series, q, ucap=q)
agg=collections.defaultdict(list)
for slug,d in res.items():
    for k,R in d.items():
        q,u=k.split("_")
        if u==q and R["obs_s"]>=600: agg[(key(slug),int(q))].append((slug,R))
for (ks,q),rows in sorted(agg.items()):
    obs=sum(R["obs_s"] for _,R in rows)/3600; share=sum(R["share_s"] for _,R in rows)/max(1e-9,sum(R["obs_s"] for _,R in rows))
    pn=[R["pnl"]/(R["obs_s"]/3600) for _,R in rows if R["pnl"] is not None]
    mean=sum(pn)/len(pn) if pn else None; se=(math.sqrt(sum((x-mean)**2 for x in pn)/(len(pn)-1))/math.sqrt(len(pn))) if len(pn)>1 else None
    print(ks,q,"win",len(rows),"obs_h",round(obs,2),"share",round(share,5),"quote%",round(100*sum(R["quote_s"] for _,R in rows)/sum(R["obs_s"] for _,R in rows)),
          "contracts/h",round(sum(R["contracts"] for _,R in rows)/obs,1),"pnl$/h",None if mean is None else round(mean,3),"se",None if se is None else round(se,3),
          "settled",sum(1 for _,R in rows if R["settled"]),"maxcap$",round(max(R["max_cap"] for _,R in rows),1),"maxunp$",round(max(R["max_unpaired_usd"] for _,R in rows),1))
