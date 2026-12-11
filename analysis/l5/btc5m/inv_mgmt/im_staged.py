"""Staged accumulation vs actual enlarged adds (MODELLED, offline, pass 3).
Episodes: every window whose enlarged EXTEND (ENLARGED_POST_LOCK* = 15x, or ENLARGED_BASE EXTEND = 9x pre-lock)
filled. Episode qty Q / VWAP P = all same-side enlarged-extend fills from the first one on (deduped by fill id).
Pre-episode inventory = actual fills before it. Fill model as im_sim.py: price-through on the 5 s STEP grid
(own bid < px or own ask <= px), credited at PREC (1.0; 0.6 sensitivity). Completion re-quoted each step at
min(0.96 - avg heavy cost, own bid). One order at a time. Adds rest at the add side's own bid when it is
<= P + 0.05, cancelled after 15 s unfilled; no add after t=240 s. Total add qty capped at Q (same dollar cap
as the real add). Settlement at outcome inferred from final p_up (>0.9 / <0.1, t>255 s). Fees 0 (maker).
Release rules for stage j>1 (stage 1 = Q/k at once, like the real add):
  P  progress : previous clips fully matched (unmatched add qty <= 1e-9)
  E  economics: p_side(now) - own_bid(now) > 0 and > the same edge at the previous stage's fill
  C  capacity : unmatched notional after the clip <= cfrac * Q * P (cfrac 0.67)
Rerun: python3 im_staged.py [tape dirs...]  (default fcvtape2, fcvtape3, fcvtape4; later dirs override a window)."""
import json,sys,glob,os,collections
S='/tmp/claude-0/s/528723647497/scratchpad/'
def load(d):
  R=[]
  for f in sorted(glob.glob(S+d+'/*.json')):
    x=json.load(open(f))
    if isinstance(x,dict):
      for e in x.get('deploy') or []:
        m=e.get('message','')
        if m.startswith('L5_BTC5M_STEP '):
          try: R.append(json.loads(m[14:]))
          except Exception: pass
    elif isinstance(x,list) and os.path.basename(f)=='steps.json': R+=x
  return R
def windows(dirs):
  out={}
  for d in dirs:
    W=collections.defaultdict(dict)
    for r in load(d): W[r['market'][-5:]][(r.get('step_seq'),r['utc'])]=r
    for w,D in W.items():
      L=sorted(D.values(),key=lambda r:r['utc'])
      ps=[float(r['p_up']) for r in L if r.get('p_up') is not None and (r.get('t_in_window_s') or 0)>255]
      o=None if not ps else ('UP' if ps[-1]>0.9 else 'DOWN' if ps[-1]<0.1 else None)
      out[w]=(L,o,d)
  return out
