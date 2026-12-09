"""Queue-priority hold lever (offline only; NOT in the engine): H0 keeps a
resting opening bid for up to 30 s after its target vanished while it still
has the full 2c edge at its own price; H1 allows 0.5c less. THEORETICAL."""
import sys, json, math
sys.path.insert(0,'analysis/l5/sports/throughput')
import scale_common as SCM
out={}
for name in SCM.SETS:
    d=SCM.load(name)
    for fill in SCM.FILLS:
        b=SCM.run(d,SCM.LIVE_POL,SCM.UNL,fill)
        for lab,pol in (("H1 hold 30s tol 0.5c",dict(SCM.LIVE_POL,keep_tol="0.005",keep_hold_s=30.0)),("H0 hold 30s tol 0",dict(SCM.LIVE_POL,keep_tol="0",keep_hold_s=30.0))):
            r=SCM.run(d,pol,SCM.UNL,fill); x=SCM.summary(r); p=SCM.paired(r,b); xb=SCM.summary(b)
            out[(name,fill,lab)]=(x,p)
            print(name,fill,lab,'pnl',x['pnl'],'fills',x['fills'],'orders',x['orders'],'(base',xb['pnl'],xb['fills'],xb['orders'],') paired %+.2f+/-%.2f (%d)'%p,'worst',x['worst'],'unp',x['unp_peak'],flush=True)
