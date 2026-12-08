"""Task 1 feature build. Public BTC5m tape rows: [ts, outcome_index(0=Up), taker side, price, size, wallet10].
The v2 trades tape lists TAKER records only (verified: Bosona's wallet appears only at its own fill seconds,
and its other fills are matched by same-size counterparty rows of the opposite orientation)."""
import json,os,bisect,random,pickle,math,collections
B='/tmp/claude-0/s/528723647497/scratchpad'
S=json.load(open(B+'/aq/strikes.json')); SPLIT=1793923200; T_LO,T_HI=1793232000,1794441600
WB=os.environ['L5_REF_TAKER_WALLET10']  # Bosona's 10-char taker-tape wallet prefix (not committed)
F=collections.defaultdict(list)
for l in open(B+'/wallets/bosona.jsonl'):
    x=json.loads(l)
    if x.get('type')!='TRADE' or x.get('side')!='BUY' or not x['slug'].startswith('btc-updown-5m-'): continue
    F[x['slug']].append(x)
random.seed(7)
class Tape:
    def __init__(s,rows):
        r=sorted(rows,key=lambda x:x[0]); s.ts=[x[0] for x in r]
        s.pu=[x[3] if x[1]==0 else 1-x[3] for x in r]
        s.d=[(1 if (x[1]==0)==(x[2]=='BUY') else -1) for x in r]  # +1 aggressor buys Up
        s.q=[x[4]*(x[3]) for x in r]; s.w=[x[5] for x in r]; s.raw=r
        s.lu=[];s.ld=[];lu=ld=None;tu=td=None
        for i in range(len(r)):
            if s.d[i]>0: lu,tu=s.pu[i],s.ts[i]
            else: ld,td=s.pu[i],s.ts[i]
            s.lu.append((lu,tu)); s.ld.append((ld,td))
    def touch(s,t,strict=False):
        """reconstructed Up bid/ask from the last aggressive sell/buy at or before t (strictly before if strict)"""
        i=(bisect.bisect_left if strict else bisect.bisect_right)(s.ts,t)-1
        if i<0: return None
        (a,ta),(b,tb)=s.lu[i],s.ld[i]
        if a is None or b is None or t-ta>30 or t-tb>30: return None
        if b>a: return None   # crossed after a level change: undefined
        return b,a
    def mid(s,t,strict=False):
        x=s.touch(t,strict); return None if x is None else (x[0]+x[1])/2
    def med(s,a,b):
        i=bisect.bisect_left(s.ts,a); j=bisect.bisect_right(s.ts,b)
        if j<=i: return None
        v=sorted(s.pu[i:j]); return v[len(v)//2]
    def flow(s,a,b):
        i=bisect.bisect_left(s.ts,a); j=bisect.bisect_right(s.ts,b)
        u=sum(s.q[k] for k in range(i,j) if s.d[k]>0); d=sum(s.q[k] for k in range(i,j) if s.d[k]<0)
        return (u-d)/(u+d) if u+d>0 else 0.0, u+d
    def vol(s,a,b):
        i=bisect.bisect_left(s.ts,a); j=bisect.bisect_right(s.ts,b); x=s.pu[i:j]
        if len(x)<3: return None
        return math.sqrt(sum((x[k]-x[k-1])**2 for k in range(1,len(x)))/(b-a))
def feats(tp,T,ts,sg,p,upwon):
    """sg=+1 for Up token, -1 for Down. All prices in bought-token space."""
    X=lambda v:None if v is None else (v if sg>0 else 1-v)
    tb=tp.touch(ts,strict=True)
    if tb is None: return None
    bid,ask=(tb[0],tb[1]) if sg>0 else (1-tb[1],1-tb[0])
    r=dict(T=T,hold=T>=SPLIT,t=ts-T,p=p,bid=bid,ask=ask,spr=ask-bid,pos=p-bid,
           mid0=(bid+ask)/2,won=int((sg>0)==upwon))
    m1=X(tp.mid(ts-1)); m11=X(tp.mid(ts-11)); m31=X(tp.mid(ts-31))
    r['mv10']=None if m1 is None or m11 is None else m1-m11
    r['mv30']=None if m1 is None or m31 is None else m1-m31
    f,v=tp.flow(ts-10,ts-1); r['flow10']=f*sg; r['vol10']=v
    r['sig60']=tp.vol(ts-60,ts-1)
    for h in (5,30,60):
        m=X(tp.mid(ts+h)); r[f'mm{h}']=None if m is None else m-p
    m=X(tp.med(ts+1,ts+5)); r['tm5']=None if m is None else m-p
    m=X(tp.med(ts+1,ts+30)); r['tm30']=None if m is None else m-p
    r['set']=r['won']-p
    return r
BO=[];POP=[]
for s,m in S.items():
    T=int(s.rsplit('-',1)[1])
    if not(T_LO<=T<T_HI): continue
    fn=f'{B}/aq/tapes/{s}.json'
    if not os.path.exists(fn): continue
    tp=Tape(json.load(open(fn))); upwon=m['op'][0]=='1'
    byts=collections.defaultdict(list)
    for i,t in enumerate(tp.ts): byts[t].append(i)
    for x in F.get(s,[]):
        ts=x['timestamp']; sg=1 if x['outcome']=='Up' else -1; p=float(x['price'])
        r=feats(tp,T,ts,sg,p,upwon)
        if r is None: continue
        # execution type: taker if Bosona's own wallet has a taker row in that second buying this token
        tk=any(tp.w[i]==WB and tp.d[i]==sg for i in byts.get(ts,[]))
        r.update(who='B',taker=int(tk),usd=p*float(x['size']),side=sg)
        BO.append(r)
    # population: every taker row => a maker BUY of the token the aggressor sold (sampled 15%)
    #             and a taker BUY of the token the aggressor bought (sampled 5%)
    for i in range(len(tp.ts)):
        if not(0<=tp.ts[i]-T<300): continue
        u=random.random()
        if u<0.15:
            sg=-tp.d[i]; p=tp.pu[i] if sg>0 else 1-tp.pu[i]
            r=feats(tp,T,tp.ts[i],sg,p,upwon)
            if r: r.update(who='M',taker=0,usd=tp.q[i],side=sg,bos=int(tp.w[i]==WB)); POP.append(r)
        elif u<0.20:
            sg=tp.d[i]; p=tp.pu[i] if sg>0 else 1-tp.pu[i]
            r=feats(tp,T,tp.ts[i],sg,p,upwon)
            if r: r.update(who='K',taker=1,usd=tp.q[i],side=sg); POP.append(r)
pickle.dump((BO,POP),open('t1rows.pkl','wb'))
print(len(BO),len(POP),sum(r['taker'] for r in BO))
