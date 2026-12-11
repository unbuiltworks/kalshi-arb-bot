import sys,json,random,collections
sys.path.insert(0,'/home/user/wt-resid/analysis/l5/btc5m/residual_control')
import ld2
from decimal import Decimal as D
rep={}
for dep,m in ld2.allmsgs():
    t,b=m['message'].split(' ',1)
    if t=='L5_BTC5M_SESSION_REPORT':
        j=json.loads(b)
        if j.get('market') and j.get('orders'):
            if len(j['orders'])>=len((rep.get(j['market']) or {}).get('orders') or []): rep[j['market']]=j
W=[w for w in ld2.windows() if w['o']]
rows=[]
for w in W:
    fills=w['fills']
    for od in rep[w['m']]['orders']:
        v=od.get('venue') or {}; ct=v.get('createTime') or ''
        side=od['side']; oth='DOWN' if side=='UP' else 'UP'
        mine=sum(f['q'] for f in fills if f['side']==side and f['tf']<ct)
        other=sum(f['q'] for f in fills if f['side']==oth and f['tf']<ct)
        oc=sum(f['q']*f['px'] for f in fills if f['side']==oth and f['tf']<ct)
        unm=other-mine
        basis=(oc/other) if other>0 else None
        px=D(od['price']); q=D(od['qty']); fq=D(od.get('filled_qty') or 0)
        kind='COMPLETE' if unm>0 else ('OPEN' if mine==0 and other==0 else 'EXTEND')
        rows.append(dict(m=w['m'],o=w['o'],side=side,px=px,q=q,fq=fq,unm=unm,basis=basis,kind=kind,
            lock=(None if basis is None else 1-basis-px)))
print('orders',len(rows),'windows',len(W))
c=collections.Counter((r['kind'],r['fq']>0) for r in rows);print(c)
comp=[r for r in rows if r['kind']=='COMPLETE']
cb=[r for r in comp if r['q']<r['unm']]
print('COMPLETE orders',len(comp),'qty<unmatched (clip-bound)',len(cb),'filled of those',sum(1 for r in cb if r['fq']>0))
lockok=[r for r in cb if r['lock'] is not None and r['lock']>=D('0.04')]
print('clip-bound with pair cost<=0.96',len(lockok),'filled',sum(1 for r in lockok if r['fq']>=r['q']))
# MODELLED opp sizing: scale filled clip-bound locking completions to min(4q, unm); extra fills iff original fully filled
def ev(extra_rows):
    byw=collections.defaultdict(D)
    for r,x in extra_rows:
        byw[r['m']]+=x*((1 if r['o']==r['side'] else 0)-r['px'])
    return byw
add=[]
for r in lockok:
    if r['fq']>=r['q']:
        x=min(4*r['q'],r['unm'])-r['q']
        if x>0: add.append((r,x))
treat=ev(add); notional=sum(r['px']*x for r,x in add)
ms=[w['m'] for w in W]
def boot(byw,n=4000):
    vals=[float(byw.get(m,0)) for m in ms]; out=[]
    for _ in range(n):
        s=[random.choice(vals) for _ in vals]; out.append(sum(s)/len(s))
    out.sort(); return sum(vals)/len(vals),out[int(.025*n)],out[int(.975*n)]
random.seed(7)
print('TREAT (opp sizing on lock>=0.04 completions): states',len(add),'extra ct',sum(x for _,x in add),'notional',notional,'per-window mean/CI',boot(treat))
# risk-matched control: same added notional on random filled orders (any kind), extra fills iff fully filled
filled=[r for r in rows if r['fq']>=r['q'] and r['fq']>0]
cm=[]
for k in range(2000):
    left=notional; ex=[]
    pool=random.sample(filled,len(filled))
    for r in pool:
        if left<=0: break
        x=min(3*r['q'],left/r['px']); ex.append((r,x)); left-=x*r['px']
    cm.append(float(sum(ev(ex).values()))/len(ms))
cm.sort(); t=float(sum(treat.values()))/len(ms)
print('CONTROL random-state same notional per-window mean',sum(cm)/len(cm),'2.5/97.5',cm[50],cm[1950],'P(control>=treat)',sum(1 for x in cm if x>=t)/len(cm))
# Imbalance-growing (OPEN/EXTEND) scaling, for reference only (rejected class)
ig=[(r,3*r['q']) for r in filled if r['kind']!='COMPLETE']
print('REFERENCE x4 on OPEN/EXTEND fills (rejected class):',boot(ev(ig)))
for r,x in add: print(' ',r['m'][-5:],r['side'],r['px'],'q',r['q'],'unm',r['unm'],'lock',round(r['lock'],3),'extra',x,'outcome',r['o'])
