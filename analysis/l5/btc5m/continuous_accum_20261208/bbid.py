exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'anchored.py')).read().split("ws=[w for w")[0])
def runb(w,st,frac):
  L=sorted(W[w]); t1,s1,p1,_=L[0]; o=other(s1); T0=sim.t0(w); y=sim.settle(T[w],T0)
  inv=Inv(); inv.add(s1,Q,p1); cp=round(CAP-p1,2)
  if sim.fills(T[w],o,cp,t1,T0+285,st): inv.add(o,Q*(1-frac),cp)
  t=t1; left=Q*frac
  while t<T0+285 and left>1e-9:
    b=bk(T[w],t); pp=cp
    if b: pp=min(cp,b[0] if o=='UP' else b[1])
    if sim.fills(T[w],o,pp,t,t+5,st): inv.add(o,left,pp); left=0
    t+=5
  return inv.settle(y)
ws=[w for w in sorted(W) if w in WS]
for st in (True,False):
  base={w:run(w,st,'a')[0] for w in ws}
  for fr in (1/3,2/3):
    R={w:runb(w,st,fr) for w in ws}
    print('strict' if st else 'optim',round(fr,2),f"net {sum(R.values()):+.4f} vsA {sum(R[w]-base[w] for w in ws):+.4f} sacrificed {sum(1 for w in ws if R[w]<base[w]-1e-9)} improved {sum(1 for w in ws if R[w]>base[w]+1e-9)}")
