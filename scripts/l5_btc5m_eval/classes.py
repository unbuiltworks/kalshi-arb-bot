"""Window classes for the four objectives, on three chronological splits.
EARLY < 2026-12-04 1405z; OOS = 2026-12-04 1405z .. 2026-12-05 0315z; FRESH = R1 0320z..0425z (never used before)."""
import io,contextlib,os,sys,json,collections
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
def split(slug):
    k=slug[-16:]  # 2026-12-05-0320z
    if k<'2026-12-04-1405z': return 'EARLY'
    if k<'2026-12-05-0320z': return 'OOS'
    return 'FRESH'
def traj(slug):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};first=None;peak=None;n=0;mx=-9
    for t,s,q,p,o in L.fills_of(slug):
        inv[s][0]+=q;inv[s][1]+=q*p;n+=1;m=L.mp(inv)
        if inv['UP'][0]>0 and inv['DOWN'][0]>0 and m>=-1e-12:
            if first is None: first=(t,m)
            mx=max(mx,m)
    return inv,first,mx,n
if __name__=='__main__':
    C=collections.defaultdict(lambda:collections.defaultdict(list))
    for slug,w in L.W.items():
        up=w['out_up_won']=='True';P=L.f(w['out_settled_pnl'])
        inv,first,mx,n=traj(slug);end=L.mp(inv)
        if n==0: cls='NO_FILL'
        elif first is None: cls='NEVER_LOCKED'
        elif end>=-1e-12: cls='LOCKED_AND_KEPT'
        else: cls='LOCKED_THEN_LOST'
        C[split(slug)][cls].append((P,mx if first else None,end,first[0] if first else None))
    for sp in ('EARLY','OOS','FRESH','ALL'):
        D=C[sp] if sp!='ALL' else {k:sum((C[s][k] for s in ('EARLY','OOS','FRESH')),[]) for k in ('NO_FILL','NEVER_LOCKED','LOCKED_AND_KEPT','LOCKED_THEN_LOST')}
        tot=sum(len(v) for v in D.values())
        print('== %s (%d windows, pnl %+.4f)'%(sp,tot,sum(x[0] for v in D.values() for x in v)))
        for k in ('NO_FILL','NEVER_LOCKED','LOCKED_AND_KEPT','LOCKED_THEN_LOST'):
            v=D.get(k,[])
            if not v: continue
            pk=[x[1] for x in v if x[1] is not None];ft=[x[3] for x in v if x[3] is not None]
            print('  %-17s %3d  pnl %+.4f  mean %+.4f  peak floor sum %s  first-lock t median %s'%(k,len(v),sum(x[0] for x in v),sum(x[0] for x in v)/len(v),
                  '%+.4f'%sum(pk) if pk else '-', '%.0f'%sorted(ft)[len(ft)//2] if ft else '-'))
