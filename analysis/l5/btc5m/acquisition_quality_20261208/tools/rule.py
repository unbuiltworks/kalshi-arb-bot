"""Market-wide acquisition-rule scan on public trade tapes (no wallet data).
At decision time tau: Up-equivalent price now = median trade price in [tau-5,tau-1]; earlier = median in [tau-L-5,tau-L].
REV buys the side that fell by >= X; MOM buys the side that rose. Entry price = side's 'now' price + c (c=0: at consensus,
c=0.005+fee: taker proxy). Edge per window = won - price - fee. Reported PER AVAILABLE WINDOW (all windows with a tape)."""
import json,os,bisect,statistics as st,math,itertools,sys
A='/tmp/claude-0/s/528723647497/scratchpad/aq'
S=json.load(open(f'{A}/strikes.json')); SPLIT=1793923200
W=[]
for s in sorted(S,key=lambda k:int(k.rsplit('-',1)[1])):
    fn=f'{A}/tapes/{s}.json'
    if not os.path.exists(fn): continue
    r=sorted(json.load(open(fn)),key=lambda x:x[0]); T=int(s.rsplit('-',1)[1])
    W.append((T,[x[0]-T for x in r],[x[3] if x[1]==0 else 1-x[3] for x in r],S[s]['op'][0]=='1'))
def med(ts,pu,a,b):
    i=bisect.bisect_left(ts,a); j=bisect.bisect_right(ts,b); return st.median(pu[i:j]) if j>i else None
def run(tau,L,X,mode,band=(0.15,0.85),taker=False,ws=None):
    out=[]
    for T,ts,pu,upwon in ws:
        n=med(ts,pu,tau-5,tau-1); e=med(ts,pu,tau-L-5,tau-L)
        if n is None or e is None or abs(n-e)<X: out.append(0.0); continue
        buy_up=(n<e) if mode=='REV' else (n>e)
        p=n if buy_up else 1-n
        if not(band[0]<=p<=band[1]): out.append(0.0); continue
        fee=0.01*p*(1-p) if taker else 0.0
        p=p+(0.005 if taker else 0.0)
        out.append((1 if buy_up==upwon else 0)-p-fee)
    return out
def stat(o):
    tr=[x for x in o if x!=0.0]; n=len(o)
    m=sum(o)/n; se=st.pstdev(o)/math.sqrt(n)
    return dict(per_window=m,se=se,t=m/se if se else 0,trades=len(tr),take=len(tr)/n,per_trade=(sum(tr)/len(tr) if tr else 0))
if __name__=='__main__':
    tr=[w for w in W if w[0]<SPLIT]; ho=[w for w in W if w[0]>=SPLIT]
    print('windows train',len(tr),'holdout',len(ho))
    res=[]
    for tau,L,X,mode in itertools.product((10,20,30,45,60,90,120,180),(10,30,60),(0.02,0.04,0.06,0.10),('REV','MOM')):
        if tau-L-5< -60: continue
        s=stat(run(tau,L,X,mode,ws=tr)); res.append(((tau,L,X,mode),s))
    res.sort(key=lambda z:-z[1]['t'])
    print('top 10 on TRAIN (consensus price, no fee), per available window:')
    for k,s in res[:10]: print(k,{a:round(b,4) for a,b in s.items()})
    print('bottom 3:'); [print(k,{a:round(b,4) for a,b in s.items()}) for k,s in res[-3:]]
    print('arms',len(res),'share t>2: %.3f  share t<-2: %.3f'%(sum(s['t']>2 for _,s in res)/len(res),sum(s['t']<-2 for _,s in res)/len(res)))
    best=res[0][0]; json.dump({'frozen':best},open(f'{A}/out/frozen.json','w'))
    for taker in (False,True):
        print('FROZEN',best,'taker' if taker else 'consensus','train',{a:round(b,4) for a,b in stat(run(*best,taker=taker,ws=tr)).items()},'HOLDOUT',{a:round(b,4) for a,b in stat(run(*best,taker=taker,ws=ho)).items()})
