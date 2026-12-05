"""Objective 1: windows that never reached win-win. For each: first fill, whether the opposite side EVER filled,
and the best executable completion of the residual seen in the book afterwards (displayed opposite ask +1 tick,
full taker fee 0.0695*a*(1-a), depth >= residual), i.e. the cheapest pair cost actually available.
Also the same for windows that did lock, as a reference."""
import io,contextlib,os,sys,collections,json
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
from classes import split,traj
FEE=0.0695
out=[]
for slug,w in L.W.items():
    fl=L.fills_of(slug)
    if not fl: continue
    inv,first,mx,n=traj(slug)
    st=sorted([r for r in L.S[slug] if r['why']!='SYNTHETIC_VENUE_FINAL'],key=lambda r:L.f(r['t']))
    t0,s0,q0,p0,o0=fl[0];opp='DOWN' if s0=='UP' else 'UP'
    best=9;bt=None;inv2={'UP':[0,0],'DOWN':[0,0]};i=0;best_mid=9
    for r in st:
        t=L.f(r['t'])
        while i<len(fl) and fl[i][0]<=t:
            _,s,q,p,o=fl[i];inv2[s][0]+=q;inv2[s][1]+=q*p;i+=1
        res=inv2['UP'][0]-inv2['DOWN'][0]
        if abs(res)<0.01 or t>285: continue
        hs='UP' if res>0 else 'DOWN';os_='DOWN' if hs=='UP' else 'UP'
        bid,ask=L.f(r['bid']),L.f(r['ask'])
        if bid is None or ask is None: continue
        a=(1-bid if os_=='DOWN' else ask)+0.01
        c=inv2[hs][1]/inv2[hs][0]+a+FEE*a*(1-a)
        mid=L.f(r['up_mid']);mo=(1-mid if os_=='DOWN' else mid)
        if c<best: best=c;bt=t
        best_mid=min(best_mid,inv2[hs][1]/inv2[hs][0]+mo)
    opp_filled=any(s==opp for _,s,_,_,_ in fl)
    out.append(dict(slug=slug,split=split(slug),locked=first is not None,pnl=L.f(w['out_settled_pnl']),t0=t0,p0=p0,s0=s0,
                    opp_filled=opp_filled,best_exec_pair=best,best_t=bt,best_mid_pair=best_mid,nfills=len(fl),
                    open_both=w.get('pre_open_both_sides'),open_sum=w.get('pre_open_price_sum')))
nl=[x for x in out if not x['locked']]
print('never-locked',len(nl),'pnl %+.4f'%sum(x['pnl'] for x in nl))
for x in sorted(nl,key=lambda x:x['pnl']):
    print(' %-36s %-5s pnl %+.4f first %s@%.2f t=%5.1f oppfilled %-5s fills %2d best exec pair %.3f @t=%s  best mid pair %.3f open_both %s sum %s'%(
        x['slug'][-22:],x['split'],x['pnl'],x['s0'],x['p0'],x['t0'],x['opp_filled'],x['nfills'],x['best_exec_pair'],
        '%.0f'%x['best_t'] if x['best_t'] else '-',x['best_mid_pair'],x['open_both'],x['open_sum']))
def dist(v,th): return sum(1 for x in v if x['best_exec_pair']<=th)
for th in (0.96,0.98,1.0,1.02):
    print('exec pair <=%.2f available in never-locked: %d/%d'%(th,dist(nl,th),len(nl)))
