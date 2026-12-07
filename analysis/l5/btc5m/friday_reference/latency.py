#!/usr/bin/env python3
"""Latency measurements behind LATENCY.md (read-only, exploratory script).

Needs the RAW Railway log exports of deployment e38cf464 (not committed):
  logs/reports.json      the 24 L5_BTC5M_SESSION_REPORT lines
  logs/steps1..5.json    the L5_BTC5M_STEP lines, 15:05Z-17:06Z
and data/fills.csv from this directory (path below is relative to the
directory the script is run from). Prints markdown-style rows:
  | metric | n | p50 | p95 | p99 | max | min |
Timestamps: step `utc` and `cancel_sent_at` are OUR clock; createTime,
insertTime and lastTransactTime are the VENUE's clock.
"""
import json,collections,re,csv
from datetime import datetime
from decimal import Decimal as D
def ts(s):
    s=s.replace("Z","+00:00"); m=re.match(r"(.*\.\d{6})\d*(\+00:00)$",s)
    return datetime.fromisoformat(m.group(1)+m.group(2) if m else s)
def q(xs,p):
    xs=sorted(xs); 
    if not xs: return None
    k=(len(xs)-1)*p; f=int(k); c=min(f+1,len(xs)-1); return xs[f]+(xs[c]-xs[f])*(k-f)
def row(name,xs):
    xs=[x for x in xs if x is not None]
    print("| %s | %d | %.3f | %.3f | %.3f | %.3f | %.3f |"%(name,len(xs),q(xs,.5),q(xs,.95),q(xs,.99),max(xs),min(xs)) if xs else "| %s | 0 |"%name)
steps={}; logts={}
for i in range(1,6):
    for r in json.load(open(f'logs/steps{i}.json'))['deploy']:
        m=r['message']
        if m.startswith('L5_BTC5M_STEP '):
            b=json.loads(m[m.find('{'):]); steps[(b['market'],b['utc'])]=b; logts[(b['market'],b['utc'])]=r['timestamp']
orders={}
for r in json.load(open('logs/reports.json'))['deploy']:
    m=r['message']; b=json.loads(m[m.find('{'):])
    for o in b['orders']: orders[o['venue_order_id']]=dict(o,market=b['market'])
S=sorted(steps.items())
# (a) book age
for k in ['pricing','depth_at_decision','depth']:
    row('stream_age '+k,[float(b[k]['stream_age_s']) for _,b in S if b.get(k) and b[k].get('stream_age_s') not in (None,'')])
row('stream_age pricing, steps that placed',[float(b['pricing']['stream_age_s']) for _,b in S if b.get('pricing') and b['placed'] and b['pricing'].get('stream_age_s')])
# step utc vs railway log ts ; step cadence
row('railway_log_ts - step.utc',[(ts(logts[k])-ts(b['utc'])).total_seconds() for k,b in S])
cad=[]; prev=None
for (mk,u),b in S:
    if prev and prev[0]==mk: cad.append(b['t_in_window_s']-prev[1])
    prev=(mk,b['t_in_window_s'])
row('step cadence (all)',cad); row('step cadence (<20s)',[c for c in cad if c<20])
# placed orders: step.utc -> venue createTime ; create->insert ; insert->last
d1=collections.defaultdict(list); ci=collections.defaultdict(list); seq=collections.defaultdict(list)
placed_step={}
for (mk,u),b in S:
    for j,p in enumerate(b['placed']):
        o=orders.get(p[3]); 
        if not o: continue
        placed_step[p[3]]=(mk,u,j)
        kind='TAKER' if not o['sent_post_only'] else 'MAKER'
        d1[kind].append((ts(o['venue']['createTime'])-ts(u)).total_seconds())
        d1[kind+'_slot%d'%j].append((ts(o['venue']['createTime'])-ts(u)).total_seconds())
