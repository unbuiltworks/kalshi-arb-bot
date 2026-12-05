"""Stateless lock-and-grow (the form the controller can implement in trajectory_floor without per-window state):
    w >= M (absolute guarantee threshold)  -> floor = w   (no fill may lower an earned guarantee >= M)
    0 <= w < M                             -> floor = w - dip (live trajectory growth rule, dip 0.02)
    w < 0                                  -> floor = w   (completion/repair only; live rule)
Because w can never fall once >= M, w is then the peak guarantee. M=0 is strict lock-preserve; M=inf is live.
Reports settled delta vs live, placebo percentile, losing windows, end guarantee, guarantee given back after
reaching M (must be 0 except leakage), capital."""
import io,contextlib,os,sys,collections,random,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
from classes import split
import growprotect as G
def run(slug,M):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};drop=0.0;elig=[];peak=None
    for i,(t,s,q,p,o) in enumerate(L.fills_of(slug)):
        w=L.mp(inv);held=inv['UP'][0]+inv['DOWN'][0]>0
        if held and w>=M-1e-12 and w>=-1e-12:
            elig.append(i);ok=0.0
            for n in range(int(round(q*100)),0,-1):
                qq=n/100;t2={a:b[:] for a,b in inv.items()};t2[s][0]+=qq;t2[s][1]+=qq*p
                if L.mp(t2)>=w-1e-12: ok=qq;break
            drop+=q-ok;q=ok
        if q>1e-12: inv[s][0]+=q;inv[s][1]+=q*p
        w=L.mp(inv)
        if inv['UP'][0]+inv['DOWN'][0]>0 and w>=-1e-12: peak=max(peak if peak is not None else w,w)
    return inv,drop,elig,peak
if __name__=='__main__':
    res={}
    for M in (0.0,0.003,0.005,0.0075,0.01,0.015,9.0):
        out=[];tot=0;tl=0;tb=0;tg=0;tc=0
        for sp in ('EARLY','OOS','FRESH'):
            sl=[s for s in L.W if split(s)==sp];d=[];neg=0;bneg=0;g=0;cap=0;cache=[]
            for s in sl:
                w=L.W[s];up=w['out_up_won']=='True';b=L.f(w['out_settled_pnl'])
                inv,dr,el,pk=run(s,M);p=L.pnl(inv,up);d.append(p-b);neg+=p<-1e-9;bneg+=b<-1e-9
                g+=max(L.mp(inv),0) if pk is not None else 0;cap+=inv['UP'][1]+inv['DOWN'][1];cache.append((s,up,b,el,dr))
            pl=[]
            for seed in range(int(os.environ.get('SEEDS','200'))):
                rng=random.Random(seed);pl.append(sum(L.pnl(G.placebo(s,el,dr,rng),up)-b for s,up,b,el,dr in cache))
            pct=(sum(x<sum(d)-1e-9 for x in pl)+0.5*sum(abs(x-sum(d))<=1e-9 for x in pl))/len(pl)
            out.append('%s d%+.4f pct%.2f losing %d->%d guar %.3f cap %.2f'%(sp,sum(d),pct,bneg,neg,g,cap))
            tot+=sum(d);tl+=neg;tb+=bneg;tg+=g;tc+=cap
        print('M=%-6s | %s || ALL d%+.4f losing %d->%d end-guarantee %.3f capital %.2f'%(M if M<9 else 'live',' | '.join(out),tot,tb,tl,tg,tc),flush=True)
