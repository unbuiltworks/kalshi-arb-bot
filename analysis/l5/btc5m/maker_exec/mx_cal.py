import json,sys,collections
sys.path.insert(0,'/tmp/claude-0/s/528723647497/scratchpad')
from mx_orders import orders,classify
def proxy(o,px,path):
  for b,a in path:
    if b<px-1e-9 or a<=px+1e-9: return True
  return False
for f in sys.argv[1:]:
  R=json.load(open(f));O,W=orders(R)
  cm=collections.Counter(); stale=collections.Counter(); life=[]
  for o in O:
    if not o['bo']: continue
    pf=proxy(o,o['px'],o['path']); af=o['fq']>0; cm[(af,pf)]+=1
    if not af:
      mx=max([b-o['px'] for b,a in o['path']]+[0])
      stale['ran_away>=1tick' if mx>0.0095 else 'never_away']+=1
      stale['ended_cancel' if o['tend'] else 'ended_noclose']+=1
  print(f,'(actual_fill,proxy_fill):',dict(cm)); print(' unfilled:',dict(stale))
