"""REPLAY AUDIT (THEORETICAL): stranded vs completed first/extend legs of config B; pre-submission observables; filters (IS 21 Nov chosen, OOS 28 Nov) as first-order counterfactual (units removed, no re-simulation).
    python3 analysis/l5/sports/manual_maker_reference/audit_openings.py B
"""
import sys, json, bisect, statistics as st
from decimal import Decimal as D
sys.path.insert(0,'.');sys.path.insert(0,'analysis/l5/sports/manual_maker_reference');sys.path.insert(0,'analysis/l5/sports/throughput')
import replay_abcd as R, scale_common as SCM
from src import sports_winwin_maker as W
cfg={'B':W.CONFIG_B,'C':W.CONFIG_C}[sys.argv[1]]
rows=[]
for day in ('IS_21nov','OOS_28nov'):
 fr,meta=SCM.load(day)
 for s,frames in sorted(fr.items()):
  oc=(meta.get(s) or {}).get('outcome_yes')
  if oc is None: continue
  feats=[]; e,cnt,_,_=R.sim(frames,oc,cfg,feats=feats,start_t=(meta.get(s) or {}).get('start_t'))
  if not feats: continue
  good=[f for f in frames if f['yes_ask']>f['yes_bid']]; ts=[f['t'] for f in good]
  def at(t):
    return good[max(0,min(bisect.bisect_right(ts,t)-1,len(ts)-1))]
  fifo={'YES':[],'NO':[]}
  for f in feats:
    sd,px,q,t=f['side'],f['px'],int(f['qty']),f['t']; o='NO' if sd=='YES' else 'YES'
    rem=q
    while rem and fifo[o]:
      u=fifo[o][0]; m=min(u['left'],rem); u['left']-=m; rem-=m
      u['pair']+=m*(1-u['px']-float(px))
      if u['left']==0: fifo[o].pop(0)
    if rem:
      # opening/extend unit; pre-submission observables at t-3s (decision time)
      td=t-3; f0=at(td); f60=at(td-60); f300=at(td-300)
      mid=lambda g:float(g['yes_bid']+g['yes_ask'])/2
      sg=1 if sd=='YES' else -1
      u=dict(day=day,m=s,side=sd,px=float(px),n=rem,left=rem,pair=0.0,
        drift60_c=100*sg*(mid(f0)-mid(f60)),drift300_c=100*sg*(mid(f0)-mid(f300)),
        flow60=float((f0.get('vol') or 0)-(f60.get('vol') or 0)),
        spread=f['spread'],jump=f['jump'],vel=f['vel'],inplay=f['inplay'],
        imb=(lambda b,a:(b-a)/(b+a) if b and a else 0)(f0.get('bid_q') or 0,f0.get('ask_q') or 0)*sg,
        depth=(f0.get('bid_q') if sd=='YES' else f0.get('ask_q')) or 0,
        pay=1 if (sd=='YES')==(oc==1) else 0)
      fifo[sd].append(u); rows.append(u)
for u in rows:
  u['stranded']=u['left']; u['matched']=u['n']-u['left']
  u['value']=u['pair']+u['left']*(u['pay']-u['px'])   # pair margin + lone settlement
json.dump(rows,open(f'analysis/l5/sports/manual_maker_reference/audit_openings_{sys.argv[1]}.json','w'))
def summ(rs,lab):
  S=[r for r in rs if r['stranded']==r['n']]; M=[r for r in rs if r['stranded']==0]
  print(lab,'units',len(rs),'stranded',len(S),'val %.2f'%sum(r['value'] for r in S),'completed',len(M),'val %.2f'%sum(r['value'] for r in M),'partial val %.2f'%sum(r['value'] for r in rs if 0<r['stranded']<r['n']))
  for k in ('px','drift60_c','drift300_c','flow60','spread','vel','imb','depth'):
    print('  %-10s stranded med %8.3f  completed med %8.3f'%(k,st.median(r[k] for r in S),st.median(r[k] for r in M)))
  print('  inplay share stranded %.2f completed %.2f'%(sum(r['inplay'] for r in S)/len(S),sum(r['inplay'] for r in M)/len(M)))
for d in ('IS_21nov','OOS_28nov'): summ([r for r in rows if r['day']==d],d)
# filters chosen on IS, evaluated OOS: avoided stranded loss vs sacrificed value
F={'drift60<0 (adverse move into us)':lambda r:r['drift60_c']<0,'drift300<-1':lambda r:r['drift300_c']<-1,
 'vel>=2':lambda r:r['vel']>=2,'spread>=3':lambda r:r['spread']>=3,'inplay':lambda r:r['inplay'],
 'px<0.20':lambda r:r['px']<0.20,'px>0.80':lambda r:r['px']>0.80,'imb<-0.3':lambda r:r['imb']<-0.3}
for name,fn in F.items():
  for d in ('IS_21nov','OOS_28nov'):
    rs=[r for r in rows if r['day']==d and fn(r)]
    al=sum(r['value'] for r in rs if r['stranded']); sp=sum(r['value'] for r in rs if not r['stranded'])
    print('%-34s %s blocked_units %3d  stranded value removed %7.2f  completed value sacrificed %7.2f  net effect %+7.2f'%(name,d,len(rs),al,sp,-(al+sp)))
