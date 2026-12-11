"""Sports fill-conditioned value: for each FILL, outcome of the bought side vs (a) mid just before the fill,
(b) fill price. Historical fills x venue settlement; quotes from the event series (not a full tape)."""
import json,gzip,bisect,collections,statistics as st
from datetime import datetime
OS='/tmp/claude-0/s/528723647497/scratchpad/os/'
fills=json.load(open(OS+'fills.json'))
meta=json.load(open('/home/user/wt-sports-rw/analysis/l5/sports/reward_select/mkt_meta.json'))
ts=lambda s: datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
Q={}
for l in gzip.open(OS+'events.jsonl.gz','rt'):
    r=json.loads(l)
    Q[r['slug']]=[(ts(e['t']) if isinstance(e['t'],str) else e['t'],float(e['bid']),float(e['ask'])) for e in r['events'] if e.get('bid') not in(None,'None') and e.get('ask') not in(None,'None')]
ts=lambda s: datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
# lead/complete labelling: per market, the side whose fill increases imbalance = add; reduces = completion
rows=[]
pos=collections.defaultdict(lambda:{'YES':0.0,'NO':0.0})
for f in sorted(fills,key=lambda r:r['t']):
    s=f['slug']; m=meta.get(s) or {}
    if m.get('yes_px') is None: continue
    side=f['side']; px=float(f['px']); q=float(f['qty']); P=pos[s]
    opp='NO' if side=='YES' else 'YES'
    role='complete' if P[opp]-P[side]>1e-9 else 'add'
    P[side]+=q
    win=float(m['yes_px']) if side=='YES' else 1-float(m['yes_px'])
    qq=Q.get(s) or []; t=ts(f['t']); i=bisect.bisect_left([x[0] for x in qq],t)-1
    mid=None
    if i>=0 and t-qq[i][0]<=120:
        b,a=qq[i][1],qq[i][2]; mid_yes=(b+a)/2; mid=mid_yes if side=='YES' else 1-mid_yes
    start=ts(m['start']) if m.get('start') else None
    ph='live' if start and t>=start else 'pregame'
    rows.append(dict(role=role,ph=ph,q=q,px=px,win=win,mid=mid))
def summ(sel,name):
    w=sum(r['q'] for r in sel)
    if not w: return
    e_px=sum(r['q']*(r['win']-r['px']) for r in sel)/w
    m=[r for r in sel if r['mid'] is not None]; wm=sum(r['q'] for r in m)
    e_mid=sum(r['q']*(r['win']-r['mid']) for r in m)/wm if wm else float('nan')
    gap=sum(r['q']*(r['mid']-r['px']) for r in m)/wm if wm else float('nan')
    # bootstrap-free SE approx
    sd=st.pstdev([r['win']-r['px'] for r in sel]) if len(sel)>1 else 0
    print(f"{name:22s} n={len(sel):4d} ct={w:7.1f}  E[win-px]={e_px:+.3f} (se~{sd/len(sel)**.5:.3f})  E[win-mid_before]={e_mid:+.3f} (n_mid={len(m)})  mid-px={gap:+.3f}")
for role in('add','complete'):
    for ph in('live','pregame'):
        summ([r for r in rows if r['role']==role and r['ph']==ph],f'{role}/{ph}')
summ([r for r in rows if r['role']=='add'],'add/all')
summ(rows,'all')
