import json,sys,collections
sys.path.insert(0,'/tmp/claude-0/s/528723647497/scratchpad')
from mx_orders import orders,own
from mx_cf import outcomes,proxy_fill
def placestep(W,o):
  for t,r in W[o['w']]:
    if abs(t-o['t0'])<1e-6: return r
if __name__=='__main__':
 for f in sys.argv[1:]:
  R=json.load(open(f));O,W=orders(R);OUT=outcomes(W)
  c=collections.Counter();d_f=0.0;d_u=0.0
  for o in O:
    if not o['bo'] or OUT.get(o['w']) is None: continue
    b,a=o['bo']
    if abs(o['px']-b)>1e-9 or a-b<0.0195: continue
    c['join_sp>1']+=1
    r=placestep(W,o); cc=[x for x in ((r.get('accumulation_eval') or {}).get('candidates') or []) if x.get('side')==o['side']]
    v=float(cc[0]['value']) if cc and cc[0].get('value') else None
    if v is None or v-(o['px']+0.01)<0: c['improve_ev_neg']+=1; continue
    c['improve_ok']+=1
    win=1.0 if OUT[o['w']]==o['side'] else 0.0
    if o['fq']>0: c['already_filled']+=1; d_f-=0.01*o['fq']
    else:
      if proxy_fill(o['path'],o['px']+0.01): c['newly_proxy_filled']+=1; c['won']+=win; d_u+=0.6*o['q']*(win-o['px']-0.01)
  print(f,dict(c),'delta filled(cost +1c) %+.4f  delta new fills(prec0.6) %+.4f  total %+.4f'%(d_f,d_u,d_f+d_u))
