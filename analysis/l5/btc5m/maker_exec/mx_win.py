import json,sys,collections
sys.path.insert(0,'/tmp/claude-0/s/528723647497/scratchpad')
from mx_orders import orders
from mx_cf import outcomes
for f in sys.argv[1:]:
  R=json.load(open(f));O,W=orders(R);OUT=outcomes(W)
  inv=collections.defaultdict(lambda:{'UP':[0,0],'DOWN':[0,0]});nf=collections.Counter();npl=collections.Counter()
  for r in R:
    w=r['market'][-5:]; npl[w]+=len(r.get('placed') or [])
    for s,q,p,_ in r.get('fills') or []:
      inv[w][s][0]+=float(q);inv[w][s][1]+=float(q)*float(p);nf[w]+=1
  T=collections.Counter()
  print(f); print(' win  out  placed fills  UPct DNct  matched  resid   total')
  for w in sorted(W):
    i=inv[w];m=min(i['UP'][0],i['DOWN'][0]);o=OUT.get(w)
    av=lambda s:i[s][1]/i[s][0] if i[s][0] else 0
    mt=m*(1-av('UP')-av('DOWN')) if m else 0
    tot=(i[o][0] if o else float('nan'))-i['UP'][1]-i['DOWN'][1]
    print(' %s %-5s %4d %4d  %5.2f %5.2f %+.4f %+.4f %+.4f'%(w,o,npl[w],nf[w],i['UP'][0],i['DOWN'][0],mt,tot-mt,tot))
    if o: T['m']+=mt;T['t']+=tot;T['n']+=1;T['pl']+=npl[w];T['f']+=nf[w]
  print(' SUM(n=%d settled-known) placed %d fills %d matched %+.4f resid %+.4f total %+.4f'%(T['n'],T['pl'],T['f'],T['m'],T['t']-T['m'],T['t']))
