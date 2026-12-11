from ld2 import *
from itertools import combinations
from decimal import Decimal as Dd
import datetime as dt, json, sys
W=[w for w in windows() if w['m']>='cpc-btc-updown-5m-2026-12-10-2325z']
def ts(s): return dt.datetime.fromisoformat(s[:19])
def wstart(m):
    d,hm=m.split('-5m-')[1].rsplit('-',1); return dt.datetime.fromisoformat(d+'T'+hm[:2]+':'+hm[2:4]+':00')
def tag(w):
    acc=w['bs'].get('ACCUMULATE')
    for f in w['fills']: f['strat']='S'
    if not acc: return True
    for s,qk in (('UP','up_qty'),('DOWN','down_qty')):
        tq=Dd(acc.get(qk) or 0)
        if tq==0: continue
        fs=[f for f in w['fills'] if f['side']==s]
        ok=False
        for r in range(1,len(fs)+1):
            for c in combinations(range(len(fs)),r):
                if sum(fs[i]['q'] for i in c)==tq:
                    # check cost vs ACC cost later jointly
                    for i in c: fs[i]['strat']='A'
                    ok=True;break
            if ok:break
    ca=sum(f['px']*f['q'] for f in w['fills'] if f['strat']=='A')
    return ca==Dd(acc['cost_total_usd'])
def settle(fills,o):
    U=sum(f['q'] for f in fills if f['side']=='UP');Dn=sum(f['q'] for f in fills if f['side']=='DOWN')
    C=sum(f['px']*f['q'] for f in fills)
    return (U if o=='UP' else Dn)-C
for w in W:
    w['tagok']=tag(w); st=wstart(w['m'])
    inv={'UP':Dd(0),'DOWN':Dd(0)}
    for f in w['fills']:
        f['tl']=300-(ts(f['t'])-st).total_seconds()
        oth='DOWN' if f['side']=='UP' else 'UP'
        f['unm_before']=inv[f['side']]-inv[oth]   # >=0 => directional (guarded)
        f['guarded']=f['unm_before']>=0
        inv[f['side']]+=f['q']
    # FIFO residual
    for s in ('UP','DOWN'):
        oth='DOWN' if s=='UP' else 'UP'
        m=min(inv['UP'],inv['DOWN']); left=m
        for f in [x for x in w['fills'] if x['side']==s]:
            mq=min(f['q'],left); left-=mq; f['matched']=mq; f['resid']=f['q']-mq
    if w['o'] is None: continue
    w['net']=settle(w['fills'],w['o'])
if __name__=='__main__':
  for w in W:
    print('==',w['m'][-16:],'out',w['o'],'net',w.get('net'),'log',w['pnl_log'],'tag',w['tagok'])
    for f in w['fills']:
        print('   %5s %-4s %.2f x%.2f tl=%3d %s unm_b=%+.2f matched=%.2f resid=%.2f'%(f['strat'],f['side'],f['px'],f['q'],f['tl'],'G' if f['guarded'] else 'c',f['unm_before'],f['matched'],f['resid']))
