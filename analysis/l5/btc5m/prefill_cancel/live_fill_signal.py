"""LIVE fills x LIVE step touch path. For each filled seed/complement, was a 'touch moving through our
quote' signal visible in a decision step early enough that a cancel (decided at that step, ~0.04 s cancel RTT,
~0.22 s to venue terminal) would land before the venue fill time? Per-fill settled value = qty*(win - px):
settlement is linear in fills, so this is the exact settled contribution of that fill (controller reactions
after a non-fill are not modelled). Outcome = lane's own settle_recon outcome (UNVERIFIED by venue in log)."""
import json,collections
from datetime import datetime
def ts(s): return datetime.fromisoformat(s.replace('Z','+00:00')).timestamp() if s else None
S=json.load(open('live_steps.json')); O=json.load(open('live_orders.json'))
by=collections.defaultdict(list)
for s in S:
  if s['bid'] is not None: by[s['market']].append(s)
CANCEL_LAND=0.26   # decision->cancel at venue (RTT 0.04 + terminal p95 ~0.29 measured incl. skew); conservative
def my_ask(s,side): return s['ask'] if side=='UP' else round(1-s['bid'],2)
def opp_bid(s,side): return s['bid'] if side=='UP' else round(1-s['ask'],2)
res=[]; seen=collections.defaultdict(float)
for o in sorted(O,key=lambda r:r['create'] or ''):
  if not o['create']: continue
  m=o['market']; tc=ts(o['create']); filled=o['filled']>0; tf=ts(o['ltt']) if filled else None
  tend=tf if filled else ts(o['ltt'])
  role='SEED' if seen[m]==0 else 'COMPLEMENT/EXTEND'
  if filled: seen[m]+=1
  steps=[s for s in by[m] if tc-6<=s['t']<=tend]
  win=None if o['outcome'] not in ('UP','DOWN') else (1.0 if o['outcome']==o['side'] else 0.0)
  val=None if win is None else round(o['filled']*(win-o['px']),4)
  for k in (1,2,3):
    sig=None
    for a,b in zip(steps,steps[1:]):
      if b['t']<tc: continue
      dask=my_ask(a,o['side'])-my_ask(b,o['side'])   # our side's ask falling toward us = touch moving through
      if dask>=k*0.01-1e-9 and my_ask(b,o['side'])>o['px']:
        sig=b; break
    land=None if sig is None else sig['t']+CANCEL_LAND
    res.append(dict(market=m[-10:],side=o['side'],px=o['px'],qty=o['qty'],filled=filled,role=role,k=k,
      rest_s=None if not filled else round(tf-tc,2),signal=sig is not None,
      lead_s=None if (sig is None or not filled) else round(tf-sig['t'],2),
      cancel_before_fill=(sig is not None and (not filled or land<tf)),val=val,outcome=o['outcome']))
json.dump(res,open('live_fill_signal.json','w'),indent=0)
for k in (1,2,3):
  R=[r for r in res if r['k']==k]; F=[r for r in R if r['filled']]
  fs=[r for r in F if r['signal']]; fb=[r for r in fs if r['cancel_before_fill']]
  adv=[r for r in fb if r['val'] is not None and r['val']<0]; prof=[r for r in fb if r['val'] is not None and r['val']>=0]
  U=[r for r in R if not r['filled'] and r['signal']]
  print(f"k={k}: filled {len(F)} (val {sum(r['val'] or 0 for r in F):+.4f}); signal before fill {len(fs)}; cancel lands first {len(fb)}: "
        f"adverse {len(adv)} saved {-sum(r['val'] for r in adv):+.4f}, profitable forgone {len(prof)} {-sum(r['val'] for r in prof):+.4f}; "
        f"net of cancelling all landed {-sum(r['val'] or 0 for r in fb):+.4f}; unfilled-with-signal {len(U)}")
  print('   lead s (signal->fill):',sorted(r['lead_s'] for r in fs))
rs=sorted(r['rest_s'] for r in res if r['k']==1 and r['filled']); print('rest time to fill',rs)

# Variant B (proximate): signal measured over the LAST decision interval whose end step is early enough
# for the cancel to land before the fill (the cadence-feasible moment closest to the fill).
print('--- proximate (last feasible step before fill) ---')
out=[]
for o in O:
  if o['filled']<=0 or not o['create']: continue
  m=o['market']; tc=ts(o['create']); tf=ts(o['ltt'])
  st=[s for s in by[m] if s['t']<=tf-CANCEL_LAND and s['t']>=tc-6]
  win=None if o['outcome'] not in ('UP','DOWN') else (1.0 if o['outcome']==o['side'] else 0.0)
  val=None if win is None else o['filled']*(win-o['px'])
  ok = len(st)>=2 and st[-1]['t']>=tc
  d=(my_ask(st[-2],o['side'])-my_ask(st[-1],o['side'])) if ok else None
  out.append((ok,d,val,tf-tc))
print('fills',len(out),'with a step strictly between placement and fill-0.26s:',sum(1 for x in out if x[0]),' no outcome:',sum(1 for x in out if x[2] is None))
for k in (1,2,3):
  hit=[x for x in out if x[0] and x[1]>=k*0.01-1e-9]
  print(f'k={k}: flagged {len(hit)}, saved(adverse) {-sum(v for _,_,v,_ in hit if v<0):+.4f}, forgone(profitable) {sum(v for _,_,v,_ in hit if v>=0):+.4f}, net {-sum(v for _,_,v,_ in hit):+.4f}')
