from sim import *
import statistics as stt, random
WS=sorted(OUT)
def rule_uniform(m): return lambda o,inv,k: m if k!='COMPLETE' else 1.0
def rule_cheap(m,thr=0.25): return lambda o,inv,k: (m if o['px']<=thr else 1.0) if k!='COMPLETE' else 1.0
def rule_extcheap(m,thr=0.25):  # cheap EXTEND only, opens stay 1x
  return lambda o,inv,k: (m if (k=='EXTEND' and o['px']<=thr) else 1.0) if k!='COMPLETE' else 1.0
def rule_inv(m,ref=0.5):  # constant-dollar-risk: qty ∝ ref/px, capped
  return lambda o,inv,k: max(1.0,min(m,ref/o['px'])) if k!='COMPLETE' else 1.0
RULES={'1x':lambda o,i,k:1.0}
for m in (2,3,5):
  RULES['uni%dx'%m]=rule_uniform(m); RULES['cheap%dx'%m]=rule_cheap(m)
def summ(name,fm):
  rs=[run(w,RULES[name],fm) for w in WS]
  p=[r['pnl'] for r in rs]
  b=collections.Counter()
  for r in rs: b.update(r['binds'])
  # halt: 3 consecutive <= -0.15 ; campaign cum min
  cum=0;mn=0;consec=0;halt=None
  for i,x in enumerate(p):
    cum+=x;mn=min(mn,cum);consec=consec+1 if x<=-0.15 else 0
    if consec>=3 and halt is None: halt=WS[i]
  return rs,dict(rule=name,fm=fm,total=sum(p),mean=sum(p)/len(p),sd=stt.pstdev(p),worst=min(p),best=max(p),
    p_loss15=sum(x< -0.15 for x in p)/len(p),n_neg=sum(x<-1e-9 for x in p),matched=sum(r['matched'] for r in rs),resid=sum(r['resid'] for r in rs),
    cummin=mn,halt=halt,binds=dict(b))
if __name__=='__main__':
  base=[run(w,RULES['1x'],'LIN')['pnl'] for w in WS]
  for fm in ('LIN','HC'):
    for n in RULES:
      rs,s=summ(n,fm)
      d=[r['pnl']-b for r,b in zip(rs,base)]
      # window bootstrap CI of mean diff
      random.seed(1);bs=sorted(sum(random.choice(d) for _ in d)/len(d) for _ in range(4000))
      print('%-8s %s tot %+.4f mean %+.4f sd %.4f worst %+.4f best %+.4f P>.15 %.2f neg %d matched %+.4f resid %+.4f cummin %+.4f halt %s dmean %+.4f CI[%+.4f,%+.4f] binds %s'%(
        n,fm,s['total'],s['mean'],s['sd'],s['worst'],s['best'],s['p_loss15'],s['n_neg'],s['matched'],s['resid'],s['cummin'],s['halt'],sum(d)/len(d),bs[100],bs[3899],s['binds']))
def rule_replenish(m):  # scale opening/extend only once a pair is locked in the window
  return lambda o,inv,k: (m if min(inv['UP'][0],inv['DOWN'][0])>0 else 1.0) if k!='COMPLETE' else 1.0
def rule_time(m):  # linear decay with time left
  return lambda o,inv,k: max(1.0,1+(m-1)*max(0,(240-o['tin'])/240)) if k!='COMPLETE' else 1.0
for m in (2,3,5):
  RULES['repl%dx'%m]=rule_replenish(m); RULES['time%dx'%m]=rule_time(m)
def rule_all(m): return lambda o,inv,k: m   # every order x m (completions also capped by scaled unmatched via U-ratio)
for m in (2,3,5): RULES['all%dx'%m]=rule_all(m)
