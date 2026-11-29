"""Modelled fills of a resting 2-contract bid from recorded public books: fill rate, 60 s markout,
settlement P&L, pair completion at pair cost <= 0.97. UPPER-BOUND FILL MODEL on 30 s snapshots;
BOOK STATE ONLY -- never a fill of ours, never P&L of ours."""
import sys, json, gzip, collections, math, time
sys.path.insert(0, sys.argv[1]); import lib
CLIP=2.0; CAP=0.97
def opn(p): return gzip.open(p,"rt") if p.endswith(".gz") else open(p)
def key(slug):
    a={"cpc-btc":"btc","cpceth-eth":"eth","cpcsol-sol":"sol","cpcxrp-xrp":"xrp"}[slug.split("-updown-")[0]]
    return a, slug.split("-updown-")[1][:2]
snaps=collections.defaultdict(list)
for path in sys.argv[2].split(","):
    for l in opn(path):
        r=json.loads(l)
        if r.get("err"): continue
        if "bids" in r:
            if not r["bids"] or not r["offers"]: continue
            bb=max(x[0] for x in r["bids"]); ba=min(x[0] for x in r["offers"]); s=r.get("stats") or {}
            v=float(s.get("sharesTraded") or 0); L=float((s.get("lastTradePx") or {}).get("value") or "nan")
            snaps[r["slug"]].append((r["t"],bb,ba,v,L,True))
        elif r.get("bid") is not None and r.get("ask") is not None:
            snaps[r["slug"]].append((r["t"],r["bid"],r["ask"],float("nan"),float("nan"),False))
outc={}; win={}
for slug in snaps:
    try:
        m=lib.get("/v1/market/slug/"+slug)["market"]; a=m.get("assetPriceTerms") or {}
        op=json.loads(m.get("outcomePrices") or "[]")
        import datetime as dt
        f=lambda x: dt.datetime.fromisoformat(x.replace("Z","+00:00")).timestamp()
        win[slug]=(f(a["windowStart"]),f(a["windowEnd"]))
        if m.get("status")=="MARKET_STATUS_RESOLVED" and op in (["1","0"],["0","1"]): outc[slug]=1.0 if op[0]=="1" else 0.0
    except Exception as e: print("meta err",slug,e)
    time.sleep(0.15)
agg=collections.defaultdict(lambda: collections.defaultdict(float)); detail=collections.defaultdict(list)
for slug,ss in snaps.items():
    ss.sort(); a,ser=key(slug); ws,we=win.get(slug,(None,None))
    if ws is None: continue
    out=outc.get(slug)
    for k,crit in [(k,c) for k in (0,1,2) for c in (("vol_confirmed","through") if ss[0][5] else ("through",))]:
        g=agg[(a,ser,k,crit)]
        for i in range(len(ss)-1):
            t0,bb0,ba0,v0,L0,full=ss[i]; t1,bb1,ba1,v1,L1,_=ss[i+1]
            if t1-t0>50 or bb0>=ba0: continue
            if t0<ws+60 or t0>we-90: continue          # the lane's own open delay and pull
            if not (0.05<=bb0-0.01*k and ba0+0.01*k<=0.95): continue
            g["quote_s"]+=t1-t0
            full=full and crit=="vol_confirmed"
            dv=(v1-v0) if full else float("nan")
            for side in ("YES","NO"):
                if side=="YES":
                    p=round(bb0-0.01*k,2)
                    hit=((dv>0 and L1<=p+1e-9) or (bb1<p-1e-9 and dv>0)) if full else (ba1<=p+1e-9)
                    paid=p
                else:
                    ya=round(ba0+0.01*k,2); paid=round(1-ya,2)
                    hit=((dv>0 and L1>=ya-1e-9) or (ba1>ya+1e-9 and dv>0)) if full else (bb1>=ya-1e-9)
                if not hit: continue
                q=min(CLIP,dv) if full else CLIP
                if q<=0: continue
                g["fills"]+=1; g["contracts"]+=q
                # 60 s markout on the mid
                j=next((x for x in ss[i+1:] if x[0]>=t1+60),None)
                if j:
                    mid=(j[1]+j[2])/2; mo=(mid-paid) if side=="YES" else ((1-mid)-paid)
                    g["mo60_usd"]+=mo*q; g["mo60_n"]+=q
                if out is not None:
                    pnl=(out-paid) if side=="YES" else ((1-out)-paid)
                    g["settle_usd"]+=pnl*q; g["settle_n"]+=q; g["settle_sq"]+=pnl*pnl*q
                    detail[(a,ser,k,crit)].append((slug[-15:],side,paid,pnl))
                # completion: the opposite bid at CAP - paid filled before the pull?
                need=round(CAP-paid,2); done=False
                for x0,x1 in zip(ss[i+1:],ss[i+2:]):
                    if x0[0]>we-90 or x1[0]-x0[0]>50: break
                    d2=(x1[3]-x0[3]) if full else float("nan")
                    if side=="YES":   # complete with NO bid at need -> YES trades at >= 1-need
                        ya=round(1-need,2)
                        c=((d2>0 and x1[4]>=ya-1e-9) or (x1[2]>ya+1e-9 and d2>0)) if full else (x1[1]>=ya-1e-9)
                    else:
                        c=((d2>0 and x1[4]<=need+1e-9) or (x1[1]<need-1e-9 and d2>0)) if full else (x1[2]<=need+1e-9)
                    if c: done=True; break
                g["completed"]+=1 if done else 0
res={}
for (a,ser,k,kind),g in sorted(agg.items()):
    h=g["quote_s"]/3600
    if h<=0: continue
    r={"quote_hours":round(h,2),"fills":int(g["fills"]),"contracts_per_hour_both_sides":round(g["contracts"]/h,2),
       "mo60_per_contract":round(g["mo60_usd"]/g["mo60_n"],4) if g["mo60_n"] else None,
       "settle_per_contract":round(g["settle_usd"]/g["settle_n"],4) if g["settle_n"] else None,"settled_contracts":g["settle_n"],
       "settle_usd_per_hour":round(g["settle_usd"]/h,3) if g["settle_n"] else None,
       "mo60_usd_per_hour":round(g["mo60_usd"]/h,3) if g["mo60_n"] else None,
       "pair_completion_prob":round(g["completed"]/g["fills"],3) if g["fills"] else None,
       "settle_se":(round(math.sqrt(max(0,g["settle_sq"]/g["settle_n"]-(g["settle_usd"]/g["settle_n"])**2)/max(1,g["fills"])),4) if g["settle_n"] else None),
       "windows":len({d[0] for d in detail[(a,ser,k,kind)]})}
    res["%s_%s_k%d_%s"%(a,ser,k,kind)]=r; print(a,ser,"k=%d"%k,kind,r)
json.dump({"res":res,"windows":{s:[win[s],outc.get(s),len(snaps[s])] for s in win}},open(sys.argv[3],"w"),indent=1)
