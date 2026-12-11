from open_eval import *
import collections
def mk(base,mode):
  def f(o,inv,k):
    if k=='COMPLETE': return 1.0
    locked=min(inv['UP'][0],inv['DOWN'][0])>0
    if mode=='A': r=1.0
    elif locked: r=5.0
    elif mode=='B+open':
      e=edge(o); r=3.0 if (o['px']<=0.20+1e-9 and 300-o['tin']>=150 and e is not None and e>=0.03) else 1.0
    else: r=1.0
    return base*r
  return f
rows=[]
print('| base $ | mode | fill | total | mean | worst | neg | matched | resid | 0725z | 0740z | caps bound (orders) |')
print('|---|---|---|---|---|---|---|---|---|---|---|---|')
for fm in ('HC',):
 for clip in (0.05,0.10,0.15,0.25):
  for mode in ('A','B','B+open'):
    n='%s_%s'%(clip,mode); RULES[n]=mk(clip/0.05,mode)
    rs,s=summ(n,fm); d={r['w']:r['pnl'] for r in rs}
    b={k:v for k,v in s['binds'].items() if k not in('mult','none') and v}
    print('| %.2f | %s | %s | %+.4f | %+.4f | %+.4f | %d | %+.4f | %+.4f | %+.4f | %+.4f | %s |'%(clip,mode,fm,s['total'],s['mean'],s['worst'],s['n_neg'],s['matched'],s['resid'],d['0725z'],d['0740z'],b or '-'))
