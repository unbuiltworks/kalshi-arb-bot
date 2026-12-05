"""Exact additive attribution of settled P&L to every venue fill: leg pnl = q*(1[side won]-p) (fees 0 on these maker fills;
venue fees subtracted at window level). Grouped by the controller path that placed the order (per-order sizing why from
the lane STEP logs), by whether the fill EXTENDED or COMPLETED imbalance, by lock state, time and price.
Also a 30s mid mark-out (side-adjusted) to separate adverse selection from settlement luck."""
import io,contextlib,os,sys,json,collections,bisect,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
    import mech as M
from classes import split
def mids(slug):
    a=sorted((L.f(r['t']),L.f(r['up_mid'])) for r in L.S[slug] if r['why']!='SYNTHETIC_VENUE_FINAL' and L.f(r['up_mid']) is not None and L.f(r['t']) is not None)
    return [x[0] for x in a],[x[1] for x in a]
def mid_at(ts,ms,t):
    i=bisect.bisect_right(ts,t)-1
    return ms[i] if i>=0 else None
LEGS=[]
for slug,w in L.W.items():
    up=w['out_up_won']=='True';ts,ms=mids(slug);inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
    for t,s,q,p,oid in L.fills_of(slug):
        imb_b=inv['UP'][0]-inv['DOWN'][0];lockb=inv['UP'][0]>0 and inv['DOWN'][0]>0 and L.mp(inv)>=-1e-12;mpb=L.mp(inv)
        inv[s][0]+=q;inv[s][1]+=q*p;imb_a=inv['UP'][0]-inv['DOWN'][0]
        why='LATE' if oid=='LATE' else M.SZ.get(oid,('NOLOG',None))[0]
        won=(s=='UP')==up;m0=mid_at(ts,ms,t);m30=mid_at(ts,ms,t+30)
        mo=None
        if m30 is not None: mo=q*((m30 if s=='UP' else 1-m30)-p)
        LEGS.append(dict(slug=slug,split=split(slug),t=t,side=s,q=q,p=p,why=why,pnl=q*((1 if won else 0)-p),
            ext=abs(imb_a)>abs(imb_b)+1e-9,locked=lockb,mp_before=mpb,fav=(p>=0.5),mo30=mo))
json.dump(LEGS,open(os.environ.get('L5_EVAL_OUT','/dev/null'),'w'))
def g(name,key):
    D=collections.defaultdict(list)
    for x in LEGS: D[key(x)].append(x)
    print('== by',name)
    for k in sorted(D,key=lambda k:str(k)):
        v=D[k];sp={s:sum(x['pnl'] for x in v if x['split']==s) for s in ('EARLY','OOS','FRESH')}
        mo=[x['mo30'] for x in v if x['mo30'] is not None]
        print('  %-44s n%4d q%6.2f pnl %+.4f  [E %+.4f O %+.4f F %+.4f]  mark30 %+.4f'%(str(k)[:44],len(v),sum(x['q'] for x in v),sum(x['pnl'] for x in v),sp['EARLY'],sp['OOS'],sp['FRESH'],sum(mo)))
if __name__=='__main__':
    g('path',lambda x:x['why'])
    g('path x extend/complete',lambda x:(x['why'],'EXT' if x['ext'] else 'CMP'))
    g('TRAJ_ADD lock x ext x fav',lambda x:('L' if x['locked'] else 'U','EXT' if x['ext'] else 'CMP','FAV' if x['fav'] else 'DOG') if x['why']=='TRAJECTORY_ADD' else 'other')
    g('EXT legs by time',lambda x:('EXT',min(int(x['t']//60),4)) if x['ext'] else 'CMP')
    g('EXT legs by price',lambda x:('EXT',round(min(int(x['p']*5),4)/5,1)) if x['ext'] else 'CMP')
