import json,datetime as dt,collections
from ev import OUT
R=json.load(open('/tmp/claude-0/s/528723647497/scratchpad/fcvtape/steps.json')); R.sort(key=lambda r:r['utc'])
ts=lambda s:dt.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
W=collections.defaultdict(list)
for r in R: W[r['market'][-5:]].append(r)
seen=set(); rows=[]
for w,rs in W.items():
  out=OUT.get(w)
  if out is None: continue
  for i,r in enumerate(rs):
    for c in (r.get('winwin_trace') or {}).get('candidates') or []:
      if c.get('reason')!='no_positive_conservative_ev': continue
      key=(w,c.get('cluster_id'),c.get('side'))
      if key in seen: continue
      seen.add(key)
      s=c['side']; px=float(c['ev_tried'][0][0]) if c.get('ev_tried') else float(c['cand_px'])
      fair=float(c['fair_used']); mid=float(c['mid_value'])
      # evidence-not-fill: a later step in window where this side's ask <= px
      t0=ts(r['utc']); touched=False
      for r2 in rs[i+1:]:
        if ts(r2['utc'])-t0>60: break
        try: b,a=float(r2['bid']),float(r2['ask'])
        except: continue
        sa = a if s=='UP' else 1-b
        if sa<=px+1e-9: touched=True;break
      val=(1.0 if s==out else 0.0)-px
      rows.append(dict(w=w,side=s,px=px,fair_e=fair-px,mid_e=mid-px,touched=touched,val=val,role=c.get('role')))
def agg(name,f):
  x=[r for r in rows if f(r)]
  if not x: print('| %s | 0 |'%name); return
  t=[r for r in x if r['touched']]
  print('| %s | %d | %+.4f | %d | %s |'%(name,len(x),sum(r['val'] for r in x)/len(x),len(t),'%+.4f'%(sum(r['val'] for r in t)/len(t)) if t else '-'))
print('| group (dropped as no_positive_conservative_ev, unique cluster x side) | n | settled value/ct, all | n touched within 60s (proxy fill) | settled value/ct, touched |')
print('|---|---|---|---|---|')
agg('all',lambda r:True)
agg('FCV fair - px > 0',lambda r:r['fair_e']>0)
agg('FCV fair - px <= 0',lambda r:r['fair_e']<=0)
agg('mid - px >= 0.02',lambda r:r['mid_e']>=0.02)
agg('mid - px < 0.02',lambda r:r['mid_e']<0.02)
agg('px <= 0.20',lambda r:r['px']<=0.20)
agg('role open',lambda r:r['role']=='open')
agg('role != open',lambda r:r['role']!='open')
print('windows:',len({r['w'] for r in rows}))
