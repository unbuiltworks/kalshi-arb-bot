"""Is lock-preserve better than merely trading less? Placebo: drop the SAME number of contracts per window,
chosen at random among fills after the first lock (same eligible set), 500 seeds. Compare net P&L and losses."""
import io,contextlib,os,sys,random,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
def placebo(slug,target_drop,rng):
    fl=L.fills_of(slug);inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};locked_i=None
    for i,(t,s,q,p,o) in enumerate(fl):
        if L.mp(inv)>=0 and inv['UP'][0]+inv['DOWN'][0]>0: locked_i=i;break
        inv[s][0]+=q;inv[s][1]+=q*p
    if locked_i is None or target_drop<=0: 
        inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
        for t,s,q,p,o in fl: inv[s][0]+=q;inv[s][1]+=q*p
        return inv
    units=[(i,n) for i in range(locked_i,len(fl)) for n in range(int(round(fl[i][2]*100)))]
    k=min(len(units),int(round(target_drop*100)));drop=set(rng.sample(units,k))
    cnt={}
    for i,n in drop: cnt[i]=cnt.get(i,0)+1
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
    for i,(t,s,q,p,o) in enumerate(fl):
        q=q-cnt.get(i,0)/100
        if q>1e-9: inv[s][0]+=q;inv[s][1]+=q*p
    return inv
camps=sorted({w['id_campaign'] for w in L.W.values()})
for name,cs in (('ALL',camps),('OOS',[c for c in camps if c>='2026-12-04_1405z'])):
    rows=[(s,w) for s,w in L.W.items() if w['id_campaign'] in cs]
    lk=0;lkl=0;base=0;basel=0;drops={}
    for s,w in rows:
        up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
        inv,dr=L.run(s,'lockkeep');p=L.pnl(inv,up)-fee;lk+=p;lkl+=min(p,0);drops[s]=dr
        b=L.f(w['out_settled_pnl']);base+=b;basel+=min(b,0)
    res=[];resl=[]
    for seed in range(500):
        rng=random.Random(seed);tot=0;tl=0
        for s,w in rows:
            up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
            p=L.pnl(placebo(s,drops[s],rng),up)-fee;tot+=p;tl+=min(p,0)
        res.append(tot);resl.append(tl)
    res.sort();resl.sort()
    print('%s base pnl %+.4f loss %+.4f | lock-preserve pnl %+.4f loss %+.4f | random same-size drop: pnl mean %+.4f [5%% %+.4f, 95%% %+.4f] loss mean %+.4f | lock pnl percentile %.2f, loss percentile %.2f'%(
        name,base,basel,lk,lkl,st.mean(res),res[25],res[475],st.mean(resl),sum(x<lk for x in res)/500,sum(x<lkl for x in resl)/500))
