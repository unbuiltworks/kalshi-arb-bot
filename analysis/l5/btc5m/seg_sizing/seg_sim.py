"""Segmented (per-class) sizing counterfactual on the live a6c3a24e BTC5m tapes (MODELLED, offline).
Decision-anchored rescale replay: the live controller's placed orders (side, price, time, cancel time) are kept;
only the quantity changes, by a per-class multiplier applied to the controller's base qty (opp_sizing fixed_qty,
or the placed qty in arm-A windows). Class is decided on the SIMULATED inventory at placement:
  COMPLETE  light side (sim unmatched > 0): qty = sim unmatched (the controller already sizes this way),
            optionally x comp_over when the lock margin >= comp_lock (over-completion -> new pair cluster)
  OPEN      no sim inventory
  EXT_HEDGE post-lock EXTEND whose immediate completion is executable now: px + other side's own bid <= 0.96 - hedge_gap
  EXT_DIR   any other EXTEND (pre-lock, or post-lock without an executable hedge)
Fill model (anchored): the part of a sim order up to what the live order actually filled fills when and as live
did (observed, credited 1.0). Size beyond the live order fills only after the live order was fully filled, at the
first later step with price-through on the 5 s STEP grid (own bid < px or own ask <= px; inv_mgmt/im_sim.py), credited
at PREC (1.0; 0.6 sensitivity). A live order that never filled never fills in the sim.
Live cancels are applied by id; one outstanding order (a new PLACE supersedes an older order with no logged
cancel; a superseded order still takes a live-observed fill, never a modelled one). Equal-risk caps for every variant: window worst-case loss <= WL_CAP and unmatched
notional (heavy-side unmatched qty x its avg cost + the new order) <= UM_CAP; qty cut in 0.01 steps.
Settlement at outcome inferred from final p_up. Fees 0 (maker). Not settled, not realized."""
import json,glob,os,sys,collections
S='/tmp/claude-0/s/528723647497/scratchpad/'
WL_CAP=0.50; UM_CAP=float(os.environ.get('UM_CAP','0.40'))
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
    for w,Dd in W.items():
      L=sorted(Dd.values(),key=lambda r:r['utc'])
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
OTH={'UP':'DOWN','DOWN':'UP'}
def held(inv,s):
  q=sum(x[1] for x in inv if x[0]==s); c=sum(x[1]*x[2] for x in inv if x[0]==s); return q,c
def pay(inv,out): return sum(q*((1.0 if s==out else 0.0)-p) for s,q,p in inv)
def floor_(inv,extra=()):
  I=list(inv)+list(extra); return min(pay(I,'UP'),pay(I,'DOWN'))
def fills(L):
  seen=set();F=[]
  for r in L:
    for f in r.get('fills') or []:
      k=f[3] if len(f)>3 else None
      if k in seen and k is not None: continue
      seen.add(k);F.append((f[0],float(f[1]),float(f[2])))
  return F
def run(L,out,mult,prec=1.0,hedge_gap=0.0,comp_over=1.0,comp_lock=1.0,trace=None,dir_floor_guard=None):
  inv=[];rest={};cap=0.0;fl=0.0;active=set()
  for r in L:
    t=r.get('t_in_window_s') or 0
    if t>=297: break
    lf={}
    for f in r.get('fills') or []: lf[f[3]]=lf.get(f[3],0.0)+float(f[1])
    for oid,o in list(rest.items()):
      s,px,q,c,ql,lfill=o
      if oid in lf:                      # live-observed fill: credited as observed (1.0)
        x=min(q,lf[oid]);lfill+=lf[oid]
        if x>0: inv.append((s,x,px))
        q-=x
        if trace is not None: trace.append((t,c,s,px,x,'live'))
        rest[oid]=(s,px,q,c,ql,lfill)
        if q<=1e-9: del rest[oid];active.discard(oid)
        continue
      if oid in active and lfill>=ql-1e-9 and through(r,s,px):   # extra size beyond the live order: price-through, at PREC
        inv.append((s,q*prec,px));del rest[oid];active.discard(oid)
        if trace is not None: trace.append((t,c,s,px,q*prec,'model'))
    cap=max(cap,sum(q*p for _,q,p in inv));fl=min(fl,floor_(inv))
    for oid in r.get('cancelled') or []:
      rest.pop(oid if isinstance(oid,str) else str(oid),None);active.discard(oid)
    tr=[o for o in ((r.get('opp_sizing') or {}).get('orders') or [])]
    for p in r.get('placed') or []:
      s,px,ql,oid=p[0],float(p[1]),float(p[2]),p[3]
      m=[o for o in tr if o.get('side')==s and abs(float(o.get('price') or -1)-px)<1e-9]
      q0=float(m[0]['fixed_qty']) if m and m[0].get('fixed_qty') else ql
      if m: tr.remove(m[0])
      active.clear()                     # one outstanding order: the new PLACE supersedes
      qs,cs=held(inv,s);qo,co=held(inv,OTH[s])
      rs=sum(rest[k][2] for k in active if rest[k][0]==s)
      unm=qo-(qs+rs)
      if unm>1e-9:
        c='COMPLETE';q=unm
        lock=1-co/qo-px
        if comp_over>1 and lock>=comp_lock-1e-9: q=unm*comp_over
      elif qs==0 and qo==0: c='OPEN';q=q0*mult['OPEN']
      else:
        locked=min(qs,qo)>0
        ob=own(r,OTH[s])
        if locked and ob and px+ob[0]<=0.96-hedge_gap+1e-9: c='EXT_HEDGE'
        elif locked: c='EXT_DIR_POST'
        else: c='EXT_DIR_PRE'
        q=q0*mult[c]
        if dir_floor_guard is not None and c.startswith('EXT_DIR'):
          # marginal payoff-vector gate: an enlarged directional add may not push the window floor (filled +
          # this order) below min(floor_before, -dir_floor_guard); never below 1x
          R0=[(rest[k][0],rest[k][2],rest[k][1]) for k in active]
          fb=floor_(inv,R0)
          qq=int(q*100+1e-6)/100
          while qq>q0+1e-9 and floor_(inv,R0+[(s,qq,px)])<min(fb,-dir_floor_guard)-1e-9: qq=round(qq-0.01,2)
          q=max(qq,q0)
      q=int(q*100+1e-6)/100
      # equal-risk caps (completions only grow matched; they are cut by the window-loss cap only)
      R=[(rest[k][0],rest[k][2],rest[k][1]) for k in active]
      while q>0:
        wl=-floor_(inv,R+[(s,q,px)])
        if wl>WL_CAP+1e-9: q=round(q-0.01,2);continue
        if c!='COMPLETE':
          I=inv+R+[(s,q,px)]
          hu,hc=held(I,s);lu,_=held(I,OTH[s])
          if hu>lu and (hu-lu)*(hc/hu)>UM_CAP+1e-9: q=round(q-0.01,2);continue
        break
      if q<=0: continue
      rest[oid]=(s,px,q,c,ql,0.0);active.add(oid)
  qu,cu=held(inv,'UP');qd,cd=held(inv,'DOWN')
  mt=min(qu,qd)
  matched=mt*(1-(cu/qu if qu else 0)-(cd/qd if qd else 0)) if mt>0 else 0.0
  tot=pay(inv,out)
  return dict(tot=tot,matched=matched,resid=tot-matched,floor=fl,cap=cap,final_floor=floor_(inv))
