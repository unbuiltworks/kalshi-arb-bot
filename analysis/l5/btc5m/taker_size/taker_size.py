"""Selective-taker size/fee decomposition for BTC5m (OFFLINE, MODELLED, conditional; no live meaning,
no code reachable live; no taker authorization exists).
Question: is selective-taker acquisition negative at the core, or does per-order minimum fee rounding
destroy an otherwise positive edge? Sizes $0.10,0.50,1,2,5,10.
Data: STEP tapes fcvtape2/3/4 via ../side_selection/side_sel.py (outcome inferred from final p_up >0.9/<0.1).
Fee: coef*q*p*(1-p) rounded UP to the cent per order (l5_btc5m_execution.fees_paid); coef 0.11 (code floor,
live quoted) and 0.095 (schedule Tier-1). Rebates/rewards: 0 (none verified as credited in repo evidence).
Slippage: STEP records carry top-of-book only (depth_at_decision ask/ask_shares; no deeper levels). Quantity
beyond top-of-book shares is priced at ask+1 tick (base) and ask+5 ticks (stress bound).
Decision inputs only: p_up (fair value), p_age_s, own bid/ask, t_in_window_s, top shares.
Rerun: python3 taker_size.py"""
import sys,math,random,collections,os
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','side_selection'))
import side_sel as S
from side_sel import own,pmod,T,OTH
SIZES=(0.10,0.50,1,2,5,10);COEFS=(0.11,0.095)
def fee(q,p,c): return math.ceil(c*q*p*(1-p)*100-1e-9)/100.0
def rawfee(q,p,c): return c*q*p*(1-p)
def topsh(r,side):
  d=r.get('depth_at_decision') or {}
  k='ask_shares' if side=='UP' else 'bid_shares'   # DOWN ask = 1-UP bid
  try: return float(d.get(k))
  except Exception: return None
def fill(r,side,usd,stress):
  b=own(r,side); a=b[1]; sh=topsh(r,side)
  q=usd/a
  if sh is None or q<=sh: return q,a,0.0
  q2=(usd-sh*a)/(a+0.01*stress); return sh+q2,usd/(sh+q2),1.0
def ok(r):
  return r.get('p_up') is not None and own(r,'UP') is not None and r.get('p_age_s') is not None
def W_():
  W=S.windows(['fcvtape2','fcvtape3','fcvtape4'])
  out=[(min(x['utc'] for x in L),w,L,o) for w,(L,o,d) in W.items() if o]
  return sorted(out)
def calib(W):
  bf=bm=n=0;rel=collections.defaultdict(lambda:[0,0,0])
  for _,w,L,o in W:
    y=1.0 if o=='UP' else 0.0
    for r in L:
      if not ok(r) or not 15<=T(r)<=240 or float(r['p_age_s'])>10: continue
      p=float(r['p_up']);b,a=own(r,'UP');m=(b+a)/2
      bf+=(p-y)**2;bm+=(m-y)**2;n+=1;k=min(int(p*5),4);rel[k][0]+=p;rel[k][1]+=y;rel[k][2]+=1
  print('== Calibration (steps t 15..240 s, p_age<=10 s; outcome inferred; n=%d steps, %d windows, steps correlated)'%(n,len(W)))
  print('Brier fair value p_up %.4f | Brier UP mid %.4f | diff (fv-mid) %+.4f'%(bf/n,bm/n,(bf-bm)/n))
  for k in sorted(rel): s=rel[k];print('  p_up bin %.1f-%.1f: mean p %.3f realized %.3f n %d'%(k/5,(k+1)/5,s[0]/s[2],s[1]/s[2],s[2]))
  # per-window Brier diff for bootstrap
  d=[]
  for _,w,L,o in W:
    y=1.0 if o=='UP' else 0.0;x=[(float(r['p_up'])-y)**2-((sum(own(r,'UP'))/2)-y)**2 for r in L if ok(r) and 15<=T(r)<=240 and float(r['p_age_s'])<=10]
    if x: d.append(sum(x)/len(x))
  lo,hi=S.boot(d);print('per-window Brier(fv)-Brier(mid) mean %+.4f CI95 [%+.4f,%+.4f] (negative = fv better)'%(sum(d)/len(d),lo,hi))
def pick(L,mode,thr):
  """first qualifying decision step in the window (decision-time info only) -> (i,side)"""
  for i,r in enumerate(L):
    if not ok(r) or not 30<=T(r)<=270 or float(r['p_age_s'])>10: continue
    for s in ('UP','DOWN'):
      b,a=own(r,s)
      if a<=0.02 or a>=0.98: continue
      fv=pmod(r,s)
      if mode=='EDGE' and fv-a>=thr: return i,s
      if mode=='STRONG' and T(r)>=60 and (b+a)/2>0.55 and fv-a>=thr: return i,s
  return None
