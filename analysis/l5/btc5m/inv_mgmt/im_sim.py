"""Post-acquisition inventory management counterfactuals (MODELLED, offline).
Episode = all ENLARGED_POST_LOCK* extend fills of a window (aggregated, VWAP, first fill time).
Pre-episode inventory = actual STEP fills before the first enlarged fill.
Fill model (price-through, not touch): a resting maker BUY at px on side S fills at the
first later step where S's own bid < px or S's own ask <= px (5 s STEP grid); fill
credited at PREC (default 1.0; 0.6 sensitivity) as expected qty. Completion is re-quoted
every step at min(ceiling, own bid) with ceiling = 0.96 - avg cost of the heavy side
(as DACC_PAIR_CEILING). Settlement at outcome inferred from final p_up. Fees 0 (maker)."""
import json,sys,collections,datetime as dt
ts=lambda s:dt.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
S='/tmp/claude-0/s/528723647497/scratchpad/'
TAPES=['fcvtape/steps.json','fcvtape2/steps.json','fcvtape3/steps.json']
def own(r,side):
  b,a=r.get('bid'),r.get('ask')
  if b is None or a is None: return None
  b,a=float(b),float(a)
  return (b,a) if side=='UP' else (round(1-a,4),round(1-b,4))
def windows():
  W=collections.defaultdict(list)
  for f in TAPES:
    for r in json.load(open(S+f)): W[r['market'][-5:]].append(r)
  out={}
  for w,L in W.items():
    L.sort(key=lambda r:r['utc'])
    ps=[float(r['p_up']) for r in L if r.get('p_up') is not None and (r.get('t_in_window_s') or 0)>255]
    o=None if not ps else ('UP' if ps[-1]>0.9 else 'DOWN' if ps[-1]<0.1 else None)
    out[w]=(L,o)
  return out
def enlarged_fills(L):
  big={}
  for r in L:
    for o in (r.get('opp_sizing') or {}).get('orders') or []:
      if 'POST_LOCK' in str(o.get('why')): big.setdefault((o.get('side'),str(o.get('px') or o.get('price'))),r.get('t_in_window_s') or 0)
  E=[];pre=[]
  first=None
  for i,r in enumerate(L):
    for s,q,p,_ in r.get('fills') or []:
      key=(s,'%.2f'%float(p))
      t=r.get('t_in_window_s') or 0
      isbig=any(k[0]==s and abs(float(k[1])-float(p))<1e-9 and t>=t0 for k,t0 in big.items())
      if isbig and (first is None or s==E[0][0]):
        if first is None: first=i
        E.append((s,float(q),float(p),t,i))
      elif first is None: pre.append((s,float(q),float(p)))
  return E,pre,first
def pay(inv,out):
  return sum(q*((1.0 if s==out else 0.0)-p) for s,q,p in inv)
def floor(inv):
  return min(pay(inv,'UP'),pay(inv,'DOWN'))
def avg(inv,s):
  q=sum(x[1] for x in inv if x[0]==s); c=sum(x[1]*x[2] for x in inv if x[0]==s)
  return q,(c/q if q else 0)
def through(r,side,px):
  b=own(r,side)
  return b is not None and (b[0]<px-1e-9 or b[1]<=px+1e-9)
