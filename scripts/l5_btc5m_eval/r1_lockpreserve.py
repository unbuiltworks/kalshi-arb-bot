"""R1 (24 windows, live 7468d1866 with maker recovery) replayed under the existing default-off lock-preserve switch
(keep@0: once locked, no fill may lower the floor). Plus live R1 baseline metrics the next campaign is compared with."""
import io,contextlib,os,sys
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
    import floorpolicy as F
from classes import traj
rows=[]
for s,w in sorted(L.W.items()):
    if w['id_campaign']!='2026-12-05_0230z': continue
    up=w['out_up_won']=='True';b=L.f(w['out_settled_pnl']);inv,dr,_=F.run(s,'keep',0);p=L.pnl(inv,up)
    bi,first,mx,n=traj(s);end=L.mp(bi)
    rows.append((s[-5:],b,p,dr,first is not None,end>=-1e-12,first[1] if first else None,end,bi['UP'][1]+bi['DOWN'][1],inv['UP'][1]+inv['DOWN'][1]))
    print('%s live %+.4f  lockpreserve %+.4f  dropped %.2f  locked %-5s kept %-5s first-lock floor %s final floor %+.4f cap %.3f->%.3f'%(rows[-1][0],b,p,dr,rows[-1][4],rows[-1][5],'%+.4f'%rows[-1][6] if rows[-1][6] is not None else '   -   ',end,rows[-1][8],rows[-1][9]))
B=sum(r[1] for r in rows);P=sum(r[2] for r in rows)
print('R1 24: live %+.4f  lock-preserve replay %+.4f  negative windows live %d replay %d  loss sum live %+.4f replay %+.4f  locked %d kept %d  capital %.2f -> %.2f'%(
    B,P,sum(r[1]<-1e-9 for r in rows),sum(r[2]<-1e-9 for r in rows),sum(min(r[1],0) for r in rows),sum(min(r[2],0) for r in rows),
    sum(r[4] for r in rows),sum(r[5] for r in rows),sum(r[8] for r in rows),sum(r[9] for r in rows)))
