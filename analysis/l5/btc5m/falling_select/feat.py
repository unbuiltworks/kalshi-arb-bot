import json,collections,statistics as stt
from datetime import datetime
D='/tmp/claude-0/s/528723647497/scratchpad/'
S=json.load(open(D+'fcvtape/steps.json'));F=json.load(open(D+'fcvwork/fills.json'))
ts=lambda u: datetime.fromisoformat(u).timestamp()
W=collections.defaultdict(list)
for x in S: W[x['market'][-5:]].append(x)
for w in W: W[w].sort(key=lambda x:ts(x['decision_utc']))
def books(x):
    d=x.get('depth') or {}
    try: ub,ua=float(d['bid']),float(d['ask'])
    except: return None
    bs=float(d.get('bid_shares') or 0); as_=float(d.get('ask_shares') or 0)
    return {'UP':(ub,ua,bs,as_),'DOWN':(1-ua,1-ub,as_,bs)}
def feats(st,i,s,t0=None):
    """decision-time features for side s using steps st[:i+1] only (or t0 time)"""
    x=st[i]; tx=ts(x['decision_utc']) if t0 is None else t0
    hist=[(ts(y['decision_utc']),books(y)) for y in st[:i+1] if books(y)]
    hist=[(t,(b[s][0]+b[s][1])/2,b[s][0],b[s][2],b[s][3]) for t,b in hist if t<=tx]
    if not hist: return None
    tn,mn,bn,bsz,asz=hist[-1]
    def ago(n):
        c=[h for h in hist if h[0]<=tn-n]; return c[-1][1] if c else hist[0][1]
    f={'mid':mn,'bid':bn,'slope10':mn-ago(10),'slope30':mn-ago(30),'slope60':mn-ago(60)}
    last30=[h for h in hist if h[0]>=tn-30]
    prior=[h[1] for h in hist if tn-60<=h[0]<tn-10]
    f['newlow']=1 if (prior and mn<min(prior)-1e-9) else 0
    f['off_low60']=mn-min(h[1] for h in hist if h[0]>=tn-60)
    bids=[h[2] for h in hist[-3:]]; f['bid_up']=1 if len(bids)>=2 and bids[-1]>bids[0]+1e-9 else 0
    f['imb']=(bsz-asz)/(bsz+asz) if bsz+asz>0 else 0
    f['t_rem']=300-float(x.get('t_in_window_s') or 0)
    p=x.get('p_up'); f['fv_edge']=None if p is None else ((p if s=='UP' else 1-p)-bn)
    return f
TGT=0.96
def future(st,i,s,px,tx):
    o='DOWN' if s=='UP' else 'UP'
    for y in st[i+1:]:
        b=books(y)
        if b and ts(y['decision_utc'])>=tx and px+b[o][1]<=TGT+1e-9: return px+b[o][1]
    return None
rows=[]
# (A) falling-guard blocked episodes, conservative fill
for w,st in W.items():
    last={}
    for i,x in enumerate(st):
        b=books(x)
        if not b: continue
        ae=x.get('accumulation_eval') or {}
        for c in ae.get('candidates') or []:
            s=c.get('side')
            if c.get('why')!='DACC_SIDE_FALLING' or s not in b: continue
            bid,ask=b[s][0],b[s][1]
            if ask>0.20 or bid<0.01: continue
            tx=ts(x['decision_utc'])
            if tx-last.get(s,-1e9)<15: continue
            last[s]=tx
            filled=None
            for y in st[i+1:]:
                ty=ts(y['decision_utc'])
                if ty-tx>30: break
                by=books(y)
                if by and by[s][1]<=bid-0.01+1e-9: filled=ty;break
            if not filled: continue
            pc=future(st,i,s,bid,filled); f=feats(st,i,s)
            f.update(held=float(c.get('held') or 0),other_held=float(c.get('other_held') or 0))
            rows.append(dict(src='blocked',w=w,side=s,px=bid,q=0.05,good=pc is not None,pc=pc,**f))
# (B) actual directional/straddle fills
for z in F:
    if z['role'].startswith('completion'): continue
    st=W[z['w']]; idx=[k for k,y in enumerate(st) if ts(y['decision_utc'])<=z['t']-0.0]
    if not idx: continue
    i=idx[-1]; f=feats(st,i,z['side'])
    if not f: continue
    pc=future(st,i,z['side'],z['px'],z['t'])
    f.update(held=None,other_held=None)
    rows.append(dict(src='fill_'+z['role'],w=z['w'],side=z['side'],px=z['px'],q=z['qty'],good=pc is not None,pc=pc,**f))
json.dump(rows,open(D+'fs/rows.json','w'),indent=0)
print(len(rows),collections.Counter((r['src'],r['good']) for r in rows))
