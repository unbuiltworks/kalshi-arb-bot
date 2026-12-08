import json,sys,statistics as st,math,random
SP='/tmp/claude-0/s/528723647497/scratchpad/'
sys.path.insert(0,SP+'opening2/tools'); import sim
tapes={**json.load(open(SP+'opening2/tape_train.json')),**json.load(open(SP+'opening2/tape_hold.json'))}
TAU,L,X=json.load(open(SP+'aq/out/frozen.json'))['frozen'][:3]
def mid(T,T0,a,b):
    xs=[r[1] for r in T if T0+a<=r[0]<=T0+b]
    if xs: return st.median(xs)
    bk=sim.book(T,T0+b); return (bk[0]+bk[1])/2 if bk else None
res={'maker':[],'taker':[],'naive_maker':[],'naive_taker':[]};n=0;trig=0;rng=random.Random(7)
for w,T in sorted(tapes.items()):
    T0=sim.t0(w); y=sim.settle(T,T0)
    if y is None: continue
    n+=1
    a=mid(T,T0,TAU-5,TAU-1); e=mid(T,T0,TAU-L-5,TAU-L); bk=sim.book(T,T0+TAU)
    if a is None or e is None or bk is None or abs(a-e)<X:
        for k in res: res[k].append(0.0)
        continue
    trig+=1
    for nm,side in (('',('UP' if a>e else 'DOWN')),('naive_',rng.choice(['UP','DOWN']))):
        won=(y==1)==(side=='UP')
        ask=bk[1] if side=='UP' else 1-bk[0]; bid=bk[0] if side=='UP' else 1-bk[1]
        res[nm+'taker'].append(won-ask-0.01*ask*(1-ask))
        f=sim.fills(T,side,bid,T0+TAU,T0+60,False)
        res[nm+'maker'].append((won-bid) if f else 0.0)
print('PMUS windows settled',n,'triggered',trig)
for k,v in res.items():
    m=sum(v)/len(v); se=st.pstdev(v)/math.sqrt(len(v)); print(k,'per window %+.4f ± %.4f'%(m,se),'fills',sum(x!=0 for x in v))
