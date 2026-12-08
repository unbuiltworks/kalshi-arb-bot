exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'parity.py')).read().split("agree={")[0])
Q=0.08
def run(w,st,arm):
  L=sorted(W[w]); t1,s1,p1,_=L[0]; o=other(s1); T0=sim.t0(w); y=sim.settle(T[w],T0); win=(y==1)==(s1=='UP')
  inv=Inv(); inv.add(s1,Q,p1); cp=round(CAP-p1,2)
  if arm=='a':
    if sim.fills(T[w],o,cp,t1,T0+285,st): inv.add(o,Q,cp)
  elif arm.startswith('b'):
    k=int(arm[1:])  # ticks below cap for 2/3 of the completion, rest at cap; never above cap
    for qq,pp in ((Q/3,cp),(2*Q/3,round(cp-k*0.01,2))):
      if sim.fills(T[w],o,pp,t1,T0+285,st): inv.add(o,qq,pp)
  elif arm.startswith('c'):   # recovery: maker cap first; once leg bid <= p1-0.15 join opposite bid (pair>cap; loss-taking)
    t=t1
    while t<T0+285:
      b=bk(T[w],t)
      if b and (b[0] if s1=='UP' else b[1])<=p1-0.15:
        ob=b[0] if o=='UP' else b[1]
        if sim.fills(T[w],o,ob,t,T0+285,st): inv.add(o,Q,ob)
        break
      if sim.fills(T[w],o,cp,t,t+5,st): inv.add(o,Q,cp); break
      t+=5
  elif arm=='d':  # after the live pair, keep accumulating both sides within caps (new opening-type fills: NOT parity-tested)
    tc=sim.fills(T[w],o,cp,t1,T0+285,st)
    if tc:
      inv.add(o,Q,cp); t=tc
      while t<T0+285:
        b=bk(T[w],t)
        if b:
          for side,p in (('UP',b[0]),('DOWN',b[1])):
            if p>0.01 and inv.ok_after(side,Q,p) and sim.fills(T[w],side,p,t,t+5,st): inv.add(side,Q,p)
        t+=5
  return inv.settle(y), inv.split(y)
ws=[w for w in sorted(W) if w in WS]
for st in (True,False):
  print('==','STRICT' if st else 'OPTIM', 'n',len(ws))
  base={w:run(w,st,'a')[0] for w in ws}
  for arm in ('a','b1','b2','b3','c','d'):
    R={w:run(w,st,arm) for w in ws}; s=sorted(v[0] for v in R.values())
    print(f"{arm:3s} net {sum(s):+.4f} /win {sum(s)/len(ws):+.5f} matched {sum(v[1][0] for v in R.values()):+.4f} resid {sum(v[1][1] for v in R.values()):+.4f} worst {s[0]:+.4f} vsA {sum(R[w][0]-base[w] for w in ws):+.4f} sacrificed {sum(1 for w in ws if base[w]>0 and R[w][0]<base[w]-1e-9)} improved {sum(1 for w in ws if R[w][0]>base[w]+1e-9)}")
