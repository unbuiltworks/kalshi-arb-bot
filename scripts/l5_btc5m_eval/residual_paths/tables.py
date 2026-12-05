"""Descriptive tables: marginal value of EXTENDING fills (marginal.values, FIFO) by path and by
placement-time state (price vs our last same-side fill, drop size, time since that fill, price, time)."""
import os,sys,pickle,collections
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import attrib as A, marginal as M
F=pickle.load(open(sys.argv[1],'rb'))
for x in F: x['path']=A.path(x)
V=M.values(F);M.state(F)
by=collections.defaultdict(list)
for k,x in enumerate(F): by[x['slug']].append(k)
for slug,ks in by.items():
    for k in ks:
        x=F[k];tp=x['t_place'] if x['t_place'] is not None else x['t']
        pr=[F[j] for j in ks if F[j]['t']<tp-1e-9 and F[j]['side']==x['side']]
        x['dt_last']=tp-pr[-1]['t'] if pr else None
def split(x):
    k=x['slug'][-16:]
    return 'E' if k<'2026-12-04-1405z' else ('O' if k<'2026-12-05-0320z' else ('F' if k<'2026-12-05-1500z' else 'AB'))
print('sum of marginal values %+.4f (= settled)'%sum(V.values()))
def tab(name,key):
    D=collections.defaultdict(lambda:collections.Counter())
    for k,x in enumerate(F):
        if not x['ext']: continue
        g=key(x)
        if g is None: continue
        d=D[g];d['n']+=1;d['q']+=x['q'];d['v']+=V.get(k,0);d[split(x)]+=V.get(k,0)
    print('== EXTENDING fills by',name)
    for g in sorted(D,key=str):
        d=D[g];print('  %-44s n%4d q%6.2f value %+.4f /ct %+.4f  [EARLY %+.4f OOS %+.4f FRESH %+.4f AB %+.4f]'%(str(g)[:44],d['n'],d['q'],d['v'],d['v']/d['q'],d['E'],d['O'],d['F'],d['AB']))
tab('path',lambda x:x['path'])
tab('price vs our last same-side fill',lambda x:'no prior fill on side' if x['last_same_p'] is None else ('BELOW last' if x['p']<x['last_same_p']-0.005 else 'at/above last'))
tab('path x below/at-above last',lambda x:None if x['last_same_p'] is None else (x['path'],'BELOW' if x['p']<x['last_same_p']-0.005 else 'at/above','heavy' if x['excess_before']>1e-9 else 'light/flat'))
def dbucket(x):
    if x['last_same_p'] is None: return None
    d=x['last_same_p']-x['p']
    for lo,lab in ((0.20,'5: >=20c below'),(0.10,'4: 10-20c below'),(0.05,'3: 5-10c below'),(0.025,'2: 2.5-5c below'),(0.005,'1: 0.5-2.5c below')):
        if d>=lo: return lab
    return '0: at/above'
tab('drop vs last same-side fill',dbucket)
tab('time since last same-side fill (BELOW only)',lambda x: None if x['last_same_p'] is None or x['p']>=x['last_same_p']-0.005 else ('a <15s' if x['dt_last']<15 else ('b 15-60s' if x['dt_last']<60 else 'c >=60s')))
tab('price bucket',lambda x:round(min(int(x['p']*5),4)/5,1))
tab('minute of window',lambda x:min(int(x['t']//60),4))
