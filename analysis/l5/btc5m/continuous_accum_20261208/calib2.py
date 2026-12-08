from calib import *
def stats2(o,skew):
    Tw=T[o['w']]; up=o['side']=='UP'; p=o['px']; th=False; av=0
    for r in Tw:
        if r[0]<=o['t0']-skew: continue
        if r[0]>o['t1']+0.5-skew*0: break
        px=r[1]
        if (px<p-1e-9) if up else (px>1-p+1e-9): th=True
        if abs(px-(p if up else 1-p))<1e-9: av+=r[2]
    return th,av
def pred2(o,skew,mode):
    if rej_pred(o): return False
    th,av=stats2(o,skew)
    return th if mode=='strict' else (th or av>0)
def M(S,skew,mode):
    m=[0,0,0,0]
    for o in S: m[2*(o['state']=='FILLED')+pred2(o,skew,mode)]+=1
    return m
for mode in ('strict','optim'):
  for sk in (0,1,2,3,4):
    print(mode,'skew',sk,'train',M(tr,sk,mode),'holdout',M(ho,sk,mode))
