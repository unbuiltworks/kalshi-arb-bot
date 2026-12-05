"""Grow-then-protect (item 6, lock AND grow). Before the guarantee has grown, the live rule applies unchanged
(trajectory dip allowed). Once the locked floor has reached G_first + m (growth realized), every later fill is held
to floor = rho * G_peak (rho=1: the best guarantee reached is never given back). Placebo: the same contracts dropped
uniformly at random among fills after the protection point, 200 seeds."""
import io,contextlib,os,sys,collections,random,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
from classes import split
def run(slug,m,rho):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};first=None;peak=None;on=False;drop=0.0;elig=[]
    for i,(t,s,q,p,o) in enumerate(L.fills_of(slug)):
        if on:
            elig.append(i);floor=rho*peak;w=L.mp(inv)
            if w<floor-1e-12: floor=w
            ok=0.0
            for n in range(int(round(q*100)),0,-1):
                qq=n/100;t2={a:b[:] for a,b in inv.items()};t2[s][0]+=qq;t2[s][1]+=qq*p
                if L.mp(t2)>=floor-1e-12: ok=qq;break
            drop+=q-ok;q=ok
        if q>1e-12: inv[s][0]+=q;inv[s][1]+=q*p
        w=L.mp(inv)
        if inv['UP'][0]+inv['DOWN'][0]>0 and w>=-1e-12:
            if first is None: first=w
            peak=max(peak if peak is not None else w,w)
            if w>=first+m-1e-12 and (m>0 or True) and peak>first+1e-12 if m>0 else (w>=first): pass
        if first is not None and not on and peak is not None and peak>=first+m-1e-12 and (m==0 or peak>first): on=True
    return inv,drop,elig,peak
def placebo(slug,elig,target,rng):
    fl=L.fills_of(slug);units=[(i,n) for i in elig for n in range(int(round(fl[i][2]*100)))]
    c=collections.Counter(i for i,_ in rng.sample(units,min(len(units),int(round(target*100)))))
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
    for i,(t,s,q,p,o) in enumerate(fl):
        q-=c[i]/100
        if q>1e-9: inv[s][0]+=q;inv[s][1]+=q*p
    return inv
if __name__=='__main__':
    for m in (0.0,0.002,0.005,0.01):
        for rho in (1.0,0.5):
            out=[]
            for sp in ('EARLY','OOS','FRESH'):
                sl=[s for s in L.W if split(s)==sp];d=[];neg=0;bneg=0;g=0;bg=0;cache=[]
                for s in sl:
                    w=L.W[s];up=w['out_up_won']=='True';b=L.f(w['out_settled_pnl'])
                    inv,dr,el,pk=run(s,m,rho);p=L.pnl(inv,up);d.append(p-b);neg+=p<-1e-9;bneg+=b<-1e-9;g+=max(L.mp(inv),0)
                    cache.append((s,up,b,el,dr))
                pl=[]
                for seed in range(200):
                    rng=random.Random(seed);pl.append(sum(L.pnl(placebo(s,el,dr,rng),up)-b for s,up,b,el,dr in cache))
                out.append('%s d%+.4f pct%.2f losing %d->%d guar %.3f'%(sp,sum(d),sum(x<sum(d) for x in pl)/200,bneg,neg,g))
            print('m=%.3f rho=%.1f | '%(m,rho)+' | '.join(out),flush=True)
