import json,sys,os
from orders import ORD,SP
sys.path.insert(0,SP+'opening2/tools'); import sim
T={**json.load(open(SP+'opening2/tape_train.json')),**json.load(open(SP+'opening2/tape_hold.json'))}
def tape_stats(o,lag):
    Tw=T[o['w']]; through=False; atvol=0.0; up=o['side']=='UP'; p=o['px']
    for r in Tw:
        if r[0]<=o['t0']+lag: continue
        if r[0]>o['t1']+0.5: break
        px=r[1]
        if up: th=px<p-1e-9; at=abs(px-p)<1e-9
        else: th=px>1-p+1e-9; at=abs(px-(1-p))<1e-9
        if th: through=True; break
        if at: atvol+=r[2]
    return through,atvol
def predict(o,alpha,lag=0.0,model='queue'):
    th,av=tape_stats(o,lag)
    if model=='strict': return th
    if model=='optim': return th or av>0
    q=o.get('qd') or 0; rel=round(o['px']-o.get('best',o['px']),2)
    ahead=0 if rel>0 else (alpha*q if rel==0 else float('inf'))
    return th or av>=ahead and av>0
def evalset(S,**kw):
    M=[0,0,0,0]
    for o in S: M[2*(o['state']=='FILLED')+predict(o,**kw)]+=1
    return M  # live0rep0, live0rep1, live1rep0, live1rep1
S=[o for o in ORD if o['w'] in T and o['state']!='REJECTED']
R=[o for o in ORD if o['w'] in T and o['state']=='REJECTED']
if __name__=='__main__':
  print('orders on tape (non-reject)',len(S),'rejects',len(R),'(windows',sorted({o['w'] for o in S})[0],'..',sorted({o['w'] for o in S})[-1],')')
  for kw in (dict(model='strict',alpha=0),dict(model='optim',alpha=0),dict(model='queue',alpha=1.0)):
    print(kw,evalset(S,**kw))
  print('rejects px-best ticks',[round((o['px']-o.get('best',0))*100) for o in R if 'best' in o])
  print('nonfills px-best',[ (round((o['px']-o['best'])*100),round(o['t1']-o['t0'],1)) for o in S if o['state']!='FILLED' and 'best' in o])
