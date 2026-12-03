import pickle,collections as C,statistics as st,json
S="/tmp/claude-0/-home-user-kalshi-arb-bot/28b833c0-379f-504e-93f3-11b00c905c6f/scratchpad"
res=pickle.load(open(S+"/t_U2.pkl","rb"))
ww=lambda p:p[0]>0 and p[1]>0
TICK=0.01
def own(b,a): return {"UP":(b,a),"DOWN":(round(1-a,4),round(1-b,4))}
def sim_best_bid(smp,side,t0,budget,y,step=5.0,clip=0.05,rq=2):
    """Repeated best-bid accumulation on one side from t0: one resting clip at
    the best bid, re-placed when the bid moves >=2 ticks, filled on
    trade-through (replay rule), until the side budget or t=270."""
    spent=q=0.0;o=None;last=-99
    for (t,b,a) in smp:
        if t<t0: continue
        if t>=300: break
        bb,aa=own(b,a)[side]
        if o and aa<=o[0]-TICK+1e-9:
            spent+=o[0]*o[1];q+=o[1];o=None
        if t-last<step: continue
        last=t
        if t>=270: o=None;continue
        if o and abs(bb-o[0])>=rq*TICK-1e-9: o=None
        if o is None and 0<bb<1:
            qq=round(clip/bb,2) if bb>0 else 0
            if qq>0 and spent+bb*qq<=budget+1e-9: o=(bb,qq)
    return q,spent,(q if y==side else 0)-spent
rows=[]
for w,r in res.items():
    L=r["log"];f=[e for e in L if e["ev"].startswith("FILL")]
    if not f or any(ww(e["after"]) for e in f): continue
    y=r["y"];first=f[0];fs=first["side"];opp="DOWN" if fs=="UP" else "UP"
    impossible=True
    # opposite favourite after first fill
    opp_fav=False;fs_min=1
    for (t,b,a) in r["smp"]:
        if t<first["t"] or t>=300: continue
        m={"UP":(b+a)/2,"DOWN":1-(b+a)/2}
        if m[opp]>0.5: opp_fav=True
    dec=[e for e in L if e["ev"]=="DECIDE" and e["t"]>first["t"]]
    whys=C.Counter(e["why"] for e in dec)
    places=sum(1 for e in dec for o in e["orders"] if o.get("op","PLACE")=="PLACE" and "price" in o)
    fills_after=len(f)-1
    fin=f[-1]["pos"];cost=fin["UP"]-f[-1]["after"][0]
    # counterfactual: repeated best-bid accumulation on each side from first fill, within remaining $0.30 side cap
    spent_side={s:sum(e["px"]*e["qty"] for e in f if e["side"]==s) for s in ("UP","DOWN")}
    cf={}
    for s in ("UP","DOWN"):
        q,sp,pnl=sim_best_bid(r["smp"],s,first["t"],max(0,0.30-spent_side[s]),y)
        cf[s]=(q,sp,pnl)
    rows.append(dict(w=w,net=r["net"],fs=fs,fs_won=(y==fs),opp_fav=opp_fav,places=places,fills_after=fills_after,
        whys=dict(whys),final=fin,cost=cost,cf_heavy=cf[fs],cf_light=cf[opp]))
n=len(rows)
print("non-WW traded windows",n,"net",round(sum(x["net"] for x in rows),3))
print("first-filled side WON:",sum(x["fs_won"] for x in rows),"/",n)
print("opposite side became favourite (mid>0.5) after first fill:",sum(x["opp_fav"] for x in rows))
print("net when first side won",round(sum(x["net"] for x in rows if x["fs_won"]),3),"lost",round(sum(x["net"] for x in rows if not x["fs_won"]),3))
print("orders placed after first fill: median",st.median(x["places"] for x in rows),"windows with 0 further placements",sum(x["places"]==0 for x in rows))
print("fills after first fill: median",st.median(x["fills_after"] for x in rows),"windows with 0",sum(x["fills_after"]==0 for x in rows))
print("final contracts mean %.3f, spend mean $%.4f"%(st.mean(x["final"]["UP"]+x["final"]["DOWN"] for x in rows),st.mean(x["cost"] for x in rows)))
agg=C.Counter()
for x in rows: agg.update(x["whys"])
tot=sum(agg.values());print("decisions after first fill:",[(k,v,round(100*v/tot,1)) for k,v in agg.most_common(6)])
for k,lab in (("cf_heavy","first-filled side"),("cf_light","opposite side")):
    q=sum(x[k][0] for x in rows);sp=sum(x[k][1] for x in rows);p=sum(x[k][2] for x in rows)
    print(f"counterfactual repeated best-bid on {lab}: shares {q:.2f} spend ${sp:.3f} settled pnl ${p:.3f} ({100*p/sp if sp else 0:.1f}% of spend)")
both=sum(x["cf_heavy"][2]+x["cf_light"][2] for x in rows);print("both sides:",round(both,3))
json.dump(rows,open(S+"/loss296.json","w"),default=str)
