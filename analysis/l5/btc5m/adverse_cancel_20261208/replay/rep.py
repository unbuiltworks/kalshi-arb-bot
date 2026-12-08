import pickle,sys,json,bisect,random,statistics,math,datetime as dt
sys.path.insert(0,'.');from load import A,camps
SP='/tmp/claude-0/s/528723647497/scratchpad/'
D=pickle.load(open('cache.pkl','rb'))
BOOK=D['book'];TR=D['trades'];REP=D['reports'];STEPS=D['steps']
BT={s:[r[0] for r in v] for s,v in BOOK.items()};TT={s:[r[0] for r in v] for s,v in TR.items()}
I={int(k):v for k,v in json.load(open(SP+'fv/data/idx_2026-12-08.json')).items()}
META=json.load(open(SP+'fv/data/meta_2026-12-08.json'))
def outcome(slug):
    m=META.get(slug); 
    if m and m['ptb'] and m['settle']: return 1.0 if float(m['settle'])>=float(m['ptb']) else 0.0
def avg60(t):
    b=int(math.floor(t-1.7)); xs=[I[x] for x in range(b-59,b+1) if x in I]
    return sum(xs)/len(xs) if len(xs)>=50 else None
def view(row,side):
    t,b,a,bids,asks=row
    if side=='UP': return b,a,bids
    return (None if a is None else round(1-a,4)),(None if b is None else round(1-b,4)),[(round(1-p,4),q) for p,q in asks]
def book_at(slug,t,side):
    i=bisect.bisect_right(BT.get(slug,[]),t)-1
    return None if i<0 else view(BOOK[slug][i],side)
def mid_after(slug,t,side,within=2.0):
    ts=BT.get(slug,[]);i=bisect.bisect_left(ts,t)
    if i>=len(ts) or ts[i]-t>within: return None
    b,a,_=view(BOOK[slug][i],side)
    return None if b is None or a is None else (b+a)/2
def own_prints(slug,t0,t1,side):
    """own-side (t, price, qty, is_seller_aggr)"""
    ts=TT.get(slug,[]);out=[]
    for t,p,q,d in TR[slug][bisect.bisect_left(ts,t0):bisect.bisect_right(ts,t1)] if slug in TR else []:
        if p is None or q is None or d not in('buy','sell'):continue
        if side=='UP': out.append((t,p,q,d=='sell'))
        else: out.append((t,round(1-p,4),q,d=='buy'))
    return out
def lvl(bids,px):
    for p,q in bids or []:
        if p is not None and abs(p-px)<1e-9: return q
    return 0.0
TICK=0.01
VARIANTS=['T1a','T1b','T2a','T2b','T3a','T3b','T4a','T4b','T5a','T5b']
def first_trigger(slug,side,px,t0,t1,var):
    """first time in (t0,t1] the trigger condition is TRUE on the tape (event time)."""
    kind=var[:2];hi=var[2]=='b'
    if kind in('T1','T4'):
        pr=own_prints(slug,t0-2.0,t1,side)
        win=1.0 if kind=='T1' else 2.0; thr=(200 if hi else 50) if kind=='T1' else (500 if hi else 200)
        for i,(t,p,q,s) in enumerate(pr):
            if t<=t0:continue
            tot=0.0
            for (t2,p2,q2,s2) in pr:
                if t-win<t2<=t:
                    if kind=='T1':
                        if s2 and p2>=px-1e-9: tot+=q2
                    else: tot+= -q2 if s2 else q2
            if (kind=='T1' and tot>=thr) or (kind=='T4' and tot<=-thr): return t
        return None
    if kind in('T2','T5'):
        b0=book_at(slug,t0,side)
        if not b0:return None
        q0=lvl(b0[2],px); m0=None if b0[0] is None or b0[1] is None else (b0[0]+b0[1])/2
        ts=BT.get(slug,[])
        for row in BOOK[slug][bisect.bisect_right(ts,t0):bisect.bisect_right(ts,t1)]:
            b,a,bids=view(row,side)
            if kind=='T2':
                if q0>0 and lvl(bids,px)<= (0.25 if hi else 0.5)*q0: return row[0]
            else:
                if m0 is not None and b is not None and a is not None and (b+a)/2<=m0-(0.02 if hi else 0.01)+1e-9: return row[0]
        return None
    if kind=='T3':
        a0=avg60(t0)
        if a0 is None:return None
        thr=10 if hi else 5; sg=1 if side=='UP' else -1
        t=math.floor(t0)+1
        while t<=t1:
            a=avg60(t)
            if a is not None and sg*(a-a0)<=-thr: return float(t)
            t+=1
        return None
