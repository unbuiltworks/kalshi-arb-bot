"""Stronger-side-first acquisition counterfactual (OFFLINE, MODELLED, conditional; no live meaning).
Owner question: accumulate the STRONGER side first and acquire the weaker side only opportunistically at a
fee-safe pair cost (<=0.96), instead of accumulating the weaker side first and struggling to complete.
Part A  fill-model calibration on the LIVE order stream: every live placement (side, px, qty, lifetime until its
        id is filled/cancelled or window end) is re-filled with each fill model; simulated vs actual fill rate by
        winner/loser and the settled P&L of the simulated fills vs the live fills (parity check, replaces the CUR
        strawman). The calibrated model is the one whose replay of the live stream is closest to live P&L.
Part B  stronger-side modes under identical limits (exposure 2.00, unmatched 0.40, window loss 0.50, $0.10 clip,
        one order) with opportunistic weaker-side completion at own bid only when held-avg + px (+fee) <= 0.96:
          SF_PASS  passive bid at own best bid on the stronger side           (maker, fee 0)
          SF_COMP  competitive maker: best bid + 1 tick if spread >1 tick, else join (maker, fee 0)
          SF_TAKE  selective taker: buy at own ask only when FV - ask - fee >= thr (COUNTERFACTUAL ONLY;
                   no taker authorization exists). Fee = coef*q*p*(1-p) rounded up to the cent per order,
                   coef 0.11 (live quoted; schedule Tier-1 0.095), as in l5_btc5m_execution.fees_paid.
        Baselines: LIVE (actual fills), CURreplay (live placements re-filled by the same model), ZERO.
Rerun: python3 strong_first.py"""
import math,random,collections,sys
import side_sel as S
from side_sel import own,mid,pmod,T,agg,payoff,fit,boot,signp,arm,OTH
COEF=0.11
def tfee(q,p,coef=COEF): return math.ceil(coef*q*p*(1-p)*100-1e-9)/100.0
def filled(r,side,px,fm):
  b=own(r,side)
  if b is None: return False
  if fm=='touch': return b[0]<=px+1e-9 or b[1]<=px+1e-9
  if fm=='through': return b[0]<px-1e-9 or b[1]<=px+1e-9
  return b[0]<px-0.01-1e-9 or b[1]<=px-0.01+1e-9
FMS=(('through',1.0),('touch',1.0),('through1',1.0),('through',0.6))
# ---------------- Part A: calibration on live order stream ----------------
def live_orders(L):
  O={};done={}
  for i,r in enumerate(L):
    for p in r.get('placed') or []:
      if len(p)>3: O[p[3]]=dict(i=i,side=p[0],px=float(p[1]),q=float(p[2]),fq=0.0)
    for c in r.get('cancelled') or []:
      k=c if isinstance(c,str) else (c[-1] if c else None)
      if k in O and k not in done: done[k]=i
  seen=set();fq=collections.Counter();fi={}
  for i,r in enumerate(L):
    for f in r.get('fills') or []:
      if len(f)>3 and f[3] in O:
        key=(f[3],f[1],f[2])
        if key in seen: continue
        seen.add(key);fq[f[3]]+=float(f[1]);fi.setdefault(f[3],i)
  for k,o in O.items():
    o['fq']=min(fq[k],o['q']) if fq[k] else 0.0;o['end']=fi.get(k,done.get(k,len(L)-1))
  return list(O.values())
