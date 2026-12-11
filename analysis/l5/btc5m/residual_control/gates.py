from val import *
import random, statistics as st
from decimal import Decimal as Dd
random.seed(7)
N=len(W2)
G=[]
for w in W2:
    run=0;last=None
    for f in w['fills']:
        if f['strat']=='A' and f['guarded']:
            run = run+1 if last==f['side'] else 1
            f['run']=run; G.append((w,f))
        if f['side']!=last and not (f['strat']=='A' and f['guarded']): pass
        last=f['side'] if (f['strat']=='A' and f['guarded']) or True else last
def per_window(block):
    d={w['m']:0.0 for w in W2}
    for w,f in G:
        if block(w,f): d[w['m']]-=float(f['val'])
    return list(d.values())
def boot(v,B=4000):
    m=[st.mean(random.choices(v,k=len(v))) for _ in range(B)]; m.sort()
    return st.mean(v),m[int(.025*B)],m[int(.975*B)]
rules={
 'G1 unm>=0.03':lambda w,f:f['unm_before']>=Dd('0.03'),
 'G1 unm>=0.10':lambda w,f:f['unm_before']>=Dd('0.10'),
 'G1 unm>=0.12':lambda w,f:f['unm_before']>=Dd('0.12'),
 'G2 tl<120&px<.20 bal':lambda w,f:f['tl']<120 and f['px']<Dd('.20') and f['unm_before']==0,
 'G2b tl<100 bal':lambda w,f:f['tl']<100 and f['unm_before']==0,
 'G3 run>=3 same side':lambda w,f:f['run']>=3,
 'G4 unm>0 & unmatched-lot-on-side resid aged? (unm>0 & tl<240)':lambda w,f:f['unm_before']>0 and f['tl']<240,
}
print('guarded ACC adds',len(G),'windows',N,'base net/window',sum(float(w['net']) for w in W2)/N)
for name,r in rules.items():
    pw=per_window(r); nb=sum(1 for w,f in G if r(w,f))
    m,lo,hi=boot(pw)
    # random thinning, same count, also qty-matched approx
    qb=sum(float(f['q']) for w,f in G if r(w,f))
    sims=[]
    for _ in range(3000):
        S=random.sample(G,nb); sims.append(-sum(float(f['val']) for w,f in S)/N)
    sims.sort(); pr=sum(1 for s in sims if s>=m)/len(sims)
    print('%-58s blocked=%2d qty=%.2f  d/window=%+.5f CI[%+.5f,%+.5f]  random-thin mean %+.5f [%+.5f,%+.5f] P(rand>=rule)=%.3f'%(name,nb,qb,m,lo,hi,st.mean(sims),sims[75],sims[-75],pr))
