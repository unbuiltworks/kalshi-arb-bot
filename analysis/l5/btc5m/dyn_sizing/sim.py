import json,math,collections,itertools,sys
D=json.load(open('orders.json'))['orders']
OUT={'0550z':'UP','0555z':'DOWN','0600z':None,'0605z':'UP','0610z':'DOWN','0615z':'DOWN','0620z':'UP','0625z':'UP','0630z':'UP','0635z':'UP','0640z':'UP','0645z':'UP','0650z':'DOWN','0655z':'DOWN','0700z':'UP','0705z':'DOWN','0710z':'UP','0715z':'DOWN','0720z':'UP','0725z':'DOWN','0730z':'DOWN','0735z':'DOWN','0740z':'DOWN','0745z':'DOWN'}
CAP=dict(exposure=2.00,unmatched=0.40,window_loss=0.50)
OTH={'UP':'DOWN','DOWN':'UP'}
COMP=('completion_core','completion_adaptive','completion_hedge')
def floor2(x): return math.floor(x*100+1e-9)/100
def worst(inv,rest):
  # max over outcomes of cost - payoff, assuming every resting order fills (worst for that outcome = all same-side fill... exhaustive subsets small)
  best=0.0
  n=len(rest)
  if n>12: rest=rest[:12];n=12
  for mask in range(1<<n):
    q={'UP':inv['UP'][0],'DOWN':inv['DOWN'][0]};c=inv['UP'][1]+inv['DOWN'][1]
    for i in range(n):
      if mask>>i&1: s,p,qq=rest[i];q[s]+=qq;c+=p*qq
    best=max(best,c-min(q.values()))
  return best
def unm_usd(side,px,qty,inv,rest):
  qs,cs=inv[side];qs+=qty;cs+=px*qty
  for s,p,qq in rest:
    if s==side: qs+=qq;cs+=p*qq
  qo,co=inv[OTH[side]]
  if qs>qo: return cs/qs*(qs-qo)
  if qo>qs: return co/qo*(qo-qs)
  return 0.0
def g(r,fm):
  if r<=1: return r
  return r if fm=='LIN' else math.sqrt(r)
def run(w,mult_fn,fm='HC',trace=False):
  os_=sorted([o for o in D if o['w']==w],key=lambda o:o['t0'])
  ev=[]
  for o in os_:
    ev.append((o["t0"],1,o))
    for t,q,p in o["fills"]: ev.append((t,0,(o,q)))
  ev.sort(key=lambda e:(e[0],e[1]))
  inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}; inv1={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
  st={}; binds=collections.Counter(); tr=[]; cyc=0; firstbind=None
  for t,k,x in ev:
    if k==1:
      o=x;s=o['side']
      rest=[(oo['side'],oo['px'],st[oo['oid']]['q']-st[oo['oid']]['f']) for oo in os_ if oo['oid'] in st and st[oo['oid']]['open'] and st[oo['oid']]['q']-st[oo['oid']]['f']>1e-9]
      U1=inv1[OTH[s]][0]-inv1[s][0]; Um=inv[OTH[s]][0]-inv[s][0]
      if o['role'] in COMP and U1>1e-9:
        kind='COMPLETE'; tgt=o['q']*max(Um,0)/U1
      elif Um>1e-9 and o['role'] in COMP:
        kind='COMPLETE'; tgt=min(o['q']*mult_fn(o,inv,'COMPLETE'),Um)
      else:
        kind='OPEN' if inv[s][0]==inv[OTH[s]][0]==0 else 'EXTEND'
        tgt=o['q']*mult_fn(o,inv,kind)
      tgt=floor2(tgt); why='mult'
      def chk(q):
        held=inv['UP'][1]+inv['DOWN'][1]
        if held+sum(p*qq for _,p,qq in rest)+o['px']*q>CAP['exposure']+1e-9: return 'exposure'
        if kind!='COMPLETE' and unm_usd(s,o['px'],q,inv,rest)>CAP['unmatched']+1e-9: return 'unmatched'
        if worst(inv,rest+[(s,o['px'],q)])>CAP['window_loss']+1e-9: return 'window_loss'
        return None
      while tgt>0:
        r=chk(tgt)
        if r is None: break
        why=r; tgt=floor2(tgt-0.01)
      if why!='mult' and firstbind is None: firstbind=(round(o['tin']),why)
      binds[why if why!='mult' else ('mult' if tgt>o['q']+1e-9 else 'none')]+=1 if why!='mult' or tgt>o['q']+1e-9 else 0
      if why!='mult': binds[why]+=0
      st[o['oid']]=dict(q=max(tgt,0),f=0.0,f1=0.0,open=True,kind=kind,why=why)
      if trace: tr.append((round(o['tin']),s,o['px'],o['q'],round(tgt,2),kind,why,o['role']))
    else:
      o,q=x; s=o['side']; S=st[o['oid']]
      inv1[s][0]+=q; inv1[s][1]+=q*o['px']
      S['f1']+=q
      if S['q']<=0: continue
      r=S['q']/o['q']
      cum=min(S['q'], g(r,fm)*S['f1'])
      d=max(cum-S['f'],0); S['f']+=d
      m0=min(inv['UP'][0],inv['DOWN'][0])
      inv[s][0]+=d; inv[s][1]+=d*o['px']
      if min(inv['UP'][0],inv['DOWN'][0])>m0+1e-9 and inv['UP'][1]/inv['UP'][0]+inv['DOWN'][1]/inv['DOWN'][0]<1: cyc+=1
  out=OUT[w]
  cost=inv['UP'][1]+inv['DOWN'][1]
  pay=inv[out][0] if out else 0.0
  m=min(inv['UP'][0],inv['DOWN'][0])
  avg=lambda s:inv[s][1]/inv[s][0] if inv[s][0] else 0
  matched=m*(1-avg('UP')-avg('DOWN')) if m>0 else 0.0
  pnl=pay-cost
  return dict(w=w,pnl=pnl,matched=matched,resid=pnl-matched,up=inv['UP'][0],dn=inv['DOWN'][0],cost=cost,binds=dict(binds),tr=tr,cyc=cyc,firstbind=firstbind,ct=inv['UP'][0]+inv['DOWN'][0],
    peak_exp=None)
