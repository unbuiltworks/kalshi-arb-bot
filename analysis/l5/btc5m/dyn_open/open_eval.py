import sys,collections
from ev import *   # RULES, summ, run, OUT
from decimal import Decimal as Dd
sys.path.insert(0,'/home/user/wt-next')
from src import l5_btc5m_fcv as FCV
CFG=FCV.config({})
def edge(o):
  if o['pu'] is None or o['bid'] is None: return None
  r=FCV.side_fair(side=o['side'],px=o['px'],p_up=o['pu'],bid=o['bid'],ask=o['ask'],t_left_s=300-o['tin'],cfg=CFG)
  return None if r is None else float(r['fair'])-o['px']
def rule_open(m,maxpx=0.20,mine=0.03,mint=150,post=5):
  def f(o,inv,k):
    if k=='COMPLETE': return 1.0
    if k=='OPEN':
      e=edge(o)
      return m if (o['px']<=maxpx+1e-9 and 300-o['tin']>=mint and e is not None and e>=mine) else 1.0
    return post if (post>1 and min(inv['UP'][0],inv['DOWN'][0])>0) else 1.0
  return f
R2={'1x':RULES['1x'],'repl5x(B)':RULES['repl5x']}
for m in (2,3,5):
  R2['open%dx+repl5x'%m]=rule_open(m)
R2['open3x(0.25,0.02)+repl5x']=rule_open(3,0.25,0.02)
R2['open3x(0.30,0.00,120)+repl5x']=rule_open(3,0.30,0.0,120)
RULES.update(R2)
# which windows' OPENs qualify
for w in WS:
  for o in sorted([o for o in D if o['w']==w],key=lambda o:o['t0']):
    pass
base={w:run(w,RULES['1x'],'HC')['pnl'] for w in WS}
print('| rule | fill | total | mean | worst | neg | matched | resid | d vs repl5x | windows changed vs repl5x |')
print('|---|---|---|---|---|---|---|---|---|---|')
for fm in ('HC','LIN'):
  ref={w:run(w,RULES['repl5x'],fm)['pnl'] for w in WS}
  for n in R2:
    rs,s=summ(n,fm)
    ch=[r['w'] for r in rs if abs(r['pnl']-ref[r['w']])>1e-6]
    print('| %s | %s | %+.4f | %+.4f | %+.4f | %d | %+.4f | %+.4f | %+.4f | %s |'%(n,fm,s['total'],s['mean'],s['worst'],s['n_neg'],s['matched'],s['resid'],s['total']-sum(ref.values()),','.join(ch) or '-'))
print()
print('| window | rule | fill | settled | matched | residual | UP q | DN q | cost |')
print('|---|---|---|---|---|---|---|---|---|')
for w in ('0725z','0740z'):
  for n in ('1x','repl5x(B)','open3x+repl5x','open5x+repl5x'):
    r=run(w,RULES[n],'HC')
    print('| %s | %s | HC | %+.4f | %+.4f | %+.4f | %.2f | %.2f | %.4f |'%(w,n,r['pnl'],r['matched'],r['resid'],r['up'],r['dn'],r['cost']))
print()
print('first legs (OPEN) per window: w side px tin edge filled1x')
for w in WS:
  os_=sorted([o for o in D if o['w']==w],key=lambda o:o['t0'])
  if os_:
    o=os_[0]; e=edge(o)
    print(w,o['side'],o['px'],round(o['tin']),None if e is None else round(e,3),round(sum(f[1] for f in o['fills']),2), 'QUAL' if (o['px']<=0.2 and 300-o['tin']>=150 and e is not None and e>=0.03) else '')
