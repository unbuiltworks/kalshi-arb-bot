"""Residual (unmatched) lot attribution by cause, settled outcomes."""
from val import *
from decimal import Decimal as Dd
import collections
agg=collections.defaultdict(lambda:[0,Dd(0),Dd(0),0])
print('window            strat side  px   resq  t_left unm_before cause                 outcome  settled_usd')
for w,f in adds():
    if not f.get('resq'): continue
    if f['strat']=='S' and f['unm_before']==0: c='STRADDLE_OPEN_ORPHAN'
    elif f['unm_before']>0: c='ACC_EXTEND_WHILE_UNMATCHED'
    elif f['tl']<130: c='ACC_DIRECTIONAL_LATE(<130s)'
    else: c='ACC_DIRECTIONAL_MID'
    v=f['resq']*((1 if w['o']==f['side'] else 0)-f['px'])
    a=agg[c]; a[0]+=1; a[1]+=f['resq']; a[2]+=v; a[3]+=(w['o']==f['side'])
    print('%-17s %-5s %-5s %.2f %.2f %6d %+.2f      %-27s %-5s %+.4f'%(w['m'][-16:],f['strat'],f['side'],f['px'],f['resq'],f['tl'],f['unm_before'],c,'WIN' if w['o']==f['side'] else 'LOSE',v))
print()
print('cause                        lots  qty   settled_usd  wins')
for c,(n,q,v,wn) in sorted(agg.items(),key=lambda x:x[1][2]):
    print('%-28s %4d %5.2f  %+.4f  %d'%(c,n,q,v,wn))
print('total residual', sum(a[2] for a in agg.values()), 'windows', len(W2), 'net', sum(w['net'] for w in W2))