CL=('OPEN','EXT_DIR_PRE','EXT_HEDGE','EXT_DIR_POST')
def V(o,pre,hedge,post,**kw): return (dict(OPEN=o,EXT_DIR_PRE=pre,EXT_HEDGE=hedge,EXT_DIR_POST=post),kw)
VARIANTS={
 'A live 15x (3/3/15/15)':V(3,3,15,15),
 'B base1 open3 post5':V(3,1,5,5),
 'all 1x':V(1,1,1,1),
 'seg o3 pre1 hedge5 dir1':V(3,1,5,1),
 'seg o3 pre1 hedge5 dir1 gap.02':V(3,1,5,1,hedge_gap=0.02),
 'seg o3 pre1 hedge5 dir1 gap.04':V(3,1,5,1,hedge_gap=0.04),
 'seg o3 pre1 hedge15 dir1':V(3,1,15,1),
 'seg o3 pre1 hedge5 dir3':V(3,1,5,3),
 'seg o3 pre1 hedge3 dir1':V(3,1,3,1),
 'seg o1 pre1 hedge5 dir1':V(1,1,5,1),
 'seg o3 pre1 hedge5 dir1 cmp2x@.04':V(3,1,5,1,comp_over=2,comp_lock=0.04),
 'seg o3 pre1 hedge5 dir1 cmp3x@.08':V(3,1,5,1,comp_over=3,comp_lock=0.08),
 'seg o3 pre1 dir1 only cmp3x@.06':V(3,1,1,1,comp_over=3,comp_lock=0.06),
 'seg o3 pre1 hedge1 dir1 (=B w/o post)':V(3,1,1,1),
 'seg o3 pre1 hedge5 dir5 floorguard0':V(3,1,5,5,dir_floor_guard=0.0),
 'seg o3 pre1 hedge5 dir5 floorguard.05':V(3,1,5,5,dir_floor_guard=0.05),
}
def table(rows,title,prec):
  print('\n== %s prec %.1f (n=%d: %s)'%(title,prec,len(rows),' '.join(w[:4] for w,*_ in rows)))
  print('%-38s %8s %8s %8s %8s %8s %7s %3s  %-17s'%('variant','total','matched','resid','worstW','worstFl','maxCap','n','LOWO(min,max)'))
  for name,(m,kw) in VARIANTS.items():
    res=[run(L,o,m,prec=prec,**kw) for w,L,o,d in rows]
    tot=sum(x['tot'] for x in res);lo=[tot-x['tot'] for x in res]
    print('%-38s %+8.4f %+8.4f %+8.4f %+8.4f %+8.4f %7.4f %3d  (%+.4f,%+.4f) %s'%(name,tot,sum(x['matched'] for x in res),sum(x['resid'] for x in res),min(x['tot'] for x in res),min(x['floor'] for x in res),max(x['cap'] for x in res),len(res),min(lo),max(lo),' '.join('%s:%+.3f'%(w[:4],x['tot']) for (w,*_),x in zip(rows,res))))
if __name__=='__main__':
  dirs=sys.argv[1:] or ['fcvtape4']
  W=windows(dirs);rows=[]
  print('Parity: actual deduped fills at inferred outcome vs model replica of the live sizing')
  for w,(L,o,d) in sorted(W.items()):
    if not o: print(' %s no outcome, excluded'%w);continue
    act=pay(fills(L),o)
    live=(V(3,3,15,15)[0] if d=='fcvtape4' or w=='1605z' else V(1,1,5,5)[0]) if arm(w)=='B' else V(1,1,1,1)[0]
    b=run(L,o,live)
    print(' %s arm %s actual %+.4f model %+.4f'%(w,arm(w),act,b['tot']))
    rows.append((w,L,o,d))
  for pc in (1.0,0.6):
    table([x for x in rows if arm(x[0])=='B'],'arm-B windows',pc)
    table(rows,'all windows (arm A windows rescaled from 1x base)',pc)
