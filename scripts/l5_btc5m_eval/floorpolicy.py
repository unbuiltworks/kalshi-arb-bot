"""Objectives 2+3: which post-lock floor rule improves settled P&L beyond merely trading less?
Policies (subset replay of venue fills; truncate in 0.01 steps; never invents fills):
  keep@T : from t>=T, once locked, no fill may lower the current floor (existing 6743a6acf behaviour when T=0)
  zero@T : from t>=T, once locked, no fill may take the floor below 0 (dips allowed only inside the cushion)
  stop   : drop every fill after the first lock (pure 'trading less' reference)
Placebo for each policy: drop the same contracts per window uniformly at random among fills after first lock
(and after T), 300 seeds. Policy must beat its placebo, not just the base."""
import io,contextlib,os,sys,random,statistics as st,collections
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
from classes import split
def locked(inv): return inv['UP'][0]>0 and inv['DOWN'][0]>0 and L.mp(inv)>=-1e-12
def run(slug,kind,T):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};was=False;drop=0.0;elig=[]
    for i,(t,s,q,p,o) in enumerate(L.fills_of(slug)):
        if locked(inv): was=True
        if was and t>=T: elig.append(i)
        floor=None;cur=L.mp(inv)
        if was and t>=T:
            if kind=='stop': floor=1e9
            elif kind=='keep' and cur>=-1e-12: floor=cur
            elif kind=='zero' and cur>=-1e-12: floor=0.0
        if floor is not None:
            ok=0.0
            for n in range(int(round(q*100)),0,-1):
                qq=n/100;t2={a:b[:] for a,b in inv.items()};t2[s][0]+=qq;t2[s][1]+=qq*p
                if L.mp(t2)>=floor-1e-12: ok=qq;break
            drop+=q-ok;q=ok
        if q>1e-12: inv[s][0]+=q;inv[s][1]+=q*p
    return inv,drop,elig
def placebo(slug,elig,target,rng):
    fl=L.fills_of(slug);units=[(i,n) for i in elig for n in range(int(round(fl[i][2]*100)))]
    k=min(len(units),int(round(target*100)));cnt=collections.Counter(i for i,_ in rng.sample(units,k))
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
    for i,(t,s,q,p,o) in enumerate(fl):
        q-=cnt[i]/100
        if q>1e-9: inv[s][0]+=q;inv[s][1]+=q*p
    return inv
def evaluate(kind,T,seeds=300):
    out={}
    for sp in ('EARLY','OOS','FRESH'):
        rows=[(s,w) for s,w in L.W.items() if split(s)==sp];d=[];loss=0;bl=0;cap=0;bcap=0;cache=[]
        for s,w in rows:
            up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0;b=L.f(w['out_settled_pnl'])
            inv,dr,el=run(s,kind,T);p=L.pnl(inv,up)-fee;d.append(p-b);loss+=min(p,0);bl+=min(b,0)
            cap+=inv['UP'][1]+inv['DOWN'][1];base,_,_=run(s,'none',T);bcap+=base['UP'][1]+base['DOWN'][1]
            cache.append((s,up,fee,b,el,dr))
        pl=[]
        for seed in range(seeds):
            rng=random.Random(seed);pl.append(sum(L.pnl(placebo(s,el,dr,rng),up)-fee-b for s,up,fee,b,el,dr in cache))
        n=len(d);m=sum(d)/n;se=(st.stdev(d)/n**.5) or 1e-9
        out[sp]=dict(n=n,delta=sum(d),t=m/se,imp=sum(x>1e-9 for x in d),wor=sum(x<-1e-9 for x in d),loss=loss,bloss=bl,cap=cap,bcap=bcap,
                     plmean=st.mean(pl),pct=sum(x<sum(d) for x in pl)/len(pl))
    return out
if __name__=='__main__':
    pols=[('stop',0)]+[('keep',T) for T in (0,30,60,90,120,180)]+[('zero',T) for T in (0,30,60,90,120,180)]
    for kind,T in pols:
        r=evaluate(kind,T,seeds=int(os.environ.get('SEEDS','200')))
        print('%-4s T=%3d | '%(kind,T)+' | '.join('%s n%2d d%+.4f t%+.2f +%2d/-%2d loss %+.3f(b %+.3f) cap %.2f/%.2f plc %+.4f pct %.2f'%(
            sp,x['n'],x['delta'],x['t'],x['imp'],x['wor'],x['loss'],x['bloss'],x['cap'],x['bcap'],x['plmean'],x['pct']) for sp,x in r.items()))