def partA(rows):
  print('== Part A: fill-model parity on the LIVE order stream (n=%d windows)'%len(rows))
  live=[];per={fm:[] for fm in FMS};stat={fm:collections.Counter() for fm in FMS};act=collections.Counter()
  for w,L,o in rows:
    seen=set();inv=[]
    for i,r in enumerate(L):
      for f in r.get('fills') or []:
        key=f[3] if len(f)>3 else (i,tuple(f))
        if key not in seen: seen.add(key);inv.append((f[0],float(f[1]),float(f[2])))
    live.append(payoff(inv,o))
    OS=live_orders(L)
    for x in OS:
      wn='W' if x['side']==o else 'L';act[wn+'n']+=1;act[wn+'f']+=x['fq']>0
    for fm in FMS:
      inv2=[]
      for x in OS:
        hit=any(filled(L[j],x['side'],x['px'],fm[0]) for j in range(x['i']+1,min(x['end'],len(L)-1)+1))
        wn='W' if x['side']==o else 'L';stat[fm][wn+'f']+=hit
        if hit: inv2.append((x['side'],x['q']*fm[1],x['px']))
      per[fm].append(payoff(inv2,o))
  print('live orders: winner %d placed %.0f%% filled | loser %d placed %.0f%% filled; LIVE settled total %+.3f'%(act['Wn'],100*act['Wf']/act['Wn'],act['Ln'],100*act['Lf']/act['Ln'],sum(live)))
  print('%-16s %8s %8s %9s %9s %s'%('fill model','winFill','loseFill','replayPnL','minusLive','per-window |replay-live| mean'))
  best=None
  for fm in FMS:
    d=sum(per[fm])-sum(live);mae=sum(abs(a-b) for a,b in zip(per[fm],live))/len(live)
    print('%-16s %7.0f%% %7.0f%% %+9.3f %+9.3f %.3f'%('%s p%.1f'%fm,100*stat[fm]['Wf']/act['Wn'],100*stat[fm]['Lf']/act['Ln'],sum(per[fm]),d,mae))
    if best is None or mae<best[0]: best=(mae,fm)
  print('closest to live per-window: %s p%.1f'%best[1])
  return live,per,best[1]
# ---------------- Part B: stronger-side-first ----------------
def strong(r,L,i):
  """stronger side = market mid in (0.55,0.90], not falling over 30 s; None otherwise"""
  best=None
  for s in ('UP','DOWN'):
    m=mid(r,s);m30=S.at(L,i,-30,lambda x:mid(x,s))
    if m is not None and 0.55<m<=0.90 and (m30 is None or m-m30>=0): best=s
  return best
def decide(mode,r,L,i,inv,thr):
  tl=300-T(r)
  if tl<10: return None
  qu,au,_=agg(inv,'UP');qd,ad,_=agg(inv,'DOWN')
  # 1) opportunistic weaker-side completion at OWN BID (maker, fee 0) only when pair cost <= 0.96
  if abs(qu-qd)>1e-9:
    light,hq,ha,lq=('DOWN',qu,au,qd) if qu>qd else ('UP',qd,ad,qu)
    b=own(r,light)
    if b and b[0]>=0.01 and b[0]+ha<=0.96+1e-9: return ('M',light,b[0],hq-lq)
  if tl<60: return None
  s=strong(r,L,i)
  if s is None: return None
  b=own(r,s)
  if b is None: return None
  if mode=='SF_PASS': return ('M',s,b[0],S.CLIP/b[0])
  if mode=='SF_COMP':
    px=round(b[0]+0.01,2) if b[1]-b[0]>0.011 else b[0];return ('M',s,px,S.CLIP/px)
  if mode=='SF_TAKE':
    p=pmod(r,s);a=b[1];q=S.CLIP/a
    if p is None or a>=0.99: return None
    if p-a-tfee(q,a)/q>=thr: return ('T',s,a,q)
    return None
def sim(L,out,mode,fm,prec,thr=0.03):
  inv=[];pend=None;cap=0.0;F=[];fees=0.0
  for i,r in enumerate(L):
    if T(r)>=297: break
    if pend is not None:
      s,px,q,i0=pend
      if filled(r,s,px,fm): inv.append((s,q*prec,px));F.append((s,q*prec,px,i,'M'))
      pend=None
    d=decide(mode,r,L,i,inv,thr)
    if d:
      k,s,px,q=d;q=fit(inv,s,px+(tfee(q,px)/q if k=='T' else 0),q)
      if q>0:
        if k=='T':
          f=tfee(q,px);fees+=f;inv.append((s,q,px+f/q));F.append((s,q,px,i,'T'))
        else: pend=(s,px,q,i)
    _,_,cu=agg(inv,'UP');_,_,cd=agg(inv,'DOWN');cap=max(cap,cu+cd+(pend[1]*pend[2] if pend else 0))
  pnl=payoff(inv,out);qu,au,_=agg(inv,'UP');qd,ad,_=agg(inv,'DOWN');mt=min(qu,qd)*(1-au-ad) if min(qu,qd)>0 else 0.0
  win=sum(q for s,q,p,j,k in F if s==out);tot=sum(q for s,q,p,j,k in F)
  rel=[q*(mid(L[min(j+6,len(L)-1)],s)-p) for s,q,p,j,k in F if mid(L[min(j+6,len(L)-1)],s) is not None]
  nT=sum(k=='T' for *_,k in F)
  return dict(pnl=pnl,matched=mt,resid=pnl-mt,cap=cap,cost=sum(q*p for s,q,p,j,k in F)+fees,fees=fees,winq=win,totq=tot,rel30=sum(rel),nf=len(F),nT=nT,
    paired=min(qu,qd)>0,floor=min(payoff(inv,'UP'),payoff(inv,'DOWN')) if inv else 0.0)
