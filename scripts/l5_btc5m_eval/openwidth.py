"""Objective 1: opening placement width. Static straddle model with CONSERVATIVE trade-through fills only:
UP bid at u is filled at the first later STEP whose displayed YES ask <= u (the whole bid queue at u must have been
consumed); DOWN bid at d (= YES offer at 1-d) when the displayed YES bid >= 1-d. Placed at the live opening step at the
live opening prices widened by k ticks per side, held to the window end, 1 contract per side. No queue-position fills,
so k=0 understates fills; the comparison across k uses the same rule. Reports win-win frequency, one-leg frequency and P&L."""
import io,contextlib,os,sys,collections,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
from classes import split
def sim(slug,k,tmax=300):
    w=L.W[slug];u0=L.f(w['pre_open_up_price']);d0=L.f(w['pre_open_down_price']);t0=L.f(w['pre_open_t_in_window_s'])
    if u0 is None or d0 is None or t0 is None: return None
    u=round(u0-0.01*k,2);d=round(d0-0.01*k,2)
    if u<0.01 or d<0.01: return None
    fu=fd=None
    for r in sorted([r for r in L.S[slug] if r['why']!='SYNTHETIC_VENUE_FINAL'],key=lambda r:L.f(r['t'])):
        t=L.f(r['t']);bid,ask=L.f(r['bid']),L.f(r['ask'])
        if t is None or t<=t0 or t>tmax or bid is None or ask is None: continue
        if fu is None and ask<=u+1e-9: fu=t
        if fd is None and bid>=1-d-1e-9: fd=t
    up=w['out_up_won']=='True'
    p=(( (1 if up else 0)-u) if fu is not None else 0)+(((0 if up else 1)-d) if fd is not None else 0)
    return dict(both=fu is not None and fd is not None,one=(fu is None)!=(fd is None),none=fu is None and fd is None,pnl=p,sum=u+d)
if __name__=='__main__':
    for k in (0,1,2,3,5):
        for sp in ('EARLY','OOS','FRESH','ALL'):
            R=[sim(s,k) for s in L.W if sp=='ALL' or split(s)==sp];R=[r for r in R if r]
            n=len(R);p=[r['pnl'] for r in R]
            print('k=%d %-5s n%3d sum~%.2f  both %.2f one-leg %.2f none %.2f  pnl/ct total %+.3f mean %+.4f t %+.2f  one-leg pnl %+.3f both pnl %+.3f'%(k,sp,n,st.mean(r['sum'] for r in R),
                sum(r['both'] for r in R)/n,sum(r['one'] for r in R)/n,sum(r['none'] for r in R)/n,sum(p),st.mean(p),st.mean(p)/(st.stdev(p)/n**.5),
                sum(r['pnl'] for r in R if r['one']),sum(r['pnl'] for r in R if r['both'])))
