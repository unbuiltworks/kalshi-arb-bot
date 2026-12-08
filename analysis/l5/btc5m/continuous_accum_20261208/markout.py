import statistics as stt
exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'arms.py')).read().split("ARMS={")[0])
from orders import ORD
def mk(Tw,t,side,h):
    b=sim.book(Tw,t+h)
    if not b: return None
    m=(b[0]+b[1])/2; return m if side=='UP' else 1-m
def summ(lab,R):
    if not R: return
    for k in ('set','m5','m60'):
        v=[r[k] for r in R if r[k] is not None]
        se=stt.pstdev(v)/len(v)**0.5 if len(v)>1 else 0
        print(f"  {lab:34s} {k}: n {len(v):4d} mean(value-price) {stt.mean(v):+.4f} se {se:.4f}")
# 1) live fills (calibration days)
R=[]
for o in ORD:
    if o['state']!='FILLED' or o['w'] not in T: continue
    Tw=T[o['w']]; y=sim.settle(Tw,sim.t0(o['w'])); win=(y==1)==(o['side']=='UP')
    R.append(dict(set=(1 if win else 0)-o['px'],m5=(lambda m:None if m is None else m-o['px'])(mk(Tw,o['t1'],o['side'],5)),m60=(lambda m:None if m is None else m-o['px'])(mk(Tw,o['t1'],o['side'],60)),t=o['t1']-sim.t0(o['w'])))
print('LIVE fills'); summ('all',R); summ('first 60 s',[r for r in R if r['t']<60]); summ('after 60 s',[r for r in R if r['t']>=60])
# 2) every calibrated-model at-bid fill (both sides, every step) on 58 windows
R=[]
for w in WS:
    Tw=T[w]; T0=sim.t0(w); y=sim.settle(Tw,T0); t=T0+5
    while t<T0+285:
        b=bk(Tw,t)
        if b:
            for side,p in (('UP',b[0]),('DOWN',b[1])):
                if p<=0.01: continue
                tf=sim.fills(Tw,side,p,t,t+5,False)
                if tf:
                    win=(y==1)==(side=='UP'); m5=mk(Tw,tf,side,5); m60=mk(Tw,tf,side,60)
                    R.append(dict(set=(1 if win else 0)-p,m5=None if m5 is None else m5-p,m60=None if m60 is None else m60-p,t=t-T0,spr=round(1-b[1]-b[0],2)))
        t+=5
print('CALIBRATED-MODEL at-bid fills (58 windows)'); summ('all',R)
for a,b_ in ((0,60),(60,120),(120,200),(200,285)): summ(f't {a}-{b_}s',[r for r in R if a<=r['t']<b_])