def partB(rows,live,curr,cal):
  modes=[('SF_PASS',0.03),('SF_COMP',0.03),('SF_TAKE',0.03),('SF_TAKE',0.06)]
  for fm,prec in FMS:
    print('\n-- fill model %s prec %.1f%s'%(fm,prec,'  (CALIBRATED: closest to live)' if (fm,prec)==cal else ''))
    print('%-11s %8s %8s %8s %6s %6s %8s %8s %5s %7s %5s %7s | %-30s | %-30s | %s'%('arm','total','matched','resid','avgcap','fees','ROC','eqcapL','win%','fq30mid','pair','worstW','d vs LIVE boot95 sign p','d vs CURreplay boot95 sign p','vs 0 wins p'))
    capL=None
    base={'LIVE':live,'CURreplay':curr[(fm,prec)]}
    for nm,v in base.items(): print('%-11s %+8.3f %8s %8s %6s %6s %8s %8s %5s %7s %5s %+7.3f | %d/%d >0 p=%.2f'%(nm,sum(v),'','','','','','','','','',min(v),sum(x>0 for x in v),len(v),signp(v)))
    out={}
    for mode,thr in modes:
      if mode!='SF_TAKE' and thr!=0.03: continue
      if mode=='SF_TAKE' and (fm,prec)!=FMS[0]: pass
      X=[sim(L,o,mode,fm,prec,thr) for w,L,o in rows];nm=mode+('%.2f'%thr if mode=='SF_TAKE' else '')
      out[nm]=X;pw=[x['pnl'] for x in X];tot=sum(pw);ac=sum(x['cap'] for x in X)/len(X);cs=sum(x['cost'] for x in X)
      dl=[a-b for a,b in zip(pw,live)];dc=[a-b for a,b in zip(pw,curr[(fm,prec)])]
      l1,h1=boot(dl);l2,h2=boot(dc)
      print('%-11s %+8.3f %+8.3f %+8.3f %6.2f %6.3f %+8.3f %8s %4.0f%% %+7.3f %2d/21 %+7.3f | %+.3f [%+.3f,%+.3f] p=%.2f | %+.3f [%+.3f,%+.3f] p=%.2f | %d/%d p=%.2f'%(
        nm,tot,sum(x['matched'] for x in X),sum(x['resid'] for x in X),ac,sum(x['fees'] for x in X),tot/max(cs,1e-9),'',100*sum(x['winq'] for x in X)/max(sum(x['totq'] for x in X),1e-9),
        sum(x['rel30'] for x in X),sum(x['paired'] for x in X),min(pw),sum(dl),l1*21,h1*21,signp(dl),sum(dc),l2*21,h2*21,signp(dc),sum(x>0 for x in pw),len(pw),signp(pw)))
    if (fm,prec)==cal or (fm,prec)==FMS[0]:
      print('  per-window (pnl / cap):')
      for k,(w,L,o) in enumerate(rows):
        print('   %s %s %-4s LIVE %+.3f CURr %+.3f '%(w,arm(w),o,live[k],curr[(fm,prec)][k])+' '.join('%s %+.3f/%.2f'%(n,out[n][k]['pnl'],out[n][k]['cap']) for n in out))
if __name__=='__main__':
  W=S.windows(sys.argv[1:] or ['fcvtape2','fcvtape3','fcvtape4'])
  rows=[(w,L,o) for w,(L,o,d) in sorted(W.items()) if o]
  live,curr,cal=partA(rows);partB(rows,live,curr,cal)
