"""Recorder burst sizes (trade rows / ladder states per market per emission) from tape B. OFFLINE, aggregates printed only.
usage (repo root): python3 analysis/l5/btc5m_replay_parity/burst_sizes.py   (paths: scratchpad inputs as in parity.py)"""
import sys,json
sys.argv=['x'];sys.path[:0]=['analysis/l5/btc5m_replay_parity']
import parity as P
S='/tmp/claude-0/s/528723647497/scratchpad/'
em=P.load_emissions(S+'exp40raw',S+'parity/repull.jsonl')
seen=set(); new=[]; capped_rate=[]
prev=None
for t in sorted(em['T'],key=P.ep):
    te=P.ep(t)
    for m,v in em['T'][t].items():
        k={(x.get('trade_time'),x['px'],x['qty'],x.get('dir')) for x in v}
        n=len(k-seen); seen|=k
        if prev: new.append((n,len(v)))
        if len(v)>=200 and prev:
            span=te-min(x['t'] for x in v)
            capped_rate.append(len(v)/max(span,0.01))
    prev=te
ns=sorted(n for n,_ in new); print('new unique rows per market-emission p50/p90/p99/max',[ns[int(f*len(ns))] for f in (.5,.9,.99)],ns[-1])
print('rows per emission when not capped max',max(l for n,l in new if l<200))
cr=sorted(capped_rate); print('capped emissions',len(cr),'retained rate rows/s p50,max',round(cr[len(cr)//2],1),round(cr[-1],1),'-> implied rows per 5.13s p50,max',round(cr[len(cr)//2]*5.13),round(cr[-1]*5.13))
import sys
sys.argv=['x'];sys.path[:0]=['analysis/l5/btc5m_replay_parity']
import parity as P
S='/tmp/claude-0/s/528723647497/scratchpad/'
em=P.load_emissions(S+'exp40raw',S+'parity/repull.jsonl')
r = []  # ladder: implied states per emission interval for capped emissions
for t,p in em['L'].items():
    te=P.ep(t)
    for m,v in p.items():
        if len(v)>=40:
            sp=te-min(x['t'] for x in v); r.append(40/max(sp,0.05)*5.13)
r.sort(); print('ladder capped market-emissions',len(r),'implied states per 5.13s p50/p90/p99/max',[round(r[int(f*len(r))]) for f in (.5,.9,.99)],round(r[-1]))
