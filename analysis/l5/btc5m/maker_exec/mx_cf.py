import json,sys,collections,datetime as dt
sys.path.insert(0,'/tmp/claude-0/s/528723647497/scratchpad')
from mx_orders import orders,own,ts
TICK=0.01
def outcomes(W):
  o={}
  for w,L in W.items():
    ps=[float(r['p_up']) for t,r in L if r.get('p_up') is not None and (r.get('t_in_window_s') or 0)>255]
    o[w]=None if not ps else ('UP' if ps[-1]>0.9 else 'DOWN' if ps[-1]<0.1 else None)
  return o
def cand(r,side):
  for c in ((r.get('accumulation_eval') or {}).get('candidates') or []):
    if c.get('side')==side: return c
def proxy_fill(path,px):
  for b,a in path:
    if b<px-1e-9 or a<=px+1e-9: return True
  return False
def run(f,cad,prec,maxrep=3):
  R=json.load(open(f));O,W=orders(R);OUT=outcomes(W)
  res=collections.Counter();pnl=0.0;ex=[]
  for o in O:
    if o['fq']>0 or not o['bo'] or OUT.get(o['w']) is None: continue
    px=o['px'];t_last=o['t0'];reps=0
    L=W[o['w']]
    for i,(t,r) in enumerate(L):
      if t<=o['t0']: continue
      if o['tend'] and t>o['tend']+0.5 and reps==0: break
      if (r.get('t_in_window_s') or 0)>240: break
      bo=own(r,o['side'])
      if not bo: continue
      if bo[0]>=px+TICK-1e-9 and t-t_last>=cad:
        c=cand(r,o['side'])
        if not c or c.get('ev_per_ct') is None or float(c['ev_per_ct'])<0: res['reprice_blocked_ev']+=1;continue
        npx=float(c['maker_px'])
        if npx>=bo[1]-1e-9 or npx>0.96: res['blocked_px']+=1;continue
        reps+=1;px=npx;t_last=t;res['reprices']+=1
        path=[own(rr,o['side']) for tt,rr in L[i+1:] if tt<=t+60 and own(rr,o['side'])]
        if proxy_fill(path,px):
          res['proxy_fills']+=1; win=1.0 if OUT[o['w']]==o['side'] else 0.0
          v=prec*o['q']*(win-px); pnl+=v; ex.append((o['w'],o['side'],px,o['q'],win)); break
        if reps>=maxrep: break
  return res,pnl,ex
if __name__=='__main__':
  for f in sys.argv[1:]:
    for cad in (5,10,20):
      res,p,ex=run(f,cad,prec=0.6)
      wins=sum(e[4] for e in ex)
      print(f,'cad',cad,dict(res),'credited_fills',len(ex),'won',int(wins),'modelled_net_usd(prec0.6) %+.4f'%p)
