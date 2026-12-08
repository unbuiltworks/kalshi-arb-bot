import sys;sys.path.insert(0,'.');from base import *
import pickle
K=0.9; SPLIT=wsof('2026-12-08','1700z')
R=pickle.load(open('rows.pkl','rb'))
for r in R: r['pc']=clean(r['ws'],r['ws']+r['t'],K)
R=[r for r in R if r['pc'] is not None and r['pe'] is not None]
tr=[r for r in R if r['ws']<SPLIT]; ho=[r for r in R if r['ws']>=SPLIT]
def ll(p,y): q=min(1-1e-4,max(1e-4,p)); return -math.log(q if y else 1-q)
def fitw(S,key):
    best=None
    for w in [i/20 for i in range(21)]:
        L=sum(ll(blend(r[key],r['mid'],w),r['y']) for r in S)/len(S)
        if best is None or L<best[0]: best=(L,w)
    return best[1]
W=fitw(tr,'pc'); WE=fitw(tr,'pe')
for r in R: r['pd']=blend(r['pc'],r['mid'],W); r['pde']=blend(r['pe'],r['mid'],WE)
EST=[('a existing','pe'),('b mid','mid'),('c clean','pc'),('d blend c+mid','pd'),('d2 blend a+mid','pde')]
if __name__=='__main__':
  print('fitted on train: blend weight on clean model w=%.2f ; on existing w=%.2f'%(W,WE))
  def tab(S,title):
    print(f'\n### {title}: n={len(S)} steps, {len({r["ws"] for r in S})} windows')
    print('| estimator | Brier | log-loss |'); print('|---|---|---|')
    for n,k in EST: print(f'| {n} | {sum((r[k]-r["y"])**2 for r in S)/len(S):.4f} | {sum(ll(r[k],r["y"]) for r in S)/len(S):.4f} |')
  def buck(S,title,f,B):
    print(f'\n#### {title} (Brier)'); print('| bucket | n | '+' | '.join(n for n,_ in EST)+' |'); print('|---'*(len(EST)+2)+'|')
    for lab,lo,hi in B:
        X=[r for r in S if lo<=f(r)<hi]
        if X: print(f'| {lab} | {len(X)} | '+' | '.join(f'{sum((r[k]-r["y"])**2 for r in X)/len(X):.4f}' for _,k in EST)+' |')
  def cal(S,k):
    out=[]
    for lo in (0,.2,.4,.6,.8):
        X=[r for r in S if lo<=r[k]<lo+.2+(1e-9 if lo==.8 else 0)]
        if X: out.append(f'{lo:.1f}-{lo+.2:.1f}: pred {sum(r[k] for r in X)/len(X):.3f} obs {sum(r["y"] for r in X)/len(X):.3f} (n {len(X)})')
    return '; '.join(out)
  tab(tr,'TRAIN (12-04 STEP + 12-08 before 17:00Z)')
  tab(ho,'HOLDOUT (12-08 from 17:00Z), all sources')
  for s in ('tape','dec_step'): tab([r for r in ho if r['src']==s],f'HOLDOUT source={s}')
  tab([r for r in R if r['src']=='dec_step'],'ALL 12-08 decision STEPs (the README set, both campaigns)')
  buck(ho,'HOLDOUT by time in window',lambda r:r['t'],[('0-60s',0,60),('60-150s',60,150),('150-240s',150,240),('240-300s',240,301)])
  buck(ho,'HOLDOUT by mid price',lambda r:r['mid'],[('mid<0.2',0,.2),('0.2-0.4',.2,.4),('0.4-0.6',.4,.6),('0.6-0.8',.6,.8),('>=0.8',.8,1.01)])
  print('\n#### HOLDOUT calibration (predicted vs observed UP rate)')
  for n,k in EST: print(f'- {n}: {cal(ho,k)}')
  # paired bootstrap over windows: Brier(x)-Brier(mid)
  import random; random.seed(1); wsl=sorted({r['ws'] for r in ho}); byw={w:[r for r in ho if r['ws']==w] for w in wsl}
  print('\n#### HOLDOUT paired window bootstrap, Brier(est) - Brier(mid), 2000 draws')
  for n,k in EST:
    if k=='mid': continue
    D=[]
    for _ in range(2000):
      X=[r for w in random.choices(wsl,k=len(wsl)) for r in byw[w]]
      D.append(sum((r[k]-r['y'])**2-(r['mid']-r['y'])**2 for r in X)/len(X))
    D.sort(); print(f'- {n}: mean {sum(D)/len(D):+.4f}, 90% CI [{D[100]:+.4f}, {D[1900]:+.4f}], P(<0) {sum(d<0 for d in D)/len(D):.2f}')
