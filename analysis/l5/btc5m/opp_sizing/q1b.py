import sys,json,collections
sys.path.insert(0,'/home/user/wt-resid/analysis/l5/btc5m/residual_control')
import ld2
from decimal import Decimal as D
tw=collections.Counter(); spreads=[]; n=0; byw=collections.defaultdict(list)
seen=set()
for dep,m in ld2.allmsgs():
    t,b=m['message'].split(' ',1)
    if t!='L5_BTC5M_STEP': continue
    j=json.loads(b)
    k=(j['market'],j.get('step_seq'),j.get('utc'))
    if k in seen: continue
    seen.add(k)
    L=((j.get('accumulation_eval') or {}).get('ledger') or {}).get('held') or {}
    if min(D(L.get('UP') or 0),D(L.get('DOWN') or 0))<=0: continue
    if j.get('t_in_window_s',999)>=270: continue
    ps=(j.get('sizing') or {}).get('payoff_sizing') or {}
    for s,v in ps.items():
        if isinstance(v,dict): tw[(v.get('why'),v.get('trajectory_why'))]+=1
    p=j.get('pricing') or {}
    try: sp=D(p['ask'])-D(p['bid'])
    except Exception: continue
    n+=1; spreads.append(sp); byw[j['market']].append((j['t_in_window_s'],str(sp)))
print('post-lock steps t<270 unique',n); print(tw.most_common())
import statistics
c=collections.Counter(str(s) for s in spreads); print('spread dist',sorted(c.items()))
print('maker-touch pair cost = 1-spread; share of steps with 1-spread<=0.96:',sum(1 for s in spreads if s>=D('0.04'))/max(1,n))
