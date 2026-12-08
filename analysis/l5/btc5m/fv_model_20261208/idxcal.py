import sys;sys.path.insert(0,'.');from base import *
import pickle
def grid(day):
    d0=int(dt.datetime.fromisoformat(day+"T00:00:00+00:00").timestamp())
    return [ws for ws in M if d0<=ws<d0+86400]
def score(wss,f):
    n=bs=ll=0
    for ws in wss:
        for t in range(5,295,10):
            p=f(ws,ws+t)
            if p is None: continue
            y=M[ws]['y']; n+=1; bs+=(p-y)**2; q=min(1-1e-6,max(1e-6,p)); ll-=math.log(q if y else 1-q)
    return n,bs/n,ll/n
tr,ho=grid('2026-12-04'),grid('2026-12-08')
print('index-only, all windows. train 12-04 n_w',len(tr),'holdout 12-08 n_w',len(ho))
print('existing  train',score(tr,existing),'hold',score(ho,existing))
for catch in (True,False):
  for k in (0.7,0.8,0.9,1.0,1.1,1.25):
    print('clean catch',catch,'k',k,'train',score(tr,lambda ws,n:clean(ws,n,k,catch)))
