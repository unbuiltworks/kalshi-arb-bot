import json,sys,collections
sys.path.insert(0,'/tmp/claude-0/s/528723647497/scratchpad')
from mx_orders import orders
from mx_imp import placestep
def placestep(W,o):
  for t,r in W[o['w']]:
    if abs(t-o['t0'])<1e-6: return r
for f in sys.argv[1:]:
  R=json.load(open(f));O,W=orders(R);c=collections.defaultdict(lambda:[0,0])
  for o in O:
    if not o['bo'] or abs(o['px']-o['bo'][0])>1e-9: continue
    d=placestep(W,o).get('depth') or {}
    q=d.get('bid_shares' if o['side']=='UP' else 'ask_shares')
    if q is None: k='?'
    else:
      q=float(q); k='<50' if q<50 else '50-200' if q<200 else '200-500' if q<500 else '>=500'
    c[k][0]+=1;c[k][1]+=o['fq']>0
  print(f,'JOIN orders by queue ahead (shares at own touch):',{k:'%d/%d'%(v[1],v[0]) for k,v in sorted(c.items())})
