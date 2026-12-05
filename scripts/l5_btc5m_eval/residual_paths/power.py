"""Power of a live alternating A/B (guard ON vs OFF, lock-and-grow on in both) for the
pre-registration: per-window settled P&L spread of each arm from the replay, the expected
per-window effect, and the windows needed. Also the per-window paired replay delta, which is
what a counterfactual replay of OFF-arm fills measures."""
import sys,statistics as st,math
sys.argv=[sys.argv[0],sys.argv[1]]
import evaluate as E, replay as R
CUR=('OOS','FRESH','AB')
lock=[];navd=[];d=[]
for slug,fl in sorted(E.W.items()):
    if E.split(slug) not in CUR: continue
    up=E.UPW[slug]
    a,_,_,_=R.run(fl,lock_m=0.01); b,_,_,_=R.run(fl,rule=E.RULES['no_avg_down_rx'],lock_m=0.01)
    lock.append(R.settle(a,up)); navd.append(R.settle(b,up)); d.append(navd[-1]-lock[-1])
n=len(d); eff=st.mean(d)
print('windows %d  lock-only mean %+.5f sd %.5f | guard+lock mean %+.5f sd %.5f'%(n,st.mean(lock),st.stdev(lock),st.mean(navd),st.stdev(navd)))
print('paired per-window delta mean %+.5f sd %.5f  (nonzero in %d windows)'%(eff,st.stdev(d),sum(abs(x)>1e-9 for x in d)))
sdu=(st.stdev(lock)**2/2+st.stdev(navd)**2/2)**.5
for z_a,z_b,lab in ((1.645,0.84,'one-sided 5%, 80% power'),(1.282,0.84,'one-sided 10%, 80% power')):
    k=(z_a+z_b)**2
    unpaired=math.ceil(2*k*sdu**2/eff**2); paired=math.ceil(k*st.stdev(d)**2/eff**2)
    print('%s: live arms (unpaired) need %d windows PER ARM; a paired replay needs %d windows'%(lab,unpaired,paired))
