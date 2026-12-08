import sys;sys.path.insert(0,'.');from ev import *
import json,statistics as stt,csv,random
D=SP+'opening2/'; T={**json.load(open(D+'tape_train.json')),**json.load(open(D+'tape_hold.json'))}
def mk(Tw,t,side,h):
    b=sim.book(Tw,t+h)
    if not b: return None
    m=(b[0]+b[1])/2; return m if side=='UP' else 1-m
def ests(ws,now,bid,ask):
    mid=(bid+ask)/2; pe=existing(ws,now); pc=clean(ws,now,K)
    if pe is None or pc is None: return None
    return dict(pe=pe,mid=mid,pc=pc,pd=blend(pc,mid,W),pde=blend(pe,mid,WE))
F=[]
for w,Tw in T.items():
    ws=wsof('2026-12-08',w)
    if ws not in M: continue
    y=M[ws]['y']; t=ws+5
    while t<ws+285:
        b=sim.book(Tw,t)
        if b and 0<b[0]<b[1]<1:
            E=ests(ws,t,b[0],b[1])
            if E:
                for side,p in (('UP',round(b[0],2)),('DOWN',round(1-b[1],2))):
                    if p<=0.01: continue
                    tf=sim.fills(Tw,side,p,t,t+5,False)
                    if not tf: continue
                    win=(y==1)==(side=='UP'); m5=mk(Tw,tf,side,5); m60=mk(Tw,tf,side,60)
                    F.append(dict(ws=ws,t=t-ws,side=side,p=p,real=(1 if win else 0)-p,m5=None if m5 is None else m5-p,m60=None if m60 is None else m60-p,
                        **{k:(v if side=='UP' else 1-v)-p for k,v in E.items()}))
        t+=5
def summ(S):
    if not S: return 'n 0'
    se=stt.pstdev([f['real'] for f in S])/len(S)**.5
    m5=[f['m5'] for f in S if f['m5'] is not None]; m60=[f['m60'] for f in S if f['m60'] is not None]
    return f"n {len(S)} | windows {len({f['ws'] for f in S})} | settle {stt.mean(f['real'] for f in S):+.4f} (se {se:.4f}) | m5 {stt.mean(m5):+.4f} | m60 {stt.mean(m60):+.4f}"
for lab,S in (('TRAIN <17:00Z',[f for f in F if f['ws']<SPLIT]),('HOLDOUT >=17:00Z',[f for f in F if f['ws']>=SPLIT])):
    print(f'\n### Calibrated at-bid fills, {lab}')
    print('all fills:',summ(S))
    print('| estimator | mean predicted edge (value-price) | realized settle value-price, all | selected edge>0 | not selected | selected edge>0.02 | corr(edge,realized) | per-window: selected minus window-mean (mean, windows with both) |')
    print('|---|---|---|---|---|---|---|---|')
    for n,k in EST:
        sel=[f for f in S if f[k]>0]; ns=[f for f in S if f[k]<=0]; s2=[f for f in S if f[k]>0.02]
        xs=[f[k] for f in S]; ys=[f['real'] for f in S]; mx,my=stt.mean(xs),stt.mean(ys)
        c=sum((a-mx)*(b-my) for a,b in zip(xs,ys))/ (len(xs)*stt.pstdev(xs)*stt.pstdev(ys)) if stt.pstdev(xs)>0 else float('nan')
        dw=[]
        for ws in {f['ws'] for f in S}:
            A=[f['real'] for f in S if f['ws']==ws]; B=[f['real'] for f in S if f['ws']==ws and f[k]>0]
            if B and len(B)<len(A): dw.append(stt.mean(B)-stt.mean(A))
        print(f"| {n} | {stt.mean(xs):+.4f} | {my:+.4f} | {summ(sel)} | {summ(ns)} | {summ(s2)} | {c:+.3f} | {(stt.mean(dw) if dw else float('nan')):+.4f} ({len(dw)}) |")
# live fills
L=[]
from importlib import util
sys.path.insert(0,SP+'accum'); from orders import ORD
for o in ORD:
    if o['state']!='FILLED': continue
    ws=wsof('2026-12-08',o['w']); 
    if ws not in M: continue
    L.append(('12-08',ws,o['t1'],o['side'],o['px']))
for r in csv.DictReader(open(SP+'friday/orders.csv')):
    if float(r['filled_qty'] or 0)<=0: continue
    ws=wsof('2026-12-04',r['window']); L.append(('12-04',ws,ws+float(r['t_last_s']),r['side'],float(r['limit_own'])))
# for live fills, decision-time estimators use book at nearest earlier STEP row
import pickle,bisect
RR=pickle.load(open('rows.pkl','rb')); byw={}
for r in RR:
    if r['src']!='tape': byw.setdefault(r['ws'],[]).append(r)
for v in byw.values(): v.sort(key=lambda r:r['t'])
LF=[]
for day,ws,tf,side,p in L:
    rs=[r for r in byw.get(ws,[]) if r['t']<=tf-ws]
    if not rs: continue
    r=rs[-1]; E=ests(ws,ws+r['t'],r['bid'],r['ask'])
    if not E: continue
    win=(M[ws]['y']==1)==(side=='UP')
    LF.append(dict(ws=ws,real=(1 if win else 0)-p,m5=None,m60=None,**{k:(v if side=='UP' else 1-v)-p for k,v in E.items()}))
print(f'\n### LIVE fills (12-04 + 12-08, estimators at the last STEP before the fill): n={len(LF)}, all realized {stt.mean(f["real"] for f in LF):+.4f}')
print('| estimator | selected edge>0: n, realized | not selected: n, realized |'); print('|---|---|---|')
for n,k in EST:
    a=[f['real'] for f in LF if f[k]>0]; b=[f['real'] for f in LF if f[k]<=0]
    print(f"| {n} | {len(a)}, {stt.mean(a) if a else float('nan'):+.4f} | {len(b)}, {stt.mean(b) if b else float('nan'):+.4f} |")
