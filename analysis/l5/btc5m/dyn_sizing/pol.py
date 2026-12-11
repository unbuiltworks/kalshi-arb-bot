from ev import *
import random
POL=['1x','all2x','all3x','all5x','repl2x','repl3x','repl5x','cheap2x','cheap3x','cheap5x']
L=[]
for fm in ('HC','LIN'):
  b={w:run(w,RULES['1x'],fm) for w in WS}
  L+=['','**Fill model %s**'%fm,'','| policy | net $/win | net Σ | acq $ Σ | return on acq | matched Σ | residual Σ | +cycles Σ | Δnet / Δcontracts vs 1x ($/ct) | 0725 Δ | 0740 Δ | gain:loss ratio | worst | P(loss>0.15) | first binding constraint (count) |','|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|']
  for n in POL:
    r={w:run(w,RULES[n],fm) for w in WS}
    net=sum(x['pnl'] for x in r.values()); acq=sum(x['cost'] for x in r.values())
    dct=sum(x['ct'] for x in r.values())-sum(x['ct'] for x in b.values())
    dn=net-sum(x['pnl'] for x in b.values())
    g=r['0725z']['pnl']-b['0725z']['pnl']; l=b['0740z']['pnl']-r['0740z']['pnl']
    fb=collections.Counter(x['firstbind'][1] for x in r.values() if x['firstbind'])
    p=[x['pnl'] for x in r.values()]
    L.append('| %s | %+.4f | %+.4f | %.3f | %+.1f%% | %+.4f | %+.4f | %d | %s | %+.4f | %+.4f | %s | %+.4f | %.2f | %s |'%(n,net/24,net,acq,100*net/acq,sum(x['matched'] for x in r.values()),sum(x['resid'] for x in r.values()),sum(x['cyc'] for x in r.values()),
      '%+.4f'%(dn/dct) if dct>1e-9 else '-',g,-l,('%.1f'%(g/l) if l>1e-9 else ('inf (0740 unchanged)' if g>0 else '-')),min(p),sum(x< -0.15 for x in p)/24,dict(fb) or '-'))
open('policies.md','w').write('\n'.join(L));print('\n'.join(L))
