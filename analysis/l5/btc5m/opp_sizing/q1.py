import sys,json,collections
sys.path.insert(0,'/home/user/wt-resid/analysis/l5/btc5m/residual_control')
import ld2
from decimal import Decimal as D
steps=collections.defaultdict(list)
for dep,m in ld2.allmsgs():
    t,b=m['message'].split(' ',1)
    if t!='L5_BTC5M_STEP': continue
    j=json.loads(b); steps[j['market']].append(j)
W=ld2.windows()
print('windows',len(W),'with steps',sum(1 for w in W if w['m'] in steps))
pre=collections.Counter(); post=collections.Counter(); posttop=collections.Counter()
locked=0; nlock_early=0
for w in W:
    ss=sorted({json.dumps(s,sort_keys=True):s for s in steps.get(w['m'],[])}.values(),key=lambda s:s['t_in_window_s'])
    led=None
    for s in ss:
        ae=s.get('accumulation_eval') or {}
        L=(ae.get('ledger') or {}).get('held') or {}
        u,d=D(L.get('UP') or 0),D(L.get('DOWN') or 0)
        m=min(u,d)
        key=(s.get('entry') or {}).get('why')
        tag='post' if m>0 else 'pre'
        (post if m>0 else pre)[(s.get('why'),key)]+=1
        if m>0 and led is None: led=s['t_in_window_s']
    if led is not None:
        locked+=1
        if led<200: nlock_early+=1
print('windows with locked pair in steps',locked,'locked before t=200',nlock_early)
print('PRE-lock step why/entry.why'); [print(' ',k,v) for k,v in pre.most_common(12)]
print('POST-lock step why/entry.why'); [print(' ',k,v) for k,v in post.most_common(15)]
