"""Replacement-opening simulator on recorder trade tape (px = UP price; bid/ask_at_trade = UP book).
Fill model: resting UP bid b fills on a later UP trade px<b (strict) or px<=b (optimistic);
resting DOWN bid d == UP offer 1-d, fills on UP trade px>1-d (strict) or >=1-d (optimistic).
Queue position unknown -> strict is the lower bound, optimistic the upper. Size 1 share (per-share economics)."""
import json,sys,math,datetime as dt
CAP=0.96; TICK=0.01
def t0(w,day='2026-12-08'): return dt.datetime.fromisoformat(f"{day}T{w[:2]}:{w[2:4]}:00+00:00").timestamp()
def settle(T,T0):
    last=[r for r in T if r[0]<=T0+300]
    if not last or last[-1][0]<T0+270: return None
    p=last[-1][1]; return 1 if p>=0.85 else 0 if p<=0.15 else None
def book(T,t):
    b=None
    for r in T:
        if r[0]>t: break
        if not math.isnan(r[4]) and not math.isnan(r[5]): b=(r[4],r[5])
    return b
def fills(T,side,px,ta,tb,strict):
    for r in T:
        if r[0]<=ta: continue
        if r[0]>tb: return None
        if side=='UP' and (r[1]<px if strict else r[1]<=px): return r[0]
        if side=='DOWN' and (r[1]>1-px+1e-9 if strict else r[1]>=1-px-1e-9): return r[0]
    return None
def sidemid(T,t,side):
    b=book(T,t);
    if not b: return None
    m=(b[0]+b[1])/2; return m if side=='UP' else 1-m
def run(T,T0,pol,strict,t_dec=10,open_ttl=60,comp_stop=285):
    """pol: dict(sel='fav'|'dog'|'any', minp, maxp, k ticks behind bid)"""
    y=settle(T,T0)
    if y is None: return None
    b=book(T,T0+t_dec)
    if not b: return dict(y=y,act='NOBOOK')
    bu,au=b; bd,ad=round(1-au,2),round(1-bu,2)
    mid=(bu+au)/2
    cand={'UP':bu,'DOWN':bd}
    if pol['sel']=='fav': side='UP' if mid>=0.5 else 'DOWN'
    elif pol['sel']=='dog': side='DOWN' if mid>=0.5 else 'UP'
    else: side=pol['sel']
    p1=round(cand[side]-pol.get('k',0)*TICK,2)
    if p1<pol.get('minp',0) or p1>pol.get('maxp',1): return dict(y=y,act='SKIP',side=side,p1=p1)
    tf=fills(T,side,p1,T0+t_dec,T0+t_dec+open_ttl,strict)
    if tf is None: return dict(y=y,act='NOFILL',side=side,p1=p1)
    o='DOWN' if side=='UP' else 'UP'; p2=round(CAP-p1,2)
    tc=fills(T,o,p2,tf,T0+comp_stop,strict)
    win=(y==1)==(side=='UP')
    mk={h:(lambda m:(m-p1) if m is not None else None)(sidemid(T,tf+h,side)) for h in (5,20,60)}
    if tc is not None: return dict(y=y,act='PAIR',side=side,p1=p1,p2=p2,net=round(1-p1-p2,4),mk=mk,win=win)
    return dict(y=y,act='STRAND',side=side,p1=p1,net=round((1 if win else 0)-p1,4),mk=mk,win=win)
POLS={'fav_join':dict(sel='fav'),'dog_join':dict(sel='dog'),'up_join':dict(sel='UP'),
 'fav_k1':dict(sel='fav',k=1),'fav_k2':dict(sel='fav',k=2),'fav_k3':dict(sel='fav',k=3),
 'dog_k1':dict(sel='dog',k=1),'dog_k2':dict(sel='dog',k=2),'dog_k3':dict(sel='dog',k=3),
 'fav_join_le0.70':dict(sel='fav',maxp=0.70),'fav_k1_le0.70':dict(sel='fav',k=1,maxp=0.70),
 'floor0.40_any(fav)':dict(sel='fav',minp=0.40)}
def summ(tapes,ws,pol,strict,**kw):
    R=[r for w in ws if (r:=run(tapes[w],t0(w),pol,strict,**kw))]
    n=len(R); P=[r for r in R if r['act']=='PAIR']; S=[r for r in R if r['act']=='STRAND']
    net=sum(r['net'] for r in P+S); cost=sum(r['p1']+(r['p2'] if r['act']=='PAIR' else 0) for r in P+S)
    f=len(P)+len(S)
    pc=len(P)/f if f else float('nan')
    margin=sum(r['net'] for r in P)/len(P) if P else 0; res=sum(r['net'] for r in S)/len(S) if S else 0
    mk={h:[r['mk'][h] for r in P+S if r['mk'][h] is not None] for h in (5,20,60)}
    avg=lambda a: sum(a)/len(a) if a else float('nan')
    return dict(n=n,filled=f,pairs=len(P),strands=len(S),pcomp=round(pc,3),net_per_window=round(net/n,4) if n else None,
      net=round(net,4),per_dollar=round(net/cost,4) if cost else None,pair_margin=round(margin,4),strand_ev=round(res,4),
      ev_cond_fill=round(pc*margin+(1-pc)*res,4) if f else None,mk5=round(avg(mk[5]),4),mk20=round(avg(mk[20]),4),mk60=round(avg(mk[60]),4))
if __name__=='__main__':
    tapes=json.load(open(sys.argv[1])); ws=sorted(w for w in tapes if settle(tapes[w],t0(w)) is not None)
    if len(sys.argv)>2: ws=[w for w in ws if sys.argv[2]<=w<=sys.argv[3]]
    print('windows',len(ws),ws[0],ws[-1])
    for name,pol in POLS.items():
        for st in (True,False):
            print('%-20s %s'%(name,'strict' if st else 'optim'),summ(tapes,ws,pol,st))
