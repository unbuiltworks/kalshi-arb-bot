"""Build a per-fill feature table for Bosona BTC5m fills from public data.
Inputs: wallets/bosona.jsonl (Bosona activity), aq/strikes.json (gamma eventMetadata),
aq/tapes/<slug>.json (public market trade tape: [ts, outcome_index, side, price, size, wallet10]).
Output: aq/out/fills.json, aq/out/windows.json (aggregates only are committed)."""
import json,os,bisect,statistics as st,sys
B=sys.argv[1] if len(sys.argv)>1 else '/tmp/claude-0/s/528723647497/scratchpad'
S=json.load(open(f'{B}/aq/strikes.json'))
T_LO,T_HI,SPLIT=1793232000,1794441600,1793923200
def tape(slug):
    fn=f'{B}/aq/tapes/{slug}.json'
    if not os.path.exists(fn): return None
    r=sorted(json.load(open(fn)),key=lambda x:x[0])
    ts=[x[0] for x in r]; pu=[x[3] if x[1]==0 else 1-x[3] for x in r]
    return ts,pu
def med(tp,a,b):
    ts,pu=tp; i=bisect.bisect_left(ts,a); j=bisect.bisect_right(ts,b)
    return st.median(pu[i:j]) if j>i else None
fills={}
for l in open(f'{B}/wallets/bosona.jsonl'):
    x=json.loads(l)
    if x.get('type')!='TRADE' or x.get('side')!='BUY': continue
    s=x.get('slug','')
    if not s.startswith('btc-updown-5m-'): continue
    T=int(s.rsplit('-',1)[1])
    if not(T_LO<=T<T_HI) or s not in S: continue
    fills.setdefault(s,[]).append((x['timestamp'],x['outcome'],float(x['price']),float(x['size'])))
rows=[];wins=[]
for s,fs in fills.items():
    T=int(s.rsplit('-',1)[1]); m=S[s]; upwon=m['op'][0]=='1'
    tp=tape(s)
    fs.sort(key=lambda f:f[0])
    inv={'Up':0.0,'Down':0.0};cost={'Up':0.0,'Down':0.0}
    for k,(ts,side,p,q) in enumerate(fs):
        oth='Down' if side=='Up' else 'Up'
        role='OPEN' if k==0 else ('EXTEND' if inv[side]>=inv[oth] else 'COMPLETE')
        won=(side=='Up')==upwon; t=ts-T
        r=dict(s=s,T=T,hold=T>=SPLIT,t=t,side=side,p=p,q=q,role=role,won=won,pnl=q*((1 if won else 0)-p),
               inv_side=inv[side],inv_oth=inv[oth],avg_side=(cost[side]/inv[side] if inv[side] else None),
               avg_oth=(cost[oth]/inv[oth] if inv[oth] else None),first_side_fill=inv[side]==0)
        if tp:
            sg=(lambda v:None if v is None else (v if side=='Up' else 1-v))
            r['pre10']=sg(med(tp,ts-10,ts-1)); r['pre60']=sg(med(tp,ts-70,ts-55)); r['pre30']=sg(med(tp,ts-35,ts-25))
            r['open']=sg(med(tp,T-15,T+2)); r['post30']=sg(med(tp,ts+1,ts+30)); r['post5']=sg(med(tp,ts+1,ts+5))
        inv[side]+=q;cost[side]+=p*q
        rows.append(r)
    wins.append(dict(s=s,T=T,ptb=m['ptb'],fin=m['fin']))
json.dump(rows,open(f'{B}/aq/out/fills.json','w'))
print(len(rows),len(fills))
