import pickle,math,numpy as np,collections,statistics as st
BO,POP=pickle.load(open('t1rows.pkl','rb'))
def ok(r,ks): return all(r.get(k) is not None for k in ks)
def mse(v,cl):
    v=np.array(v,float); cl=np.array(cl)
    if len(v)<3: return float('nan'),float('nan'),len(v)
    m=v.mean(); g=collections.defaultdict(float)
    for x,c in zip(v-m,cl): g[c]+=x
    se=math.sqrt(sum(x*x for x in g.values()))/len(v)
    return m,se,len(v)
def f(t): return '%+.4f ± %.4f (n %d)'%t
BM=[r for r in BO if not r['taker']]; BK=[r for r in BO if r['taker']]
PM=[r for r in POP if r['who']=='M']; PK=[r for r in POP if r['who']=='K']
print('## (d) execution type'); print('Bosona fills',len(BO),'taker (own wallet on taker tape)',len(BK),'= %.1f%% of fills, %.1f%% of $'%(100*len(BK)/len(BO),100*sum(r['usd'] for r in BK)/sum(r['usd'] for r in BO)))
for lab,S in (('B maker',BM),('B taker',BK),('pop maker',PM),('pop taker',PK)):
    at_bid=np.mean([abs(r['p']-r['bid'])<0.005 for r in S]); at_ask=np.mean([abs(r['p']-r['ask'])<0.005 for r in S])
    inside=np.mean([r['bid']+0.005<r['p']<r['ask']-0.005 for r in S]); below=np.mean([r['p']<r['bid']-0.005 for r in S]); above=np.mean([r['p']>r['ask']+0.005 for r in S])
    print(f'| {lab} | {len(S)} | at prior bid {at_bid:.2f} | at prior ask {at_ask:.2f} | inside {inside:.2f} | below bid {below:.2f} | above ask {above:.2f} | spread {np.mean([r["spr"] for r in S]):.4f} |')
print('\n## Markout definitions: trade-median (aq README) vs reconstructed mid')
print('| set | half | tm5 (median trade 1-5 s) | mm5 (mid at +5 s) | mm30 | mm60 | settle |\n|---|---|---|---|---|---|---|')
for lab,S in (('B maker',BM),('B taker',BK),('pop maker',PM),('pop taker',PK)):
    for h in (False,True):
        X=[r for r in S if r['hold']==h]
        cells=[f(mse([r[k] for r in X if r[k] is not None],[r['T'] for r in X if r[k] is not None])) for k in ('tm5','mm5','mm30','mm60','set')]
        print(f'| {lab} | {"hold" if h else "train"} | '+' | '.join(cells)+' |')
# --- regression with window-clustered SE
def design(R,spec):
    X=[];names=None
    for r in R:
        row=[1.0]; nm=['const']
        if 'B' in spec: row.append(1.0 if r['who']=='B' else 0.0); nm.append('Bosona')
        if 'e' in spec:
            for a,b in ((0,30),(30,60),(60,150),(150,240)):
                row.append(1.0 if a<=r['t']<b else 0.0); nm.append(f't{a}-{b}')
            pp=r['p']; row+= [pp,pp*pp,min(r['spr'],0.2),r['sig60'] or 0.0,1.0 if r['sig60'] is None else 0.0]; nm+=['p','p2','spread','sig60','sig_na']
        if 'b' in spec:
            row+=[max(-0.2,min(0.2,r['pos']))]; nm+=['pos_vs_bid']
        if 'a' in spec:
            row+=[r['mv10'],r['mv30'],r['flow10'],math.log1p(r['vol10'])]; nm+=['mv10','mv30','flow10','logvol10']
        if 's' in spec:
            row+=[math.log(max(r['usd'],0.01))]; nm+=['log_usd']
        X.append(row); names=nm
    return np.array(X),names
def ols(R,y,spec):
    R=[r for r in R if r.get(y) is not None and ok(r,('mv10','mv30'))]
    X,nm=design(R,spec); Y=np.array([r[y] for r in R]); cl=np.array([r['T'] for r in R])
    XtX=np.linalg.pinv(X.T@X); b=XtX@X.T@Y; e=Y-X@b
    meat=np.zeros((X.shape[1],)*2)
    order=np.argsort(cl); cs=cl[order]; Xo=X[order]; eo=e[order]
    idx=np.flatnonzero(np.r_[True,cs[1:]!=cs[:-1],True])
    for i in range(len(idx)-1):
        s=Xo[idx[i]:idx[i+1]].T@eo[idx[i]:idx[i+1]]; meat+=np.outer(s,s)
    V=XtX@meat@XtX; return dict(zip(nm,zip(b,np.sqrt(np.diag(V))))),len(R),b,nm
