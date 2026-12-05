"""Items 1-3 of the lock-and-grow preparation.
(1) Guaranteed profit given back: per window, peak locked floor G_peak (min settlement payoff while >= 0 with inventory)
    vs final floor; give-back = G_peak - max(G_end, 0); further exposure created below zero = max(0, -G_end).
    Gross floor decreases while locked are attributed to the mechanism that let the order exist:
      DIP      = TRAJECTORY_ADD placed while locked (trajectory_floor dip allowance)
      SUBSEQ   = any other sizing path placed while locked (WIN_WIN, STRADDLE_RESTING, SIDE_CAP_REACHED, ...)
      OUTSTAND = orders not placed while locked: resting from before the lock, fills after a cancel was sent, late venue fills
(2) What lock-preserve (keep: no fill may lower the current floor) would have prevented.
(3) What profitable subsequent accumulation it would also have prevented: guaranteed (floor growth) and settled.
Subset replay of venue fills only."""
import io,contextlib,os,sys,collections,json
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
    import mech as M
    import floorpolicy as F
from classes import split
def mclass(slug,P,C,t,oid):
    if oid=='LATE': return 'OUTSTAND'
    pl=P.get(oid)
    if pl is None: return 'OUTSTAND'
    if oid in C and C[oid]<=t: return 'OUTSTAND'
    if not(pl[5] is not None and pl[5]>=-1e-12): return 'OUTSTAND'
    return 'DIP' if M.SZ.get(oid,('?',None))[0]=='TRAJECTORY_ADD' else 'SUBSEQ'
def locked(inv): return (inv['UP'][0]+inv['DOWN'][0])>0 and L.mp(inv)>=-1e-12
def window(slug):
    P,C=M.placements(slug);inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};first=None;peak=None
    dec=collections.Counter();below=collections.Counter();inc=collections.Counter()
    for t,s,q,p,oid in L.fills_of(slug):
        b=L.mp(inv);lb=locked(inv);inv[s][0]+=q;inv[s][1]+=q*p;a=L.mp(inv)
        if lb and a<b-1e-12:
            m=mclass(slug,P,C,t,oid);dec[m]+=b-max(a,0.0);below[m]+=max(0.0,-a)-max(0.0,-b)
        if first is not None and a>b+1e-12: inc['repair_or_growth']+=a-b
        if locked(inv):
            if first is None: first=L.mp(inv)
            peak=max(peak if peak is not None else -9,L.mp(inv))
    return dict(first=first,peak=peak,end=L.mp(inv),dec=dec,below=below,inv=inv)
def run(slugs,label):
    T=collections.Counter();D=collections.Counter();B=collections.Counter();nl=0;nlost=0
    for s in slugs:
        w=L.W[s];up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
        r=window(s);base=L.pnl(r['inv'],up)-fee
        kinv,_,_=F.run(s,'keep',0);keep=L.pnl(kinv,up)-fee;kend=L.mp(kinv)
        if r['first'] is None:
            T['never_locked_pnl']+=base;continue
        nl+=1;nlost+=r['end']<-1e-12
        T['first']+=r['first'];T['peak']+=r['peak'];T['end_guar']+=max(r['end'],0);T['giveback']+=r['peak']-max(r['end'],0)
        T['below_zero_exposure']+=max(0,-r['end']);D.update(r['dec']);B.update(r['below'])
        T['keep_end_guar']+=kend
        T['prevented_giveback']+=max(0.0,kend-max(r['end'],0))           # guarantee keep holds that base lost
        T['forgone_guar_growth']+=max(0.0,max(r['end'],0)-kend)          # guarantee base built that keep could not
        T['base_pnl']+=base;T['keep_pnl']+=keep
        T['keep_better_pnl']+=max(0.0,keep-base);T['forgone_settled']+=max(0.0,base-keep)
        T['n_keep_better']+=keep>base+1e-9;T['n_base_better']+=base>keep+1e-9
        T['base_neg']+=base<-1e-9;T['keep_neg']+=keep<-1e-9
    print('== %s: %d windows, %d locked (%d ended below zero)'%(label,len(slugs),nl,nlost))
    print('  guaranteed: first-lock sum %.4f  peak sum %.4f  end (>=0 part) %.4f  GIVEN BACK %.4f  + exposure created below zero %.4f'%(T['first'],T['peak'],T['end_guar'],T['giveback'],T['below_zero_exposure']))
    tot=sum(D.values())
    print('  gross floor decreases while locked (to zero): '+', '.join('%s $%.4f (%.0f%%)'%(k,D[k],100*D[k]/tot) for k in ('DIP','SUBSEQ','OUTSTAND'))+'  | below-zero extension: '+', '.join('%s $%.4f'%(k,B[k]) for k in ('DIP','SUBSEQ','OUTSTAND')))
    print('  lock-preserve: end guarantee %.4f vs base %.4f | prevented give-back %.4f | forgone guaranteed growth %.4f'%(T['keep_end_guar'],T['end_guar'],T['prevented_giveback'],T['forgone_guar_growth']))
    print('  settled (locked windows): base %+.4f keep %+.4f | keep better in %d windows by %+.4f | base better (forgone accumulation) in %d windows by %+.4f | losing windows %d -> %d | never-locked pnl %+.4f'%(
        T['base_pnl'],T['keep_pnl'],T['n_keep_better'],T['keep_better_pnl'],T['n_base_better'],T['forgone_settled'],T['base_neg'],T['keep_neg'],T['never_locked_pnl']))
if __name__=='__main__':
    S=list(L.W)
    run([s for s in S if split(s)!='FRESH'],'93-window dataset (EARLY+OOS)')
    run([s for s in S if split(s)=='FRESH'],'FRESH 14 (R1 0320z-0425z)')
    run(S,'ALL 107')
