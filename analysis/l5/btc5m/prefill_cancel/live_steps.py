"""LIVE: reduce L5_BTC5M_STEP exports to per-step touch rows; cadence and stream age (read-only)."""
import json,sys,statistics as st
from datetime import datetime
def ts(s): return datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
rows=[]
for f in sys.argv[1:]:
  for d in json.load(open(f))['deploy']:
    m=d['message']
    if not m.startswith('L5_BTC5M_STEP '): continue
    j=json.loads(m[m.index('{'):])
    da=j.get('depth_at_decision') or {}
    try: b=float(j['bid']); a=float(j['ask'])
    except Exception: b=a=None
    rows.append(dict(f=f.split('/')[-1][5:9],market=j.get('market'),t=ts(j['decision_utc']) if j.get('decision_utc') else None,
       tw=j.get('t_in_window_s'),bid=b,ask=a,age=da.get('stream_age_s'),pa=j.get('p_age_s')))
rows=[r for r in rows if r['t']]
rows.sort(key=lambda r:r['t'])
json.dump(rows,open('live_steps.json','w'))
def q(x,p): x=sorted(x); return x[min(len(x)-1,int(p*len(x)))]
iv=[b['t']-a['t'] for a,b in zip(rows,rows[1:]) if a['market']==b['market'] and b['t']-a['t']<60]
ag=[float(r['age']) for r in rows if r['age'] is not None]
print('steps',len(rows),'interval p50/p95/max',round(q(iv,.5),2),round(q(iv,.95),2),round(max(iv),2),'n',len(iv))
print('book stream_age p50/p95/max',q(ag,.5),q(ag,.95),max(ag),'n',len(ag))
