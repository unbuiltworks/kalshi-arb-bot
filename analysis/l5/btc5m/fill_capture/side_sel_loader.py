"""Why does BTC5m accumulation buy the eventual losing side? (OFFLINE, MODELLED, conditional; no code change)
Reuses the tape loader of dev/l5-btc5m-inv-mgmt im_staged.py (copied: load/windows/own/fills).
Tapes: STEP lines in scratchpad fcvtape2/3/4 (later dirs override a window). Outcome inferred from final p_up
(>0.9 / <0.1 after t>255 s). The STEP record has no BTC spot/strike: the controller fair value p_up (BTC-derived,
p_age_s = its age) is the decision-time proxy for BTC distance from strike; market mid is the UP book mid.
Part 1: fill-level attribution of live fills (real fills; order ids never printed).
Part 2: resting-bid follow-up: are winning-side bids left behind?
Part 3: strategy replay on the 5 s STEP grid under identical limits (exposure 2.00, unmatched 0.40,
        window loss 0.50, maker only, one order at a time, $0.10 clip), fill models touch/through/through+1tick, prec.
Rerun: python3 side_sel.py [tape dirs...]"""
import json,sys,glob,os,collections,random,math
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
def arm(w): h,m=int(w[:2]),int(w[2:4]); return 'B' if (h*12+m//5)%2 else 'A'
def own(r,side):
  b,a=r.get('bid'),r.get('ask')
  if b is None or a is None: return None
  b,a=float(b),float(a)
  return (b,a) if side=='UP' else (round(1-a,4),round(1-b,4))
def mid(r,side):
  b=own(r,side); return None if b is None else (b[0]+b[1])/2
def pmod(r,side):
  p=r.get('p_up')
  if p is None: return None
  p=float(p); return p if side=='UP' else 1-p
def T(r): return r.get('t_in_window_s') or 0
def at(L,i,dt,f):
  """value of f at the step nearest t_i+dt (dt<0 back) with non-None value"""
  t0=T(L[i]);best=None
  for j,r in enumerate(L):
    v=f(r)
    if v is None: continue
    if best is None or abs(T(r)-t0-dt)<abs(T(L[best[0]])-t0-dt): best=(j,v)
  return best[1] if best else None
OTH={'UP':'DOWN','DOWN':'UP'}
def mult_of(why):
  why=str(why or '')
  if 'POST_LOCK' in why and 'BASE' in why: return 15.0
  if 'POST_LOCK' in why: return 5.0
  if 'ENLARGED_BASE' in why: return 3.0
  return 1.0
# ---------------- Part 1/2: live fills and placements ----------------
def live(W):
  P=[];F=[]
  for w,(L,o,d) in sorted(W.items()):
    if o is None: continue
    seen=set();held={'UP':0.0,'DOWN':0.0};pl=[]
    for i,r in enumerate(L):
      for f in r.get('fills') or []:
        key=f[3] if len(f)>3 else (i,tuple(f))
        if key in seen: continue
        seen.add(key);s,q,px=f[0],float(f[1]),float(f[2])
        cand=[p for p in pl if p['side']==s and abs(p['px']-px)<1e-9 and p['i']<i]
        p=cand[-1] if cand else None
        role='ADD' if held[s]+1e-9>=held[OTH[s]] else 'COMPLETE'
        held[s]+=q
        if p: p['filled']=True
        j=p['i'] if p else i
        rec=dict(w=w,arm=arm(w),side=s,q=q,px=px,win=(s==o),role=role,mult=p['mult'] if p else 1.0,why=p['why'] if p else '?',
          tl=300-T(L[j]),m_dec=mid(L[j],s),p_dec=pmod(L[j],s),age=L[j].get('p_age_s'),
          mom30=None,m_fill=mid(L[i],s) if mid(L[i],s) is not None else at(L,i,-6,lambda r:mid(r,s)),m_after=at(L,i,30,lambda r:mid(r,s)),dt=T(L[i])-T(L[j]))
        m30=at(L,j,-30,lambda r:mid(r,s))
        if rec['m_dec'] is not None and m30 is not None: rec['mom30']=rec['m_dec']-m30
        if rec['m_dec'] is None: rec['m_dec']=at(L,j,0,lambda r:mid(r,s))
        F.append(rec)
      O=(r.get('opp_sizing') or {}).get('orders') or []
      for p in r.get('placed') or []:
        s,px=p[0],float(p[1])
        mm=[x for x in O if x.get('side')==s and abs(float(x.get('price') or 0)-px)<1e-9]
        why=(mm[0].get('kind','')+':'+str(mm[0].get('why'))) if mm else '?:'+str(r.get('why'))
        role='ADD' if held[s]+1e-9>=held[OTH[s]] else 'COMPLETE'
        pl.append(dict(w=w,i=i,side=s,px=px,win=(s==o),why=why,mult=mult_of(why),role=role,filled=False,
          m0=mid(r,s),m30=at(L,i,30,lambda r_:mid(r_,s)),b0=(own(r,s) or (None,))[0]))
    P+=pl
  return P,F
def part1(F):
  print('\n== Part 1: live fills (n_windows with outcome=%d)'%len({f['w'] for f in F}))
  for role in ('ADD','COMPLETE'):
    X=[f for f in F if f['role']==role]
    if not X: continue
    lose=[f for f in X if not f['win']]
    print('%-8s fills %3d  losing-side %3d (%.0f%%)  $ on losing side %.3f of %.3f'%(role,len(X),len(lose),100*len(lose)/len(X),sum(f['q']*f['px'] for f in lose),sum(f['q']*f['px'] for f in X)))
  A=[f for f in F if f['role']=='ADD' and f['m_dec'] is not None and f['m_fill'] is not None]
  L_=[f for f in A if not f['win']]
  n=len(A);obs=len(L_)
  e_dec=sum(1-f['m_dec'] for f in A);e_fill=sum(1-f['m_fill'] for f in A)
  e_mod=sum(1-f['p_dec'] for f in A if f['p_dec'] is not None)
  print('\nADD fills n=%d observed losing %d (%.0f%%)'%(n,obs,100*obs/n))
  print(' expected losing at market mid at DECISION  %.2f (%.0f%%)  <- side selection / pricing (market already judged it unlikely)'%(e_dec,100*e_dec/n))
  print(' expected losing at market mid at FILL      %.2f (%.0f%%)  <- adds adverse move placement->fill'%(e_fill,100*e_fill/n))
  print(' expected losing at controller fair value   %.2f (%.0f%%)  (model view at decision)'%(e_mod,100*e_mod/n))
  print(' observed - expected@fill                   %+.2f          <- post-fill drift/outcome noise'%(obs-e_fill))
  # dollar decomposition of ADD standalone pnl q*(Y-px) = q*(m_dec-px) + q*(m_fill-m_dec) + q*(Y-m_fill)
  def dec(X):
    a=sum(f['q']*(f['m_dec']-f['px']) for f in X);b=sum(f['q']*(f['m_fill']-f['m_dec']) for f in X)
    c=sum(f['q']*((1 if f['win'] else 0)-f['m_fill']) for f in X);fv=sum(f['q']*(f['p_dec']-f['m_dec']) for f in X if f['p_dec'] is not None)
    sz=sum(f['q']*((1 if f['win'] else 0)-f['px'])*(1-1/f['mult']) for f in X)
    return a,b,c,fv,sz
  print('\n$ decomposition of standalone ADD P&L  q*(Y-px) = spread-vs-mid@decision + drift placement->fill + fill->settlement')
  print('%-22s %8s %8s %8s %8s | %8s %8s'%('set','pricing','adverse','postfill','total','FV-mkt','size>1x'))
  for nm,X in (('all ADD',A),('losing-side ADD',L_),('winning-side ADD',[f for f in A if f['win']]),('ADD mult>1',[f for f in A if f['mult']>1]),('ADD mult=1',[f for f in A if f['mult']==1]),
     ('COMPLETE all',[f for f in F if f['role']=='COMPLETE' and f['m_dec'] is not None and f['m_fill'] is not None]),
     ('COMPLETE losing',[f for f in F if f['role']=='COMPLETE' and not f['win'] and f['m_dec'] is not None and f['m_fill'] is not None])):
    a,b,c,fv,sz=dec(X);print('%-22s %+8.3f %+8.3f %+8.3f %+8.3f | %+8.3f %+8.3f  n=%d'%(nm,a,b,c,a+b+c,fv,sz,len(X)))
  # count-based cause flags among losing ADD fills
  print('\nCause flags among losing-side ADD fills (n=%d; flags overlap):'%len(L_))
  fl=collections.Counter()
  for f in L_:
    fl['underdog at decision (mid<0.5)']+=f['m_dec']<0.5
    fl['cheap (mid<=0.25)']+=f['m_dec']<=0.25
    fl['adverse: mid fell >=0.02 placement->fill']+=(f['m_fill']-f['m_dec'])<=-0.02
    fl['falling before decision (mom30<=-0.02)']+=(f['mom30'] is not None and f['mom30']<=-0.02)
    fl['FV>mid by >=0.03 (model optimism)']+=(f['p_dec'] is not None and f['p_dec']-f['m_dec']>=0.03)
    fl['FV age>2s']+=(f['age'] or 0)>2
    fl['enlarged (mult>1)']+=f['mult']>1
    fl['post-lock 5x/15x']+=f['mult']>=5
  for k,v in fl.items(): print('  %-45s %3d (%.0f%%)'%(k,v,100*v/len(L_)))
  print('\nPer ADD fill (losing marked *):')
  for f in A:
    print('  %s %s %-4s q%5.2f px%.3f mid_dec %.3f fv %.3f mid_fill %.3f mid+30 %s mom30 %s tl%4.0f mult%4.0f %s'%(f['w'],'*' if not f['win'] else ' ',f['side'],f['q'],f['px'],f['m_dec'],f['p_dec'] or -1,f['m_fill'],'%.3f'%f['m_after'] if f['m_after'] is not None else ' n/a',('%+.3f'%f['mom30']) if f['mom30'] is not None else '  n/a',f['tl'],f['mult'],f['why']))
  # does FV beat the market? Brier at decision for ADD fills
  bm=sum(((1 if f['win'] else 0)-f['m_dec'])**2 for f in A)/n;bp=sum(((1 if f['win'] else 0)-f['p_dec'])**2 for f in A if f['p_dec'] is not None)/n
  print('\nBrier (ADD fills): market mid %.4f  controller FV %.4f'%(bm,bp))
def part2(P):
  print('\n== Part 2: placed resting bids: fill rate by eventual winner/loser (live placements, own fills matched by side+price)')
  for role in ('ADD','COMPLETE','ALL'):
    X=[p for p in P if role=='ALL' or p['role']==role]
    for wn in (True,False):
      Y=[p for p in X if p['win']==wn]
      if not Y: continue
      fr=sum(p['filled'] for p in Y)/len(Y)
      dm=[p['m30']-p['m0'] for p in Y if p['m30'] is not None and p['m0'] is not None]
      gap=[p['m30']-p['px'] for p in Y if p['m30'] is not None and not p['filled']]
      print('  %-8s %-7s placed %3d filled %3d (%.0f%%)  mean mid move +30s %+.3f  unfilled: mean mid+30s minus our bid %+.3f'%(role,'WINNER' if wn else 'LOSER',len(Y),sum(p['filled'] for p in Y),100*fr,sum(dm)/max(len(dm),1),sum(gap)/max(len(gap),1)))
# ---------------- Part 3: strategy replay ----------------
EXPO,UNM,WLOSS,CLIP=2.00,0.40,0.50,0.10
def filled_through(r,side,px,fm):
  b=own(r,side)
  if b is None: return False
  if fm=='touch': return b[0]<=px+1e-9 or b[1]<=px+1e-9
  if fm=='through': return b[0]<px-1e-9 or b[1]<=px+1e-9
  return b[0]<px-0.01-1e-9 or b[1]<=px-0.01+1e-9   # through by >1 tick
def agg(inv,s):
  q=sum(x[1] for x in inv if x[0]==s);c=sum(x[1]*x[2] for x in inv if x[0]==s);return q,(c/q if q else 0.0),c
def payoff(inv,out): return sum(q*((1.0 if s==out else 0.0)-p) for s,q,p in inv)
def ok_limits(inv,s,q,px):
  inv2=inv+[(s,q,px)]
  qu,au,cu=agg(inv2,'UP');qd,ad,cd=agg(inv2,'DOWN')
  if cu+cd>EXPO+1e-9: return False
  hq,ha=(qu,au) if qu>=qd else (qd,ad);lq=min(qu,qd)
  if (hq-lq)*ha>UNM+1e-9 and q>0 and ((s=='UP')==(qu>=qd)): return False
  if min(payoff(inv2,'UP'),payoff(inv2,'DOWN'))<-WLOSS-1e-9: return False
  return True
def fit(inv,s,px,q):
  while q>=0.01 and not ok_limits(inv,s,q,px): q=round(q*0.7,4)
  return q if q>=0.01 else 0
def complement(inv,r,mult=1.0):
  qu,au,_=agg(inv,'UP');qd,ad,_=agg(inv,'DOWN')
  if abs(qu-qd)<1e-9: return None
  light,hq,ha,lq=('DOWN',qu,au,qd) if qu>qd else ('UP',qd,ad,qu)
  b=own(r,light)
  if b is None: return None
  ceil=0.96-ha
  if ceil<0.01: return None
  px=round(min(b[0],math.floor(ceil*100+1e-9)/100),2)
  return (light,px,hq-lq)
def strat(name,r,L,i,inv):
  """returns (side,px,qty) or None; maker: px <= own best bid"""
  t=T(r);tl=300-t
  if tl<10: return None
  qu,au,_=agg(inv,'UP');qd,ad,_=agg(inv,'DOWN')
  locked=min(qu,qd)>0 and min(payoff(inv,'UP'),payoff(inv,'DOWN'))>=0
  def mom(s):
    m30=at(L,i,-30,lambda x:mid(x,s));m=mid(r,s);return None if (m is None or m30 is None) else m-m30
  def add(s,mult=1.0):
    b=own(r,s)
    if b is None or b[0]<0.02: return None
    return (s,b[0],CLIP*mult/b[0])
  comp=complement(inv,r)
  if name.startswith('CUR'):   # cheap-side edge rule (max_px 0.20, min_edge 0.03, t_left>=150) + 0.96 completion; 5x post-lock
    big=5.0 if (name=='CUR' and locked) else 1.0
    if t<60 and qu==0 and qd==0:   # opening: straddle-style OPEN at the side nearer 0.5 (live opens ~0.46-0.52)
      s='UP' if abs((mid(r,'UP') or 0)-0.5)<=abs((mid(r,'DOWN') or 0)-0.5) else 'DOWN';return add(s)
    for s in ('UP','DOWN'):
      b=own(r,s);p=pmod(r,s)
      if b and p is not None and b[0]<=0.20 and p-b[0]>=0.03 and tl>=150 and b[0]>=0.02:
        if comp and comp[0]!=s and not locked: break
        return add(s,big)
    return comp
  if name=='FAV':   # favourite-led: add the side with mid in [0.55,0.90]; complement when fee-safe
    if comp and (abs(qu-qd)*max(au,ad)>=UNM*0.5): return comp
    for s in ('UP','DOWN'):
      m=mid(r,s)
      if m is not None and 0.55<=m<=0.90 and tl>=60: return add(s)
    return comp
  if name=='MOM':   # momentum: add the side whose mid rose >=0.03 in 30 s, mid in [0.35,0.90]
    if comp and (abs(qu-qd)*max(au,ad)>=UNM*0.5): return comp
    best=None
    for s in ('UP','DOWN'):
      m=mid(r,s);mo=mom(s)
      if m is not None and mo is not None and mo>=0.03 and 0.35<=m<=0.90 and tl>=60: best=s
    return add(best) if best else comp
  if name=='HYB':   # stronger side (mid>0.5, not falling) + opportunistic fee-safe complement first
    if comp: 
      b=own(r,comp[0])
      if b and b[0]+max(au,ad)<=0.96: return comp       # complement at own bid is already fee-safe: take it
    for s in ('UP','DOWN'):
      m=mid(r,s);mo=mom(s)
      if m is not None and 0.5<m<=0.90 and (mo is None or mo>=0) and tl>=60: return add(s)
    return comp
  if name=='NONE': return None
def sim(L,out,name,fm='through',prec=1.0):
  inv=[];pend=None;maxcap=0.0;F=[]
  for i,r in enumerate(L):
    if T(r)>=297: break
    if pend is not None:
      s,px,q,i0=pend
      if filled_through(r,s,px,fm):
        inv.append((s,q*prec,px));F.append((s,q*prec,px,i,i0))
      pend=None
    o=strat(name,r,L,i,inv)
    if o:
      s,px,q=o;q=fit(inv,s,px,q)
      if q>0: pend=(s,px,q,i)
    qu,au,cu=agg(inv,'UP');qd,ad,cd=agg(inv,'DOWN');maxcap=max(maxcap,cu+cd+(pend[1]*pend[2] if pend else 0))
  pnl=payoff(inv,out);qu,au,_=agg(inv,'UP');qd,ad,_=agg(inv,'DOWN');mt=min(qu,qd)*(1-au-ad) if min(qu,qd)>0 else 0.0
  win=sum(q for s,q,p,_,_ in F if s==out);tot=sum(q for s,q,p,_,_ in F)
  rel=[q*(mid(L[min(j+5,len(L)-1)],s)-p) for s,q,p,j,_ in F if mid(L[min(j+5,len(L)-1)],s) is not None]
  return dict(pnl=pnl,matched=mt,resid=pnl-mt,cap=maxcap,cost=sum(q*p for s,q,p,_,_ in F),winq=win,totq=tot,rel30=sum(rel),nf=len(F),floor=min(payoff(inv,'UP'),payoff(inv,'DOWN')) if inv else 0.0)
def boot(d,n=10000,seed=7):
  R=random.Random(seed);m=[sum(R.choice(d) for _ in d)/len(d) for _ in range(n)];m.sort();return m[int(.025*n)],m[int(.975*n)]
def signp(d):
  k=sum(x>0 for x in d);n=sum(x!=0 for x in d)
  if n==0: return 1.0
  c=sum(math.comb(n,j) for j in range(0,n+1) if abs(j-n/2)>=abs(k-n/2)-1e-9)/2**n;return min(1.0,c)
def part3(W):
  rows=[(w,L,o) for w,(L,o,d) in sorted(W.items()) if o]
  print('\n== Part 3: strategy replay, n=%d windows (%s), limits exposure %.2f unmatched %.2f window loss %.2f, clip $%.2f, maker at own bid'%(len(rows),' '.join(w for w,_,_ in rows),EXPO,UNM,WLOSS,CLIP))
  names=['CUR','CUR1x','FAV','MOM','HYB']
  act=[];mts=[]
  for w,L,o in rows:
    seen=set();inv=[]
    for i,r in enumerate(L):
      for f in r.get('fills') or []:
        key=f[3] if len(f)>3 else (i,tuple(f))
        if key not in seen: seen.add(key);inv.append((f[0],float(f[1]),float(f[2])))
    act.append(payoff(inv,o))
    qu,au,_=agg(inv,'UP');qd,ad,_=agg(inv,'DOWN');mts.append(min(qu,qd)*(1-au-ad) if min(qu,qd)>0 else 0.0)
  print('LIVE actual fills settled at inferred outcome (fees 0): total %+.3f; arm A %+.3f (n=%d) arm B %+.3f (n=%d); per window: %s'%(sum(act),sum(a for a,(w,_,_) in zip(act,rows) if arm(w)=='A'),sum(arm(w)=='A' for w,_,_ in rows),sum(a for a,(w,_,_) in zip(act,rows) if arm(w)=='B'),sum(arm(w)=='B' for w,_,_ in rows),' '.join('%s:%+.3f'%(w[:4],a) for a,(w,_,_) in zip(act,rows))))
  print('LIVE matched %+.3f residual %+.3f; windows >0: %d/%d sign p=%.2f'%(sum(mts),sum(act)-sum(mts),sum(a>0 for a in act),len(act),signp(act)))
  for fm,prec in (('through',1.0),('touch',1.0),('through1',1.0),('through',0.6)):
    res={n:[sim(L,o,n,fm,prec) for w,L,o in rows] for n in names}
    print('\n-- fill model %s prec %.1f'%(fm,prec))
    print('%-6s %8s %8s %8s %7s %7s %8s %8s %6s %7s %7s %8s %s'%('strat','total','matched','resid','maxcap','avgcap','ROC/cost','eqcap','win%','fillq30','worstW','dVsCUR','boot95 / sign p | vs 0: wins/n'))
    c0=sum(x['cap'] for x in res['CUR'])/len(rows)
    base=[x['pnl'] for x in res['CUR']]
    for n in names:
      X=res[n];tot=sum(x['pnl'] for x in X);cap=[x['cap'] for x in X];cs=sum(x['cost'] for x in X)
      d=[a['pnl']-b for a,b in zip(X,base)]
      lo,hi=boot(d) if n!='CUR' else (0,0)
      wq=sum(x['winq'] for x in X)/max(sum(x['totq'] for x in X),1e-9)
      ac=sum(cap)/len(cap);pw=[x['pnl'] for x in X]
      print('%-6s %+8.3f %+8.3f %+8.3f %7.2f %7.2f %+8.3f %+8.3f %5.0f%% %+7.3f %+7.3f %+8.3f [%+.3f,%+.3f] p=%.2f | %d/%d p=%.2f'%(n,tot,sum(x['matched'] for x in X),sum(x['resid'] for x in X),max(cap),ac,tot/max(cs,1e-9),tot*c0/max(ac,1e-9),100*wq,sum(x['rel30'] for x in X),min(pw),sum(d),lo*len(d),hi*len(d),signp(d) if n!='CUR' else 1,sum(x>0 for x in pw),len(pw),signp(pw)))
    if fm=='through' and prec==1.0:
      print('  per-window pnl:')
      for k,(w,L,o) in enumerate(rows): print('   %s %s %-4s '%(w,arm(w),o)+' '.join('%s %+.3f(cap %.2f)'%(n,res[n][k]['pnl'],res[n][k]['cap']) for n in names))
if __name__=='__main__':
  W=windows(sys.argv[1:] or ['fcvtape2','fcvtape3','fcvtape4'])
  P,F=live(W);part1(F);part2(P);part3(W)