print('orders mapped to a step',len(placed_step),'of',len(orders))
for k,v in sorted(d1.items()): row('venue.createTime - step.utc '+k,v)
for o in orders.values():
    kind='TAKER' if not o['sent_post_only'] else 'MAKER'
    v=o['venue']; ci[kind].append((ts(v['insertTime'])-ts(v['createTime'])).total_seconds())
for k,v in ci.items(): row('venue insert - create '+k,v)
# fills
mf=[];tf=[];tf_e2e=[];mf_e2e=[]; rej=[]; can=[]
for o in orders.values():
    v=o['venue']; ins,last=ts(v['insertTime']),ts(v['lastTransactTime'])
    if D(o['filled_qty'])>0:
        (tf if not o['sent_post_only'] else mf).append((last-ins).total_seconds())
        ps=placed_step.get(o['venue_order_id'])
        if ps: (tf_e2e if not o['sent_post_only'] else mf_e2e).append((last-ts(ps[1])).total_seconds())
    elif v['state']=='ORDER_STATE_REJECTED': rej.append((last-ins).total_seconds())
    else:
        if o['cancel_sent_at']: can.append((last-ts(o['cancel_sent_at'])).total_seconds())
row('fill: lastTransact - insert MAKER',mf); row('fill: lastTransact - insert TAKER',tf)
print('taker last-insert values',sorted(round(x,3) for x in tf))
row('e2e: lastTransact - step.utc MAKER',mf_e2e); row('e2e: lastTransact - step.utc TAKER',tf_e2e)
row('reject: last - insert',rej); row('cancel: venue last - our cancel_sent_at (unfilled cancelled)',can)
# fill visibility: step in which fill first reported - venue fill time
seen={}
for (mk,u),b in S:
    for f in b['fills']: seen.setdefault(f[3],u)
vis=collections.defaultdict(list)
for oid,u in seen.items():
    o=orders[oid]; vis['TAKER' if not o['sent_post_only'] else 'MAKER'].append((ts(u)-ts(o['venue']['lastTransactTime'])).total_seconds())
for k,v in vis.items(): row('fill seen in STEP - venue fill time '+k,v)
# completion condition lead for takers
fills=list(csv.DictReader(open('analysis/l5/btc5m/friday_reference/data/fills.csv')))
byw=collections.defaultdict(list)
for f in fills: byw[f['market']].append(f)
out=[]
for o in orders.values():
    if o['sent_post_only'] or D(o['filled_qty'])==0: continue
    mk=o['market']; ps=placed_step.get(o['venue_order_id']); side=o['side']; hv='UP' if side=='DOWN' else 'DOWN'
    wsteps=[(u,b) for (m_,u),b in S if m_==mk]
    idx=[i for i,(u,b) in enumerate(wsteps) if u==ps[1]][0] if ps else None
    first=None; i=idx
    while i is not None and i>=0:
        u,b=wsteps[i]
        if not b.get('bid'): break
        # inventory known to us before this step: fills with venue time < step utc
        cut=ts(o['venue']['createTime']) if i==idx else ts(u)
        hq=sum(D(f['qty']) for f in byw[mk] if f['side']==hv and ts(f['fill_utc'])<cut); hc=sum(D(f['qty'])*D(f['own_price']) for f in byw[mk] if f['side']==hv and ts(f['fill_utc'])<cut)
        lq=sum(D(f['qty']) for f in byw[mk] if f['side']==side and ts(f['fill_utc'])<cut)
        if hq<=lq or hq==0: break
        ask=(1-D(b['bid'])) if side=='DOWN' else D(b['ask'])
        if hc/hq+ask+D('0.01')>D('0.90'): break
        first=u; i-=1
    out.append((mk[-5:],o['venue_order_id'],ps and ps[1][11:23], first and first[11:23], (ts(ps[1])-ts(first)).total_seconds() if first else None, (ts(o['venue']['createTime'])-ts(first)).total_seconds() if first else None,(ts(o['venue']['lastTransactTime'])-ts(first)).total_seconds() if first else None, ps and wsteps[idx][1]['why']))
