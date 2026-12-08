import json,sys,math,bisect,collections,numpy as np
sys.path.insert(0,'/tmp/claude-0/s/528723647497/scratchpad/opening2/tools'); import sim
sys.path.insert(0,'/tmp/claude-0/s/528723647497/scratchpad/accum'); from orders import ORD
D='/tmp/claude-0/s/528723647497/scratchpad/opening2/'
T={**json.load(open(D+'tape_train.json')),**json.load(open(D+'tape_hold.json'))}
SPLIT=sim.t0('1700z')
class Tp:
    def __init__(s,R):
        s.R=[r for r in R if not(math.isnan(r[4]) or math.isnan(r[5]))]; s.ts=[r[0] for r in s.R]
    def mid(s,t):
        i=bisect.bisect_right(s.ts,t)-1
        return None if i<0 else (s.R[i][4]+s.R[i][5])/2
    def touch(s,t):
        i=bisect.bisect_left(s.ts,t)-1
        return None if i<0 else (s.R[i][4],s.R[i][5])
    def flow(s,a,b):
        i=bisect.bisect_left(s.ts,a); j=bisect.bisect_right(s.ts,b)
        u=sum(r[1]*r[2] for r in s.R[i:j] if r[3]=='buy'); d=sum(r[1]*r[2] for r in s.R[i:j] if r[3]!='buy')
        return ((u-d)/(u+d) if u+d else 0.0),u+d
def feat(tp,T0,y,ts,side,p):
    sg=1 if side=='UP' else -1; X=lambda v:None if v is None else (v if sg>0 else 1-v)
    tb=tp.touch(ts)
    if not tb: return None
    bid,ask=(tb[0],tb[1]) if sg>0 else (1-tb[1],1-tb[0])
    r=dict(T=T0,hold=T0>=SPLIT,t=ts-T0,p=p,spr=ask-bid,pos=p-bid,mid0=(bid+ask)/2,set=(1 if (y==1)==(side=='UP') else 0)-p)
    m1,m11,m31=X(tp.mid(ts-1)),X(tp.mid(ts-11)),X(tp.mid(ts-31))
    r['mv10']=None if None in (m1,m11) else m1-m11; r['mv30']=None if None in (m1,m31) else m1-m31
    f,v=tp.flow(ts-10,ts-1); r['flow10']=f*sg; r['vol10']=v; r['sig60']=None; r['usd']=0.08*p
    for h in (5,30,60):
        m=X(tp.mid(ts+h)); r[f'mm{h}']=None if m is None else m-p
    return r
MOD=[];POP=[];LIVE=[]
for w,R in T.items():
    T0=sim.t0(w); y=sim.settle(R,T0)
    if y is None: continue
    tp=Tp(R); t=T0+5
    while t<T0+285:
        b=sim.book(R,t)
        if b:
            for side,p in (('UP',round(b[0],2)),('DOWN',round(1-b[1],2))):
                if p<=0.01: continue
                tf=sim.fills(R,side,p,t,t+5,False)
                if tf and (x:=feat(tp,T0,y,tf,side,p)): x['who']='OURS_MODEL'; MOD.append(x)
        t+=5
    for r in R:
        if not(0<=r[0]-T0<300): continue
        side,p=('UP',r[1]) if r[3]!='buy' else ('DOWN',round(1-r[1],4))
        x=feat(tp,T0,y,r[0],side,p)
        if x: x['who']='M'; x['usd']=r[1]*r[2]; POP.append(x)
    for o in ORD:
        if o['state']=='FILLED' and o['w']==w:
            x=feat(tp,T0,y,o['t1'],o['side'],o['px'])
            if x: x['who']='OURS_LIVE'; LIVE.append(x)
import pickle; pickle.dump((MOD,POP,LIVE),open('t1ours.pkl','wb'))
def mse(v,cl):
    v=np.array(v,float); m=v.mean(); g=collections.defaultdict(float)
    for x,c in zip(v-m,cl): g[c]+=x
    return m,math.sqrt(sum(x*x for x in g.values()))/len(v),len(v)
f=lambda t:'%+.4f ± %.4f (n %d)'%t
print('| set | half | mm5 | mm30 | mm60 | settle | spread | pos vs prior bid | prior mv10 |\n|---|---|---|---|---|---|---|---|---|')
for lab,S in (('ours: calibrated at-bid model',MOD),('ours: live fills',LIVE),('our venue: all makers',POP)):
    for h in (False,True):
        X=[r for r in S if r['hold']==h]
        if len(X)<3: continue
        c=[f(mse([r[k] for r in X if r[k] is not None],[r['T'] for r in X if r[k] is not None])) for k in ('mm5','mm30','mm60','set')]
        print(f'| {lab} | {"hold" if h else "train"} | '+' | '.join(c)+f' | {np.mean([r["spr"] for r in X]):.4f} | {np.mean([r["pos"] for r in X]):+.4f} | {np.nanmean([r["mv10"] if r["mv10"] is not None else np.nan for r in X]):+.4f} |')
fut=lambda r:None if r['mm5'] is None else r['mm5']+r['p']-r['mid0']
B_=lambda x:'<-1c' if x<-0.01 else 'flat' if x<=0.01 else '>+1c'
print('\n(c) share of our-venue maker fills by next-5s move: ours(model) vs all makers')
for lab,S in (('ours model',MOD),('ours live',LIVE),('all makers',POP)):
    c=collections.Counter(B_(fut(r)) for r in S if fut(r) is not None); n=sum(c.values())
    print(lab,{k:round(c[k]/n,3) for k in ('<-1c','flat','>+1c')})
print('\nposition buckets (ours model vs all makers), mm5')
for lab,S in (('ours model',MOD),('all makers',POP)):
    for pl,cond in (('improved',lambda r:r['pos']>0.005),('at bid',lambda r:abs(r['pos'])<=0.005),('below bid',lambda r:r['pos']<-0.005)):
        X=[r for r in S if cond(r) and r['mm5'] is not None]
        if X: print(lab,pl,'share %.3f'%(len(X)/len(S)),f(mse([r['mm5'] for r in X],[r['T'] for r in X])))