def run(W,mode,thr,coef,stress=1):
  res={u:[] for u in SIZES};dec={u:collections.Counter() for u in SIZES};nq=0
  for _,w,L,o in W:
    pk=pick(L,mode,thr)
    if not pk:
      for u in SIZES: res[u].append(0.0)
      continue
    nq+=1;i,s=pk;r=L[i];a=own(r,s)[1];y=1.0 if s==o else 0.0
    for u in SIZES:
      q,avg,over=fill(r,s,u,stress);f=fee(q,a,coef);rf=rawfee(q,a,coef)
      g=q*(y-a);sl=q*(avg-a);net=g-sl-f;res[u].append(net)
      D=dec[u];D['q']+=q;D['gross']+=g;D['mgross']+=q*(pmod(r,s)-a);D['slip']+=sl;D['fee']+=f;D['raw']+=rf;D['over']+=over
  return res,dec,nq
def table(W,mode,thr,coef,stress=1):
  res,dec,nq=run(W,mode,thr,coef,stress);h=len(W)//2
  print('-- %s thr %.2f coef %.3f overflow +%d tick: qualifying windows %d/%d'%(mode,thr,coef,stress,nq,len(W)))
  print('%6s %8s %8s %8s %8s %8s %8s %18s %8s %8s | per share: %7s %7s %7s %7s'%('size','gross','FVgross','slip','fee','net','net/$','CI95 net','H1','H2','gross','feeRaw','round','net'))
  for u in SIZES:
    D=dec[u];d=res[u];lo,hi=S.boot(d);q=D['q'] or 1
    print('%6.2f %+8.3f %+8.3f %8.3f %8.3f %+8.3f %+8.3f [%+7.3f,%+7.3f] %+8.3f %+8.3f | %+7.4f %7.4f %7.4f %+7.4f'%(u,D['gross'],D['mgross'],D['slip'],D['fee'],sum(d),sum(d)/max(nq*u,1e-9),lo*len(d),hi*len(d),sum(d[:h]),sum(d[h:]),D['gross']/q,D['raw']/q,(D['fee']-D['raw'])/q,sum(d)/q))
  return res
def pair(W,coef,cap=0.96):
  """taker ONLY to complete a pair against the window's LIVE maker fills (real first legs), at
  held-avg + ask + fee/q <= cap; size = min($size/ask, unmatched qty). Incremental modelled P&L of completion."""
  print('-- PAIR completion taker, cap %.2f coef %.3f (first legs = live fills in tape)'%(cap,coef))
  tot={u:[] for u in SIZES};n=collections.Counter()
  for _,w,L,o in W:
    inv=collections.defaultdict(lambda:[0.0,0.0]);seen=set();done={u:False for u in SIZES};pnl={u:0.0 for u in SIZES}
    for i,r in enumerate(L):
      for f in r.get('fills') or []:
        k=f[3] if len(f)>3 else (i,tuple(f))
        if k in seen: continue
        seen.add(k);inv[f[0]][0]+=float(f[1]);inv[f[0]][1]+=float(f[1])*float(f[2])
      if not ok(r) or float(r['p_age_s'])>10 or T(r)>285: continue
      for s in ('UP','DOWN'):
        h=inv[OTH[s]];un=h[0]-inv[s][0]
        if un<=1e-9: continue
        ha=h[1]/h[0];a=own(r,s)[1]
        for u in SIZES:
          if done[u]: continue
          q=min(u/a,un);f=fee(q,a,coef)
          if ha+a+f/q<=cap:
            done[u]=True;n[u]+=1;pnl[u]=q*((1.0 if s==o else 0.0)-a)-f
    for u in SIZES: tot[u].append(pnl[u])
  for u in SIZES:
    lo,hi=S.boot(tot[u]);print('  %5.2f completions %2d net %+7.3f CI95 [%+.3f,%+.3f]'%(u,n[u],sum(tot[u]),lo*len(W),hi*len(W)))
if __name__=='__main__':
  W=W_();print('windows with inferred outcome: %d (chronological; H1 = first %d)'%(len(W),len(W)//2))
  print('per-window list:',' '.join(w for _,w,_,_ in W))
  calib(W)
  for coef in COEFS:
    print('\n#### fee coef %.3f'%coef)
    for mode,thr in (('EDGE',0.0),('EDGE',0.03),('EDGE',0.06),('STRONG',-1.0),('STRONG',0.0)): table(W,mode,thr,coef)
    table(W,'EDGE',0.03,coef,stress=5)
    pair(W,coef)
  print('\n== per-window net, EDGE thr 0.03 coef 0.11, $1 and $10')
  r,_,_=run(W,'EDGE',0.03,0.11)
  for k,(_,w,_,o) in enumerate(W): print('  %s out %-4s $1 %+7.3f  $10 %+7.3f'%(w,o,r[1][k],r[10][k]))
