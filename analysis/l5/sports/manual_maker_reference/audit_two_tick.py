"""REPLAY AUDIT (THEORETICAL): why B (Win-Win admission) lost more than B_noadmit and A.
Per-fill classification open/extend/complete x floor_up/floor_down with 60 s markout
and settlement value; normalised by contracts, capital, unpaired contract-hours.
B_fix/C_fix = risk_reducing_exempt (floor-improving completions exempt from the
$12 cap, marginal floor): RAISES the floor but LOSES MORE expected net -> rejected.
    python3 analysis/l5/sports/manual_maker_reference/audit_two_tick.py IS_21nov OOS_28nov
"""
import sys, json, bisect, collections
from dataclasses import replace
from decimal import Decimal as D
sys.path.insert(0,'.');sys.path.insert(0,'analysis/l5/sports/manual_maker_reference');sys.path.insert(0,'analysis/l5/sports/throughput')
import replay_abcd as R, scale_common as SCM
from src import sports_winwin_maker as W
BIG=D(10**6)
ARMS={'B_noadmit':replace(W.CONFIG_B,name='n',max_loss_usd=BIG,pair_cap=D('1.00')),'B':W.CONFIG_B,
 'B_fix':replace(W.CONFIG_B,name='f',risk_reducing_exempt=True),'C':W.CONFIG_C,
 'C_fix':replace(W.CONFIG_C,name='f',risk_reducing_exempt=True),
 'C_pair1.00':replace(W.CONFIG_C,name='p',pair_cap=D('1.00'))}
out={}
for day in sys.argv[1:]:
 fr,meta=SCM.load(day)
 for an,cfg in ARMS.items():
  cat=collections.defaultdict(lambda:[0,0.0,0.0]); net=0.0; floors=[]; traded=0; contracts=0; cap=0.0;ucs=0.0
  for s,frames in sorted(fr.items()):
    oc=(meta.get(s) or {}).get('outcome_yes')
    if oc is None: continue
    marks=[]; e,cnt,_,_=R.sim(frames,oc,cfg,marks=marks)
    if not cnt['fills']: continue
    traded+=1; net+=float(e['net']); floors.append(float(min(e['payoff_vector'].values())))
    good=[f for f in frames if f['yes_ask']>f['yes_bid']]; ts=[f['t'] for f in good]
    mids=[(f['yes_bid']+f['yes_ask'])/2 for f in good]
    inv=W.Inventory(); last=None
    for t,sd,px,q in marks:
      if last is not None: ucs+=float(abs(inv.qty['YES']-inv.qty['NO']))*(t-last)
      last=t
      imb=inv.qty['YES']-inv.qty['NO']; f0=inv.floor()
      k='open' if imb==0 else ('extend' if (imb>0)==(sd=='YES') else 'complete')
      inv.add(sd,px,q); k+=('|floor_up' if inv.floor()>f0 else '|floor_down')
      m=mids[min(bisect.bisect_left(ts,t+60),len(ts)-1)]; v=m if sd=='YES' else 1-m
      pay=1 if (sd=='YES')==(oc==1) else 0
      c=cat[k]; c[0]+=int(q); c[1]+=float(v-px)*int(q); c[2]+=float(pay-px)*int(q)
      contracts+=int(q); cap+=float(px*q)
    ucs+=float(abs(inv.qty['YES']-inv.qty['NO']))*(frames[-1]['t']-last)
  r=dict(net=round(net,2),traded=traded,contracts=contracts,capital=round(cap,1),
    net_c_per_contract=round(100*net/contracts,2),net_pct_capital=round(100*net/cap,2),
    unpaired_contract_hours=round(ucs/3600,1),net_c_per_unpaired_hr=round(100*net/(ucs/3600),2),
    mean_settled_floor=round(sum(floors)/len(floors),2),worst_floor=round(min(floors),2),
    mkts_floor_ge0=sum(f>=0 for f in floors),
    fills={k:dict(contracts=v[0],markout60_c=round(100*v[1]/v[0],2),settle_value_c=round(100*v[2]/v[0],2)) for k,v in sorted(cat.items())})
  out[f'{day}/{an}']=r; print(day,an,json.dumps(r),flush=True)
json.dump(out,open('analysis/l5/sports/manual_maker_reference/audit_two_tick_result.json','w'),indent=1)
