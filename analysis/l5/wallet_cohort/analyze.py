import os
import json, os, sys, numpy as np, collections, hashlib
SPORT=set("nba nfl nhl mlb epl cs2 dota2 lol val atp wta ncaab cfb cbb ucl uel lal bun sea fl1 mls ufc boxing mma golf f1 nascar wnba kbo npb ipl cricket tennis soccer ser lig".split())
RAW=os.environ.get("COHORT_RAW","./raw"); OUT=sys.argv[1]
S=json.load(open(f"{RAW}/sample.json")); res=json.load(open(f"{RAW}/res.json")); tape=json.load(open(f"{RAW}/tape.json"))
def payout(c):
    r=res.get(c)
    if not r or not r.get("closed") or not r.get("p"): return None
    p=[float(x) for x in json.loads(r["p"])]
    if not all(x in (0.0,1.0) or abs(x-0.5)<1e-9 for x in p): return None
    return p
# token price paths from tape for markouts
tp=collections.defaultdict(list)
for c,v in tape.items():
    for r in v["rows"]: tp[r["token_id"]].append((r["timestamp"],r["price"]))
for k in tp: tp[k].sort()
def fut(tok,t,h):
    a=tp.get(tok)
    if not a: return None
    import bisect
    i=bisect.bisect_left(a,(t+h,-1))
    return a[i][1] if i<len(a) else None