for x in sorted(out): print(x)
row('taker: condition first observable step -> send step',[x[4] for x in out]); row('taker: condition first observable -> venue create',[x[5] for x in out]); row('taker: condition first observable -> fill',[x[6] for x in out])
print('n cond at send step only',sum(1 for x in out if x[4]==0),'n earlier',sum(1 for x in out if x[4] and x[4]>0),'none',sum(1 for x in out if x[4] is None))

# sequential submit gap within a step
gap=[]
bystep=collections.defaultdict(list)
for oid,(mk,u,j) in placed_step.items(): bystep[(mk,u)].append((j,ts(orders[oid]['venue']['createTime'])))
for k,v in bystep.items():
    v.sort()
    for a,b in zip(v[:-1],v[1:]): gap.append((b[1]-a[1]).total_seconds())
row('venue create gap between consecutive orders of one step',gap)
row('step.utc - last venue createTime in step',[(ts(k[1])-max(x[1] for x in v)).total_seconds() for k,v in bystep.items()])
row('step.utc - first venue createTime in step',[(ts(k[1])-min(x[1] for x in v)).total_seconds() for k,v in bystep.items()])
# time from previous step end to this step's first order create (cycle)
# maker fills: within 1s share
import statistics
print('maker fills <=0.1s',sum(x<=0.1 for x in mf),'<=1s',sum(x<=1 for x in mf),'<=5.2s',sum(x<=5.2 for x in mf),len(mf))
# taker fill price vs limit (improvement) and book at step
print('--- prior steps for early-observable takers')
for x in sorted(out):
    if x[4] and x[4]>0:
        mk=[m for m in byw if m.endswith(x[0])][0]
        ws=[(u,b) for (m_,u),b in S if m_==mk]
        o=orders[x[1]]; ps=placed_step[x[1]]
        pr=[(u[11:19],b['why'],b['refused'],(b['sizing'] or {}).get('side_refusals',{}).get(o['side']),[p[:3] for p in b['placed'] if p[0]==o['side']]) for u,b in ws if x[3]<=u[11:23]<ps[1][11:23]]
        print(x[0],x[1],pr)
print('--- step work = cadence - 5.0 sleep, by orders placed / cancels in the later step')
wk=collections.defaultdict(list); prev=None
for (mk,u),b in S:
    if prev and prev[0]==mk:
        d=(ts(u)-ts(prev[1])).total_seconds()-5.0
        if d<15:
            key=(len(b['placed']), 'cancel' if b['cancelled'] else 'nocancel', 'fillsseen' if b['fills'] else 'nofills')
            wk[key].append(d); wk[('placed',len(b['placed']))].append(d)
            if len(b['placed'])==1:
                o=orders[b['placed'][0][3]]; wk[('1 order','TAKER' if not o['sent_post_only'] else 'MAKER')].append(d)
    prev=(mk,u)
for k in sorted(wk,key=str): row('work '+str(k),wk[k])
print('--- one-order steps: bounds')
ub=collections.defaultdict(list); inside=0; n=0; prev=None; pos=[]
for (mk,u),b in S:
    if prev and prev[0]==mk and len(b['placed'])==1:
        w=(ts(u)-ts(prev[1])).total_seconds()-5.0
        if w<15:
            o=orders[b['placed'][0][3]]; k='TAKER' if not o['sent_post_only'] else 'MAKER'
            back=(ts(u)-ts(o['venue']['createTime'])).total_seconds()
            ub[k].append(w-back); n+=1; inside+= 0<=back<=w; pos.append(back/w)
            if k=='TAKER' and b.get('pricing') and b['pricing'].get('stream_age_s'): ub['TAKER_incl_book_age'].append(w-back+float(b['pricing']['stream_age_s']))
    prev=(mk,u)
for k,v in ub.items(): row('step start -> venue create (upper bound decision->venue) '+k,v)
print('venue create inside our step interval',inside,'/',n,'relative position p50',sorted(pos)[len(pos)//2])
