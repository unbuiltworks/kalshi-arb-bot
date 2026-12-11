from ev import *
import random,json
base={w:run(w,RULES['1x'],'LIN') for w in WS}
L=[]
def boot(d):
  random.seed(7);bs=sorted(sum(random.choice(d) for _ in d)/len(d) for _ in range(5000));return bs[125],bs[4874]
L.append('| rule | fill model | mean $/win | Δ vs 1x | 95% CI Δ | ex-0725 mean | worst | P(loss>0.15) | matched Σ | residual Σ | 0725 | 0740 | binding caps (orders) |')
L.append('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
for fm in ('HC','LIN'):
  for n in ['1x','uni2x','uni3x','uni5x','cheap2x','cheap3x','cheap5x','repl2x','repl3x','repl5x']:
    rs,s=summ(n,fm); d=[r['pnl']-base[r['w']]['pnl'] for r in rs]; lo,hi=boot(d)
    x=[r['pnl'] for r in rs if r['w']!='0725z']
    bc={k:v for k,v in s['binds'].items() if k not in('none','mult') and v}
    g={r['w']:r['pnl'] for r in rs}
    L.append('| %s | %s | %+.4f | %+.4f | [%+.4f, %+.4f] | %+.4f | %+.4f | %.2f | %+.4f | %+.4f | %+.4f | %+.4f | %s |'%(n,fm,s['mean'],sum(d)/24,lo,hi,sum(x)/23,s['worst'],s['p_loss15'],s['matched'],s['resid'],g['0725z'],g['0740z'],bc or '-'))
L.append('')
L.append('| window | 1x | repl2x HC | repl3x HC | uni2x HC | uni5x HC |')
L.append('|---|---|---|---|---|---|')
R={n:{w:run(w,RULES[n],'HC') for w in WS} for n in ('repl2x','repl3x','uni2x','uni5x')}
for w in WS: L.append('| %s | %+.4f | %+.4f | %+.4f | %+.4f | %+.4f |'%(w,base[w]['pnl'],*[R[n][w]['pnl'] for n in ('repl2x','repl3x','uni2x','uni5x')]))
open('tables.md','w').write('\n'.join(L));print('\n'.join(L))