random_sub=lambda S,k: S[::max(1,len(S)//k)]
for y in ('mm5','mm30','set'):
  print(f'\n## Attribution, maker fills: Bosona coefficient on {y} vs population makers (window-clustered SE)')
  print('| conditioning | train coef | holdout coef |\n|---|---|---|')
  for lab,spec in (('raw','B'),('+(e) conditions','Be'),('+(b) quote position','Beb'),('+(a) prior tape','Beba'),('+size','Bebas')):
    c=[]
    for h in (False,True):
        R=[r for r in BM if r['hold']==h]+random_sub([r for r in PM if r['hold']==h],150000)
        co,n,_,_=ols(R,y,spec); c.append('%+.4f ± %.4f'%co['Bosona'])
    print(f'| {lab} | {c[0]} | {c[1]} |')
print('\n## Full model coefficients (maker fills, mm5, train / holdout)')
for h in (False,True):
    R=[r for r in BM if r['hold']==h]+random_sub([r for r in PM if r['hold']==h],150000)
    co,n,_,_=ols(R,'mm5','Bebas'); print('holdout' if h else 'train',n,' '.join(f'{k}={v[0]:+.4f}±{v[1]:.4f}' for k,v in co.items()))
# out-of-sample: fit population model on train, predict Bosona holdout
Rtr=random_sub([r for r in PM if not r['hold']],150000)
_,_,b,nm=ols(Rtr,'mm5','eba')
for lab,S in (('B maker hold',[r for r in BM if r['hold']]),('B taker hold',[r for r in BK if r['hold']]),('pop maker hold',random_sub([r for r in PM if r['hold']],50000))):
    S=[r for r in S if r['mm5'] is not None and ok(r,('mv10','mv30'))]; X,_=design(S,'eba')
    res=[r['mm5']-x for r,x in zip(S,X@b)]; pr=X@b
    print(f'OOS {lab}: actual {np.mean([r["mm5"] for r in S]):+.4f} predicted-from-population {pr.mean():+.4f} residual',f(mse(res,[r['T'] for r in S])))
print('\n## Size: Bosona maker mm5 / settle by fill $ bucket, raw and residual vs population model')
_,_,b5,_=ols(Rtr,'mm5','eba'); _,_,bs,_=ols(Rtr,'set','eba')
for h in (False,True):
  for lo,hi in ((0,5),(5,25),(25,100),(100,1e9)):
    S=[r for r in BM if r['hold']==h and lo<=r['usd']<hi and r['mm5'] is not None and ok(r,('mv10','mv30'))]
    if not S: continue
    X,_=design(S,'eba')
    print(f'| {"hold" if h else "train"} | ${lo}-{hi} | {len(S)} | mm5 {f(mse([r["mm5"] for r in S],[r["T"] for r in S]))} | resid {f(mse([r["mm5"]-x for r,x in zip(S,X@b5)],[r["T"] for r in S]))} | settle {f(mse([r["set"] for r in S],[r["T"] for r in S]))} | settle resid {f(mse([r["set"]-x for r,x in zip(S,X@bs)],[r["T"] for r in S]))} | spread {np.mean([r["spr"] for r in S]):.3f} | pos {np.mean([r["pos"] for r in S]):+.4f} |')
print('\n## (c) cancellation proxy: Bosona share of maker $ by the move over the next 5 s (bought-token mid)')
def fut(r): return None if r['mm5'] is None else r['mm5']+r['p']-r['mid0']
for h in (False,True):
    bb=collections.Counter(); pp=collections.Counter()
    B_=lambda x:'<-3c' if x<-0.03 else '-3..-1c' if x<-0.01 else 'flat' if x<=0.01 else '+1..+3c' if x<=0.03 else '>+3c'
    for r in BM:
        if r['hold']==h and fut(r) is not None: bb[B_(fut(r))]+=r['usd']
    for r in PM:
        if r['hold']==h and fut(r) is not None: pp[B_(fut(r))]+=r['usd']/0.15
    print('holdout' if h else 'train',' | '.join(f'{k}: share {bb[k]/pp[k]*100:.2f}%' for k in ('<-3c','-3..-1c','flat','+1..+3c','>+3c')))
print('prior 10 s move of the bought token before maker fills (fills after favourable = rising)')
for lab,S in (('B maker',BM),('pop maker',PM),('B taker',BK),('pop taker',PK)):
    v=[r['mv10'] for r in S if r['mv10'] is not None]
    print(f'| {lab} | mean {np.mean(v):+.4f} | share rose>1c {np.mean([x>0.01 for x in v]):.3f} | share fell>1c {np.mean([x<-0.01 for x in v]):.3f} |')
print('\n## (b) maker position vs prior touch and spread at fill: Bosona vs population, mm5 by position')
for lab,S in (('B maker',BM),('pop maker',PM)):
    for pl,cond in (('improved inside spread',lambda r:r['pos']>0.005),('at prior bid',lambda r:abs(r['pos'])<=0.005),('swept below prior bid',lambda r:r['pos']<-0.005)):
        X=[r for r in S if cond(r) and r['mm5'] is not None]
        print(f'| {lab} | {pl} | share {len(X)/len(S):.3f} | mm5 {f(mse([r["mm5"] for r in X],[r["T"] for r in X]))} |')
for lab,S in (('B maker',BM),('pop maker',PM)):
    for lo,hi in ((0,0.0101),(0.0101,0.0201),(0.0201,0.05),(0.05,1)):
        X=[r for r in S if lo<=r['spr']<hi and r['mm5'] is not None]
        print(f'| {lab} | spread [{lo},{hi}) | share {len(X)/len(S):.3f} | mm5 {f(mse([r["mm5"] for r in X],[r["T"] for r in X]))} |')