def arm(w):
  h,m=int(w[:2]),int(w[2:4]); return 'B' if (h*12+m//5)%2 else 'A'
def own(r,side):
  b,a=r.get('bid'),r.get('ask')
  if b is None or a is None: return None
  b,a=float(b),float(a)
  return (b,a) if side=='UP' else (round(1-a,4),round(1-b,4))
def through(r,side,px):
  b=own(r,side); return b is not None and (b[0]<px-1e-9 or b[1]<=px+1e-9)
def fills(L):
  seen=set();F=[]
  for i,r in enumerate(L):
    for f in r.get('fills') or []:
      key=f[3] if len(f)>3 else (i,tuple(f))
      if key in seen: continue
      seen.add(key);F.append((f[0],float(f[1]),float(f[2]),r.get('t_in_window_s') or 0,i))
  return F
def episode(L):
  big=[]
  for r in L:
    for o in (r.get('opp_sizing') or {}).get('orders') or []:
      if 'ENLARGED' in str(o.get('why')) and o.get('kind')=='EXTEND':
        big.append((o.get('side') or (r.get('placed') or [[None]])[0][0],float(o.get('price') or o.get('px')),r.get('t_in_window_s') or 0,'POST' if 'POST_LOCK' in o['why'] else 'PRE'))
  E=[];pre=[];first=None;kinds=set()
  for s,q,p,t,i in fills(L):
    m=[b for b in big if (b[0] in (s,None)) and abs(b[1]-p)<1e-9 and t>=b[2]]
    if m and (first is None or s==E[0][0]):
      if first is None: first=i
      E.append((s,q,p,t,i));kinds.add(m[0][3])
    elif first is None: pre.append((s,q,p))
  return E,pre,first,'/'.join(sorted(kinds))
def pay(inv,out): return sum(q*((1.0 if s==out else 0.0)-p) for s,q,p in inv)
def floor(inv): return min(pay(inv,'UP'),pay(inv,'DOWN'))
def avg(inv,s):
  q=sum(x[1] for x in inv if x[0]==s); c=sum(x[1]*x[2] for x in inv if x[0]==s); return q,(c/q if q else 0)
def pside(r,s):
  p=r.get('p_up')
  if p is None: return None
  p=float(p); return p if s=='UP' else 1-p
def run(L,out,pre,E,i0,k=1,rule='P',prec=1.0,cfrac=0.67,tmax_add=240,slip=0.05,add_ttl=15):
  S_=E[0][0];O='DOWN' if S_=='UP' else 'UP'
  Q=sum(e[1] for e in E);P=sum(e[1]*e[2] for e in E)/Q;clip=Q/k
  inv=list(pre)+[(S_,clip*1.0,P)];added=clip
  pre_unm=avg(pre,S_)[0]-avg(pre,O)[0]
  r0=L[i0];ps=pside(r0,S_);edge_prev=(ps-P) if ps is not None else None
  cap=sum(q*p for _,q,p in inv);fl=floor(inv)
  pend=None;ptype=None;t_add=0
  for i in range(i0+1,len(L)):
    r=L[i];t=r.get('t_in_window_s') or 0
    if t>=297: break
    qh,ah=avg(inv,S_);ql,_=avg(inv,O);U=qh-ql
    # fills of the order resting since the previous step
    if pend is not None:
      if ptype=='C' and through(r,O,pend):
        inv.append((O,U*prec,pend))
        if prec<1: inv.append((S_,-U*(1-prec),ah))
        pend=None
      elif ptype=='A' and through(r,S_,pend):
        inv.append((S_,clip*prec,pend));added+=clip
        ps=pside(r,S_);edge_prev=(ps-pend) if ps is not None else edge_prev
        cap=max(cap,sum(q*p for _,q,p in inv));fl=min(fl,floor(inv));pend=None
      elif ptype=='A' and t-t_add>=add_ttl: pend=None
      elif ptype=='A': continue
    qh,ah=avg(inv,S_);ql,_=avg(inv,O);U=qh-ql
    # release decision (one order at a time: a release cancels the resting completion)
    if added<Q-1e-9 and t<=tmax_add:
      b=own(r,S_);ok=False
      if b and 0.05<=b[0]<=P+slip:
        ps=pside(r,S_);edge=(ps-b[0]) if ps is not None else None
        uadd=max(U-pre_unm,0.0)
        cP=uadd<=1e-9
        cE=edge is not None and edge>0 and (edge_prev is None or edge>edge_prev)
        cC=(uadd+clip)*b[0]<=cfrac*Q*P+1e-12
        ok=False if rule=='False' else eval(rule.replace('P','cP').replace('E','cE').replace('C','cC').replace('&',' and ').replace('|',' or '))
      if ok:
        pend=b[0];ptype='A';t_add=t;continue
    if U>1e-9:
      ceil=0.96-ah;b=own(r,O)
      if b and ceil>=0.01:
        pend=round(min(ceil,b[0]),2) if b[0]<=ceil else round(int(ceil*100)/100,2);ptype='C'
      else: pend=None
    else: pend=None
  return pay(inv,out),floor(inv),fl,cap
def table(rows,V,title):
  print('\n== %s  (n=%d: %s)'%(title,len(rows),' '.join(w for w,*_ in rows)))
  print('%-26s %8s %8s %8s %8s %8s %8s %3s  %-17s per-window'%('variant','total','matched','resid','worstW','worstFl','maxCap','n','LOWO(min,max)'))
  for name,kw in V.items():
    res=[run(L,o,pre,E,i0,**kw) for w,L,o,pre,E,i0,_ in rows]
    split=[msplit(L,o,pre,E,i0,kw) for w,L,o,pre,E,i0,_ in rows]
    tot=sum(r[0] for r in res);lo=[tot-r[0] for r in res]
    print('%-26s %+8.4f %+8.4f %+8.4f %+8.4f %+8.4f %8.4f %3d  (%+.4f,%+.4f) %s'%(name,tot,sum(m for m,_ in split),sum(x for _,x in split),min(r[0] for r in res),min(r[2] for r in res),max(r[3] for r in res),len(res),min(lo),max(lo),' '.join('%s:%+.3f'%(w[0][:4],r[0]) for w,r in zip(rows,res))))
def msplit(L,o,pre,E,i0,kw):
  # matched = min(qUP,qDOWN)*(1 - avgUP - avgDOWN); residual = rest
  tot=run(L,o,pre,E,i0,**kw)[0]
  inv=_last_inv(L,o,pre,E,i0,kw)
  qu,au=avg(inv,'UP');qd,ad=avg(inv,'DOWN');m=min(qu,qd)*(1-au-ad)
  return m,tot-m
def _last_inv(L,o,pre,E,i0,kw):
  global pay
  box={}
  orig=pay
  def cap_pay(inv,out):
    box['inv']=list(inv);return orig(inv,out)
  pay=cap_pay
  try: run(L,o,pre,E,i0,**kw)
  finally: pay=orig
  return box['inv']
if __name__=='__main__':
  dirs=sys.argv[1:] or ['fcvtape2','fcvtape3','fcvtape4']
  W=windows(dirs);rows=[];print('Parity: actual deduped fills settled at inferred outcome vs model baseline (k=1)')
  for w,(L,o,d) in sorted(W.items()):
    E,pre,i0,kind=episode(L)
    act=pay([(s,q,p) for s,q,p,_,_ in fills(L)],o) if o else None
    if E: print(' %s arm %s %s %-9s outcome %-4s Q %.2f P %.3f actual %s'%(w,arm(w),d,kind,o,sum(e[1] for e in E),sum(e[1]*e[2] for e in E)/sum(e[1] for e in E),'%+.4f'%act if act is not None else 'n/a'),end='')
    if E and o:
      b=run(L,o,pre,E,i0);print('  model base %+.4f  diff %+.4f'%(b[0],b[0]-act));rows.append((w,L,o,pre,E,i0,d))
    elif E: print('  (no outcome, excluded)')
  V={'base k=1':{}}
  for pc in (1.0,0.6):
    sfx='' if pc==1 else ' p.6'
    if pc!=1: V['base k=1'+sfx]=dict(prec=pc)
    for k in (2,3,5):
      for rule in ('P','E','C','P|E','P|C','E&C','P|(E&C)','P|E|C'):
        V['k=%d %s%s'%(k,rule,sfx)]=dict(k=k,rule=rule,prec=pc)
  V['size-only Q/3 (no stage 2+)']=dict(k=3,rule='False')
  V['size-only Q/5']=dict(k=5,rule='False')
  V['no add (k=1e6)']=dict(k=10**6,rule='False')
  new=[x for x in rows if x[6]=='fcvtape4']
  table(new,V,'a6c3a24e arm-B windows (fcvtape4)')
  table(rows,V,'expanded: + 72f1a2a8 5x / earlier a6c3a24e windows')
