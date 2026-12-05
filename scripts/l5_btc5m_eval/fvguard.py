"""Subset replay: fair-value-confirmed adverse-move guard. Drop actual fills on side s when the lane's
own BTC fair value for s (p_up or 1-p_up) observed at the STEP BEFORE the fill fell >= THR versus
LOOKBACK seconds earlier. Never adds fills. Chronological: thresholds fixed a priori (0.05/30s, from
the first-fill split) and swept only on EARLY campaigns."""
import io,contextlib,os,sys,collections,statistics as st,random,gzip,csv
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
P=collections.defaultdict(list)
for slug,rows in L.S.items():
    for r in rows:
        if r['why']!='SYNTHETIC_VENUE_FINAL' and L.f(r['p_up']) is not None: P[slug].append((L.f(r['t']),L.f(r['p_up'])))
    P[slug].sort()
def pside(slug,t,side,strict=True):
    v=None
    for tt,p in P[slug]:
        if tt<t or (not strict and tt<=t): v=p
        else: break
    return None if v is None else (v if side=='UP' else 1-v)
def run(slug,THR,LB,lock=False):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};drop=0
    for t,s,q,p,oid in L.fills_of(slug):
        # fill reported at STEP t happened in (prev step, t]; use info strictly before t, ~5s earlier
        a=pside(slug,t-5,s);b=pside(slug,t-5-LB,s)
        guard=a is not None and b is not None and a-b<=-THR
        cur=L.mp(inv)
        if guard:
            # still allow fills that raise the worst outcome (completion), block only those that lower it
            t2={k:v[:] for k,v in inv.items()};t2[s][0]+=q;t2[s][1]+=q*p
            if L.mp(t2)<cur-1e-12: drop+=q;continue
        if lock and cur>=0 and inv['UP'][0]+inv['DOWN'][0]>0:
            ok=0.0
            for n in range(int(round(q*100)),0,-1):
                qq=n/100;t2={k:v[:] for k,v in inv.items()};t2[s][0]+=qq;t2[s][1]+=qq*p
                if L.mp(t2)>=cur-1e-12: ok=qq;break
            drop+=q-ok;q=ok
        if q>0: inv[s][0]+=q;inv[s][1]+=q*p
    return inv,drop
camps=sorted({w['id_campaign'] for w in L.W.values()})
EARLY=[c for c in camps if c<'2026-12-04_1405z'];LATE=[c for c in camps if c>='2026-12-04_1405z']
def ev(cs,**kw):
    d=[];neg=0;loss=0;cap=0;bcap=0;tot=0
    for slug,w in L.W.items():
        if w['id_campaign'] not in cs: continue
        up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
        inv,_=run(slug,**kw);p=L.pnl(inv,up)-fee;b=L.f(w['out_settled_pnl'])
        base,_=L.run(slug,'base')
        d.append(p-b);tot+=p;neg+=p<-1e-9;loss+=min(p,0);cap+=inv['UP'][1]+inv['DOWN'][1];bcap+=base['UP'][1]+base['DOWN'][1]
    n=len(d);se=st.stdev(d)/n**.5
    return dict(pnl=tot,delta=sum(d),t=(sum(d)/n)/se if se else 0,neg=neg,loss=loss,cap=cap,bcap=bcap)
fmt=lambda r:'pnl %+.4f delta %+.4f (t=%.2f) neg %2d loss %+.4f cap %.2f/%.2f'%(r['pnl'],r['delta'],r['t'],r['neg'],r['loss'],r['cap'],r['bcap'])
print('EARLY sweep (selection set):')
for THR in (0.03,0.05,0.08,0.12):
    for LB in (15,30,60):
        print('  THR %.2f LB %2d  %s'%(THR,LB,fmt(ev(EARLY,THR=THR,LB=LB))))
print('OOS (a-priori 0.05/30s):        ',fmt(ev(LATE,THR=0.05,LB=30)))
print('OOS lock-preserve only:          ',fmt(ev(LATE,THR=9,LB=30,lock=True)))
print('OOS fv-guard + lock-preserve:    ',fmt(ev(LATE,THR=0.05,LB=30,lock=True)))
print('EARLY fv-guard + lock-preserve:  ',fmt(ev(EARLY,THR=0.05,LB=30,lock=True)))
print('ALL fv-guard 0.05/30:            ',fmt(ev(camps,THR=0.05,LB=30)))
print('ALL fv-guard + lock:             ',fmt(ev(camps,THR=0.05,LB=30,lock=True)))
