"""Objective 4 + overall economics per split: settled P&L = matched pair profit + residual P&L (- fees).
Residual calibration: is the side we are left holding systematically the loser (adverse selection by construction of
passive bids), or is residual P&L just variance? Compares sum(q*avg_cost) with sum(q*won) on the residual side."""
import io,contextlib,os,sys,collections,math
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
from classes import split,traj
R=collections.defaultdict(lambda:collections.Counter());rows=[]
for slug,w in L.W.items():
    up=w['out_up_won']=='True';inv,first,mx,n=traj(slug)
    if n==0: continue
    qu,cu=inv['UP'];qd,cd=inv['DOWN'];m=min(qu,qd)
    au=cu/qu if qu else 0;ad=cd/qd if qd else 0
    matched=m*(1-au-ad) if m>0 else 0.0
    rs='UP' if qu>qd else 'DOWN';rq=abs(qu-qd);rc=au if rs=='UP' else ad;won=(rs=='UP')==up
    resid=rq*((1 if won else 0)-rc);fee=L.f(w['out_venue_fees_usd']) or 0
    cls='NEVER_LOCKED' if first is None else ('KEPT' if L.mp(inv)>=-1e-12 else 'LOST')
    for k in (split(slug),'ALL'):
        r=R[(k,cls)];r['n']+=1;r['matched']+=matched;r['resid']+=resid;r['rq']+=rq;r['rqc']+=rq*rc;r['rqw']+=rq*won;r['fee']+=fee;r['pnl']+=L.f(w['out_settled_pnl'])
        r=R[(k,'*')];r['n']+=1;r['matched']+=matched;r['resid']+=resid;r['rq']+=rq;r['rqc']+=rq*rc;r['rqw']+=rq*won;r['fee']+=fee;r['pnl']+=L.f(w['out_settled_pnl'])
        r['var']+=rq*rq*rc*(1-rc)
for k in ('EARLY','OOS','FRESH','ALL'):
    for cls in ('*','NEVER_LOCKED','LOST','KEPT'):
        r=R[(k,cls)]
        if not r['n']: continue
        z=(r['rqw']-r['rqc'])/math.sqrt(r['var']) if cls=='*' and r['var']>0 else float('nan')
        print('%-5s %-12s n%3d pnl %+.4f = matched %+.4f + resid %+.4f - fee %.4f | resid qty %.2f  cost-implied wins %.2f actual wins %.2f%s'%(
            k,cls,r['n'],r['pnl'],r['matched'],r['resid'],r['fee'],r['rq'],r['rqc'],r['rqw'],'  z=%+.2f'%z if cls=='*' else ''))
