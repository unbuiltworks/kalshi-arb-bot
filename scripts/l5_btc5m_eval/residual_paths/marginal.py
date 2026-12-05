"""Marginal value of every EXTENDING fill (FIFO pair matching): matched part earns the pair margin
(1 - p - p_completer); the unmatched part earns (won - p). Sums with completions' zero to the settled total.
State is measured at PLACEMENT time of the order (inventory from fills strictly before t_place)."""
import os,sys,pickle,collections,bisect
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import attrib as A
def values(F):
    by=collections.defaultdict(list)
    for k,x in enumerate(F): by[x['slug']].append(k)
    V={}
    for slug,ks in by.items():
        Q={'UP':[],'DOWN':[]}
        for k in ks:
            x=F[k];o='DOWN' if x['side']=='UP' else 'UP';q=x['q']
            while q>1e-9 and Q[o]:
                j,rem=Q[o][0];take=min(q,rem)
                V[j]=V.get(j,0)+take*(1-F[j]['p']-x['p']);Q[o][0][1]-=take;q-=take
                if Q[o][0][1]<=1e-9: Q[o].pop(0)
            if q>1e-9: Q[x['side']].append([k,q])
        for s in Q:
            for j,rem in Q[s]: V[j]=V.get(j,0)+rem*(F[j]['won']-F[j]['p'])
    return V
def state(F):
    """placement-time state for each fill: unmatched same-side qty and its avg cost, imbalance, side-mid trend."""
    by=collections.defaultdict(list)
    for k,x in enumerate(F): by[x['slug']].append(k)
    for slug,ks in by.items():
        for k in ks:
            x=F[k];tp=x['t_place'] if x['t_place'] is not None else x['t']
            prior=[F[j] for j in ks if F[j]['t']<tp-1e-9]
            qs=sum(y['q'] for y in prior if y['side']==x['side']);qo=sum(y['q'] for y in prior if y['side']!=x['side'])
            cs=sum(y['q']*y['p'] for y in prior if y['side']==x['side'])
            x['excess_before']=qs-qo;x['avg_same']=cs/qs if qs>0 else None
            x['n_same_before']=sum(1 for y in prior if y['side']==x['side'])
            ex=[y for y in prior if y['side']==x['side']]
            x['last_same_p']=ex[-1]['p'] if ex else None
