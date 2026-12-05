"""Sequential subset replay of marginal-acquisition rules with equal-volume random controls.
Fills are actual and are only dropped or truncated, never added or repriced.
State (inventory, our last fill price per side) is the REPLAYED state, so a rule sees what the
controller would have seen. An original COMPLETION fill is truncated to the replayed deficit (the controller
sizes completions to the residual); its excess is dropped. An EXTENDING part is offered to the rule.
Lock-preserve (R2 / lock-and-grow, M) can be composed: when the replayed floor >= M, an extending part
is truncated so the floor never falls below its current value."""
import os,sys,collections,random
DROPS=[]   # (fill, dropped extending qty) of the last rule runs, for attribution
KEPT=[]    # (fill index, kept qty) of the LAST run, in order
def mp(inv):
    c=inv['UP'][1]+inv['DOWN'][1];return min(inv['UP'][0]-c,inv['DOWN'][0]-c)
def run(fills,rule=None,lock_m=None,forced_drop=None):
    """fills: list of dicts (side,q,p,cmp,...). rule(state,x)->bool keep extending part.
    forced_drop: {index: qty} for random controls (applied to extending parts only).
    Returns (inv, kept list of (side,q,p), dropped_ext_qty, ext_candidates list of (i,qty))."""
    KEPT.clear()
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};last={'UP':None,'DOWN':None};last_t={'UP':None,'DOWN':None};kept=[];dropped=0.0;cand=[]
    for i,x in enumerate(fills):
        s=x['side'];o='DOWN' if s=='UP' else 'UP';q=x['q'];p=x['p']
        if x.get('sell'):
            #: counterfactual SELL of excess (never below the other side's quantity); p = proceeds per contract
            q=min(q,round(inv[s][0]-inv[o][0],6))
            if q>1e-9: inv[s][0]-=q;inv[s][1]-=q*p;KEPT.append((i,-q))
            continue
        deficit=max(0.0,inv[o][0]-inv[s][0])
        if x['cmp']:
            #: an original completion is sized to the residual: it shrinks by exactly as much as the
            #: replayed deficit is smaller than the original one (identity replay is exact)
            d0=max(0.0,-x['imb_before'] if s=='UP' else x['imb_before'])
            q2=max(0.0,round(q-max(0.0,d0-deficit),6))
            if q-q2>1e-9: DROPS.append((x,q-q2,'CMP'))
            q=q2;comp=q;extq=0.0
        else:
            comp=min(q,deficit);extq=round(q-comp,6)
        st=dict(inv=inv,last=last,last_t=last_t,t=x['t'],side=s,p=p)
        keep_ext=extq
        if extq>1e-9:
            cand.append((i,extq))
            #: a rule and forced drops compose (rule first): used by the INCREMENT controls, which
            #: drop at random on top of a base rule. Either alone behaves exactly as before.
            if rule is not None and not rule(st,x): keep_ext=0.0
            if forced_drop is not None: keep_ext=max(0.0,keep_ext-forced_drop.get(i,0.0))
            if lock_m is not None and keep_ext>1e-9:
                t2={a:b[:] for a,b in inv.items()};t2[s][0]+=comp;t2[s][1]+=comp*p
                cur=mp(t2)
                if inv['UP'][0]+inv['DOWN'][0]>0 and cur>=lock_m-1e-12:
                    ok=0.0
                    for n in range(int(round(keep_ext*100)),0,-1):
                        qq=n/100;t3={a:b[:] for a,b in t2.items()};t3[s][0]+=qq;t3[s][1]+=qq*p
                        if mp(t3)>=cur-1e-12: ok=qq;break
                    keep_ext=ok
            dropped+=extq-keep_ext
            if extq-keep_ext>1e-9: DROPS.append((x,extq-keep_ext,'EXT'))
        take=comp+keep_ext
        if take>1e-9:
            inv[s][0]+=take;inv[s][1]+=take*p;kept.append((s,take,p));KEPT.append((i,take));last[s]=p;last_t[s]=x['t']
    return inv,kept,dropped,cand
def settle(inv,up): c=inv['UP'][1]+inv['DOWN'][1];return (inv['UP'][0] if up else inv['DOWN'][0])-c
def split_matched(kept,up):
    """FIFO matched pair P&L and residual P&L of a kept fill list."""
    Q={'UP':[],'DOWN':[]};m=0.0
    for s,q,p in kept:
        o='DOWN' if s=='UP' else 'UP'
        while q>1e-9 and Q[o]:
            take=min(q,Q[o][0][0]);m+=take*(1-p-Q[o][0][1]);Q[o][0][0]-=take;q-=take
            if Q[o][0][0]<=1e-9: Q[o].pop(0)
        if q>1e-9: Q[s].append([q,p])
    r=sum(q*((1 if (s=='UP')==up else 0)-p) for s in Q for q,p in Q[s])
    return m,r
def random_drop(cand,total,rng):
    """drop `total` contracts (0.01 grid) uniformly at random among extending candidates."""
    units=[i for i,q in cand for _ in range(int(round(q*100)))]
    k=int(round(total*100));pick=rng.sample(units,min(k,len(units)))
    d=collections.Counter(pick);return {i:n/100 for i,n in d.items()}