rows=[]; keymap={}
for n,(w,src) in enumerate(sorted(S.items(),key=lambda x:hashlib.sha256(x[0].encode()).hexdigest())):
    cid=f"C{n:03d}"; keymap[cid]=w
    d=json.load(open(f"{RAW}/w/{w}.json")); act=d["act"]
    trades=[a for a in act if a["type"]=="TRADE"]
    if not trades: rows.append({"cid":cid,"src":src,"n_trades":0}); continue
    ts=[a["timestamp"] for a in act]; cov0,cov1=min(ts),max(ts); trunc=len(act)>=5900
    inc={t:sum(a["usdc_size"] for a in act if a["type"]==t) for t in ["REWARD","MAKER_REBATE","TAKER_REBATE"]}
    byc=collections.defaultdict(list)
    for a in act:
        if a.get("condition_id"): byc[a["condition_id"]].append(a)
    C=[]
    for c,L in byc.items():
        L.sort(key=lambda a:a["timestamp"]); first=L[0]["timestamp"]
        if trunc and first<cov0+6*3600: continue
        if any(a["type"]=="TRADE" and a["side"]=="SELL" for a in L) and not any(a["type"]=="TRADE" and a["side"]=="BUY" for a in L) and not any(a["type"]=="SPLIT" for a in L): continue  # pre-window inventory
        p=payout(c); cash=0; q=[0.0,0.0]; B=[0.0,0.0]; Cst=[0.0,0.0]; nb=0; ns=0; buys_t=[]; fee=0; taker_n=0; mk=[]; bprices=[]
        red=0; binary=True
        for a in L:
            t=a["type"]; s=a["size"]; u=a["usdc_size"]; oi=a.get("outcome_index")
            if t=="TRADE":
                if oi not in (0,1): binary=False; continue
                f=u-s*a["price"] if a["side"]=="BUY" else s*a["price"]-u
                if f>1e-6: taker_n+=1
                if a["side"]=="BUY": q[oi]+=s; cash-=u; B[oi]+=s; Cst[oi]+=u; nb+=1; buys_t.append((a["timestamp"],oi,a["price"]))
                else: q[oi]-=s; cash+=u; ns+=1
                h=fut(a["token_id"],a["timestamp"],300)
                if h is not None: mk.append(((h-a["price"]) if a["side"]=="BUY" else (a["price"]-h))*s)
            elif t=="SPLIT": q[0]+=s;q[1]+=s;cash-=u;B[0]+=s;B[1]+=s;Cst[0]+=u/2;Cst[1]+=u/2
            elif t=="MERGE": q[0]-=s;q[1]-=s;cash+=u
            elif t=="REDEEM": red+=u
        if not binary or nb+ns==0: continue
        if p is not None and len(p)==2:
            pnl=cash+q[0]*p[0]+q[1]*p[1]; status="res"
        elif red>0: pnl=cash+red; status="redeem"; p=None
        else: pnl=None; status="open"
        m=min(B); mp=rp=None
        if pnl is not None and p is not None:
            pa=[Cst[i]/B[i] if B[i]>0 else 0 for i in (0,1)]
            mp=m*(1-pa[0]-pa[1]) if m>0 else 0.0
            k=0 if B[0]>=B[1] else 1; r=B[k]-m; rp=r*(p[k]-pa[k])
        # extends: same-side buys after the first
        ext=better=0
        for i in range(1,len(buys_t)):
            prev=[x for x in buys_t[:i] if x[1]==buys_t[i][1]]
            if prev: ext+=1; better+= buys_t[i][2]<prev[-1][2]
        C.append(dict(c=c,ev=L[0].get("event_slug") or res.get(c,{}) and res[c].get("ev"),first=first,last=L[-1]["timestamp"],pnl=pnl,mp=mp,rp=rp,
            cost=sum(Cst),nb=nb,ns=ns,both=B[0]>0 and B[1]>0,taker_n=taker_n,mk=sum(mk) if mk else None,mkn=len(mk),
            span=(buys_t[-1][0]-buys_t[0][0])/60 if buys_t else 0,ext=ext,better=better,status=status,sell_usd=0))
    R=[x for x in C if x["pnl"] is not None]
    # cross-market: events with >=2 conditions overlapping in time
    ev=collections.defaultdict(list)
    for x in C: ev[x["ev"]].append(x)
    multi=set()
    for e,L in ev.items():
        if e and len(L)>=2:
            L2=sorted(L,key=lambda x:x["first"])
            if any(L2[i+1]["first"]<=max(y["last"] for y in L2[:i+1]) for i in range(len(L2)-1)): multi.add(e)
    days=max(1,(cov1-cov0)/86400)
    # maker share from taker-only vs all
    tk,al=d["tk"],d["al"]; ms=None
    if al:
        lo=max(min(x["timestamp"] for x in al), min(x["timestamp"] for x in tk) if tk and len(tk)>=1000 else 0)
        na=sum(1 for x in al if x["timestamp"]>=lo); nt=sum(1 for x in tk if x["timestamp"]>=lo)
        ms=max(0.0,1-nt/na) if na else None
    nbt=sum(x["nb"] for x in C); nst=sum(x["ns"] for x in C)
    half=np.median([x["first"] for x in R]) if R else 0
    tot=sum(x["pnl"] for x in R); cost=sum(x["cost"] for x in R)
    sports=[x for x in C if x["ev"] and x["ev"].split("-")[0] in SPORT]
    rows.append(dict(cid=cid,src=src,n_trades=nbt+nst,trades_per_day=(nbt+nst)/days,cov_days=round(days,2),truncated=trunc,
        n_cond=len(C),n_res=len(R),pnl=tot,cost=cost,roi=tot/cost if cost else None,
        pnl_matched=sum(x["mp"] or 0 for x in R),pnl_residual=sum(x["rp"] or 0 for x in R),
        pnl_cross=sum(x["pnl"] for x in R if x["ev"] in multi),
        pnl_P1=sum(x["pnl"] for x in R if x["first"]<=half),pnl_P2=sum(x["pnl"] for x in R if x["first"]>half),
        incent=sum(inc.values()),rewards=inc["REWARD"],maker_rebate=inc["MAKER_REBATE"],taker_rebate=inc["TAKER_REBATE"],
        markout5m=sum(x["mk"] for x in C if x["mk"] is not None) if any(x["mkn"] for x in C) else None,markout_n=sum(x["mkn"] for x in C),
        maker_share=ms,fee_taker_share=sum(x["taker_n"] for x in C)/max(1,nbt+nst),
        med_entries=float(np.median([x["nb"] for x in C])),both_share=np.mean([x["both"] for x in C]),
        sell_share=nst/max(1,nbt+nst),cross_share=len(multi)/max(1,len([e for e in ev if e])),
        med_span_min=float(np.median([x["span"] for x in C if x["nb"]>1] or [0])),
        extend_share=sum(x["ext"] for x in C)/max(1,nbt),avgdown_share=sum(x["better"] for x in C)/max(1,sum(x["ext"] for x in C)),
        med_cond_cost=float(np.median([x["cost"] for x in C])),sports_share=len(sports)/max(1,len(C)),
        lb_month=(d["lb"].get("MONTH") or {}).get("pnl"),lb_all=(d["lb"].get("ALL") or {}).get("pnl"),
        P1_feats=None))
    # P1 features for chronological test
    C1=[x for x in C if x["first"]<=half]
    if C1: rows[-1]["P1"]=dict(med_entries=float(np.median([x["nb"] for x in C1])),both_share=float(np.mean([x["both"] for x in C1])),
        extend_share=sum(x["ext"] for x in C1)/max(1,sum(x["nb"] for x in C1)),fee_taker_share=sum(x["taker_n"] for x in C1)/max(1,sum(x["nb"]+x["ns"] for x in C1)),
        sell_share=sum(x["ns"] for x in C1)/max(1,sum(x["nb"]+x["ns"] for x in C1)))
json.dump(keymap,open("./keymap_PRIVATE.json","w"))
json.dump(rows,open(f"{RAW}/../rows.json","w"),default=float)
print(len(rows))