def run(L,out,pre,E,i0,k,prec=1.0,tmax_add=240,slip=0.05,off=lambda t:0.0,tstop=297,protect=None,release_px=False):
  """k stages; stage j>1 placed after stage j-1 is matched (or, release_px, when the cheap side's own bid
  is back at/below the stage-1 price). protect=a: clip cut so floor(pre + clip unmatched) >= -a*max(floor(pre),0)... i.e.
  the add may risk at most a x the locked floor of the pre-episode inventory."""
  S_=E[0][0];O='DOWN' if S_=='UP' else 'UP'
  Q=sum(e[1] for e in E);P=sum(e[1]*e[2] for e in E)/Q
  clip=Q/k
  if protect is not None:
    lf=max(floor(pre),0.0); clip=min(clip,(protect*lf)/P if P>0 else clip)
    if clip<0.01: clip=0.0
  inv=list(pre);inv.append((S_,clip,P))
  stages=1;cap=max(0,sum(q*p for _,q,p in inv));fl=floor(inv)
  i=i0+1;state='COMPLETE';pend=None;t_add=-1e9
  while i<len(L):
    r=L[i];t=r.get('t_in_window_s') or 0
    if t>=297: break
    if state=='COMPLETE':
      qh,ah=avg(inv,S_);ql,al=avg(inv,O)
      U=qh-ql
      if U<=1e-9:
        state='ADD';i+=1;continue
      ceil=0.96-ah-off(t)
      if t>=tstop: break
      b=own(r,O)
      if release_px and stages<k and t<=tmax_add and own(r,S_) and own(r,S_)[0]<=P-1e-9 and pend is not None:
        pend=own(r,S_)[0];state='ADDREST';t_add=t;i+=1;continue
      if pend is not None and through(r,O,pend):
        inv.append((O,U*prec,pend))
        if prec<1: inv.append((S_,-U*(1-prec),ah))
        state='ADD';pend=None
      elif b and ceil>=0.01:
        pend=round(min(ceil,b[0]),2) if b[0]<=ceil else round(int(ceil*100)/100,2)
    elif state=='ADD':
      if stages>=k or t>tmax_add: break
      b=own(r,S_)
      if b and b[0]<=P+slip and b[0]>=0.05:
        pend=b[0];state='ADDREST'
    elif state=='ADDREST':
      if through(r,S_,pend):
        inv.append((S_,clip*prec,pend));stages+=1;state='COMPLETE';pend=None
        cap=max(cap,sum(q*p for _,q,p in inv));fl=min(fl,floor(inv))
      elif t>tmax_add: break
      elif release_px and t-t_add>=15: state='COMPLETE';pend=None
    i+=1
  return pay(inv,out),floor(inv),fl,cap,stages
if __name__=='__main__':
  W=windows();rows=[]
  for w,(L,o) in sorted(W.items()):
    E,pre,i0=enlarged_fills(L)
    if E and o: rows.append((w,L,o,pre,E,i0))
  V={'base k=1':{}, 'k=2':dict(k=2),'k=3':dict(k=3),'k=5':dict(k=5),
     'k=1 prec.6':dict(prec=0.6),'k=3 prec.6':dict(k=3,prec=0.6),'k=5 prec.6':dict(k=5,prec=0.6),
     'cmp -1tick':dict(off=lambda t:0.01),'cmp -3tick':dict(off=lambda t:0.03),
     'cmp -3tick until t200':dict(off=lambda t:0.03 if t<200 else 0.0),
     'cmp stop t250 (hold residual)':dict(tstop=250),
     'no post-lock add (k=inf)':dict(k=10**6),
     'protect a=1 (risk<=locked)':dict(protect=1),'protect a=3':dict(protect=3),'protect a=10':dict(protect=10),
     'k=3 release on progress|price':dict(k=3,release_px=True),'k=5 release on progress|price':dict(k=5,release_px=True)}
  print('%-30s %8s %8s %8s %8s %6s  LOWO(min,max)'%('variant','total','worstW','worstFl','maxCap','n'))
  for name,kw in V.items():
    kw=dict(kw);k=kw.pop('k',1)
    res=[run(L,o,pre,E,i0,k,**kw) for w,L,o,pre,E,i0 in rows]
    tot=sum(r[0] for r in res);lo=[tot-r[0] for r in res]
    print('%-30s %+8.4f %+8.4f %+8.4f %8.4f %6d  (%+.4f,%+.4f) per-w %s'%(name,tot,min(r[0] for r in res),min(r[2] for r in res),max(r[3] for r in res),len(res),min(lo),max(lo),' '.join('%s:%+.3f'%(w[0],r[0]) for w,r in zip(rows,res))))
  print('\nQ3 marginal EV of the post-lock add (p_up at first enlarged fill) vs modelled realized marginal (base - no-add)')
  for w,L,o,pre,E,i0 in rows:
    p=L[i0].get('p_up');p=float(p) if p is not None else None
    S_=E[0][0];Q=sum(e[1] for e in E);P=sum(e[1]*e[2] for e in E)/Q
    ps=(p if S_=='UP' else 1-p) if p is not None else None
    m=run(L,o,pre,E,i0,1)[0]-run(L,o,pre,E,i0,10**6)[0]
    print(' %s side %s Q %.2f px %.3f p_side %s ex-ante EV(add alone) %s  realized marginal %+.4f'%(w,S_,Q,P,'%.3f'%ps if ps else None,'%+.4f'%(Q*(ps-P)) if ps else None,m))
