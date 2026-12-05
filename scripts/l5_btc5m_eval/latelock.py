import sys,collections,io,contextlib
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
def run(slug,T):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};drop=0
    for t,s,q,p,oid in L.fills_of(slug):
        cur=L.mp(inv)
        if t>=T and cur>=0 and inv['UP'][0]+inv['DOWN'][0]>0:
            ok=0.0
            for n in range(int(round(q*100)),0,-1):
                qq=n/100;t2={a:b[:] for a,b in inv.items()};t2[s][0]+=qq;t2[s][1]+=qq*p
                if L.mp(t2)>=cur-1e-12: ok=qq;break
            drop+=q-ok;q=ok
        if q>0: inv[s][0]+=q;inv[s][1]+=q*p
    return inv,drop
camps=sorted({w['id_campaign'] for w in L.W.values()})
EARLY=[c for c in camps if c<'2026-12-04_1405z'];LATE=[c for c in camps if c>='2026-12-04_1405z']
def ev(T,cs):
    tot=0;base=0;neg=0;loss=0;cap=0;bcap=0
    for slug,w in L.W.items():
        if w['id_campaign'] not in cs: continue
        up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
        inv,_=run(slug,T);p=L.pnl(inv,up)-fee;b=L.f(w['out_settled_pnl'])
        tot+=p;base+=b;neg+=p<-1e-9;loss+=min(p,0);cap+=inv['UP'][1]+inv['DOWN'][1]
    return tot,base,neg,loss,cap
print('EARLY',EARLY);print('LATE',LATE)
for T in (0,60,120,150,180,210,240,270,999):
    e=ev(T,EARLY);l=ev(T,LATE)
    print('T=%3d  early pnl %.4f (base %.4f) neg %2d loss %.4f cap %.2f | OOS pnl %.4f (base %.4f) neg %2d loss %.4f cap %.2f'%(T,*e,*l))
