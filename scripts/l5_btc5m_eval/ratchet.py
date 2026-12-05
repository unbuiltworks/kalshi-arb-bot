"""Lock-and-grow candidates (item 6). Once locked, every fill is held to
    floor_t = max(w_t - dip, R_t),   R_t = rho * G_peak_t   (fraction of the best guarantee ever reached),
and floor is never above the current worst w_t for repairs (if w_t < R_t only floor-raising fills pass).
rho=1 is strict lock-preserve; rho=0 with dip=0.02 is ~the live trajectory rule but never below zero.
Also 'grow-from-peak' variants that let growth re-risk only profit earned ABOVE the first lock:
    R_t = G_first + beta*(G_peak_t - G_first).
Subset replay; truncate in 0.01 steps; nothing invented."""
import io,contextlib,os,sys,collections,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
from classes import split
def run(slug,kind,par,dip=0.02):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};first=None;peak=None;drop=0.0
    for t,s,q,p,o in L.fills_of(slug):
        w=L.mp(inv)
        if first is not None:
            R=par*peak if kind=='rho' else first+par*(peak-first)
            floor=max(w-dip,R) if w>=R-1e-12 else w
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
    return inv,first,peak,drop
if __name__=='__main__':
    pols=[('base',None)]+[('rho',r) for r in (1.0,0.75,0.5,0.25,0.0)]+[('beta',b) for b in (0.5,0.0)]
    for sp in ('93','FRESH','ALL'):
        sl=[s for s in L.W if (sp=='ALL') or (sp=='93' and split(s)!='FRESH') or (sp=='FRESH' and split(s)=='FRESH')]
        base={}
        for kind,par in pols:
            tot=0;neg=0;guar=0;peak=0;cap=0;d=[]
            for s in sl:
                w=L.W[s];up=w['out_up_won']=='True'
                if kind=='base': inv,first,pk,_=run(s,'rho',-1e9,dip=1e9)
                else: inv,first,pk,_=run(s,kind,par)
                p=L.pnl(inv,up);tot+=p;neg+=p<-1e-9;guar+=max(L.mp(inv),0) if first is not None else 0;peak+=pk or 0;cap+=inv['UP'][1]+inv['DOWN'][1]
                if kind=='base': base[s]=p
                d.append(p-base[s])
            t=st.mean(d)/(st.stdev(d)/len(d)**.5) if st.stdev(d)>0 else 0
            print('%-5s %-5s %5s  settled %+.4f (d %+.4f t %+.2f)  losing %2d  end-guarantee %.4f  peak-guarantee %.4f  capital %.2f'%(sp,kind,'' if par is None else par,tot,sum(d),t,neg,guar,peak,cap))
