"""MODELED offline study (recorder public top-of-book, 2 s rows; no network, no account data). Never a live path.

Base policy = c7c D_proxy: at t>=10 s seed UP at bid-5 ticks and DOWN at (1-ask)-5 ticks (0.5 sh each);
after the first fill the complement keeps resting at its seed price; settle at expiry. Fill = trade-through
(opposite touch at/through our price; PESSIMISTIC = 1 tick through). Maker fee 0, rewards/rebates 0.

Pre-declared cancel rules (applied to every resting quote, seed or complement, k in {1,2}):
  R1 touch: our side's ask moved >= k ticks TOWARD our price since the previous decision.
  R2 away : our side's bid moved >= k ticks DOWN (= opposite outcome's ask moved away) since previous decision.
Latency: decisions every CAD s (5.3 = live measured; 1.5 = C6 event-loop modelled). A decision sees the
latest row at or before its time; the cancel is effective at decision + 0.26 s (cancel RTT + venue terminal,
measured live). A fill on any row with time < effective time beats the cancel (2 s rows: a fill in the row the
decision used counts as before the cancel). Re-entry: at the next decision with no signal, re-place at the same
price at the BACK of the queue: modelled as needing one extra tick of trade-through to fill (queue loss).
Split: chronological, Nov 17-18 = train, Nov 19-20 = test. CIs: 2000x window bootstrap of the paired diff.
"""
import json,sys,collections,random
SEED=5; Q=0.5; T0=10.0; TEND=270.0; LAND=0.26
def run(qs,rule,k,cad,pess):
  th=0.01 if pess else 0.0
  qs=[q for q in qs if q['t']>=T0]
  if len(qs)<20: return None
  y=qs[0]['y']; q0=qs[0]
  px={'U':round(q0['bid']-SEED*0.01,2),'D':round(1-q0['ask']-SEED*0.01,2)}
  st={s:{'live':True,'back':False,'filled':False,'pend':None} for s in 'UD'}
  def myask(q,s): return q['ask'] if s=='U' else 1-q['bid']
  def mybid(q,s): return q['bid'] if s=='U' else 1-q['ask']
  nd=q0['t']; prev=None; fills=[]; ncan=0
  for i,q in enumerate(qs):
    if q['t']>TEND: break
    # cancel effectiveness
    for s in 'UD':
      p=st[s]['pend']
      if p is not None and q['t']>=p: st[s]['live']=False; st[s]['pend']=None
    # fills on this row
    for s in 'UD':
      S=st[s]
      if S['live'] and not S['filled']:
        need=th+(0.01 if S['back'] else 0.0)
        if myask(q,s)<=px[s]-need+1e-9: S['filled']=True; S['pend']=None; fills.append(s)
    if all(st[s]['filled'] for s in 'UD'): break
    # decision
    if rule and q['t']>=nd:
      if prev is not None:
        for s in 'UD':
          S=st[s]
          if S['filled']: continue
          if rule=='R1': sig=(myask(prev,s)-myask(q,s))>=k*0.01-1e-9
          else: sig=(mybid(prev,s)-mybid(q,s))>=k*0.01-1e-9
          if sig and S['live'] and S['pend'] is None: S['pend']=q['t']+LAND; ncan+=1
          elif not sig and not S['live']: S['live']=True; S['back']=True
      prev=q; nd=q['t']+cad
  pay={'U':y,'D':1-y}
  net=sum(Q*(pay[s]-px[s]) for s in 'UD' if st[s]['filled'])
  kind='pair' if len(fills)==2 else ('one' if fills else 'none')
  return net,kind,ncan
def main(path):
  rows=json.load(open(path)); W=collections.defaultdict(list)
  for r in rows:
    if 0<r['bid']<r['ask']<1: W[r['slug']].append(r)
  for v in W.values(): v.sort(key=lambda r:r['t'])
  split={'TRAIN 11-17..18':[s for s in W if '-11-17-' in s or '-11-18-' in s],'TEST 11-19..20':[s for s in W if '-11-19-' in s or '-11-20-' in s]}
  print('MODELED (offline public-tape replay; not realized).')
  for pess in (False,True):
   for cad in (5.3,1.5):
    for name,sl in split.items():
      base={s:run(W[s],None,0,cad,pess) for s in sl}; sl=[s for s in sl if base[s]]
      b=sum(base[s][0] for s in sl); kc=collections.Counter(base[s][1] for s in sl)
      print(f"\n## {name} | fill={'PESS' if pess else 'CENTRAL'} | cadence {cad}s | n={len(sl)} | BASE net ${b:+.3f} (pair {kc['pair']}, one {kc['one']}, none {kc['none']})")
      print('| rule | k | net $ | diff $ | 95% CI | pair | one-sided | none | cancels | lost profitable fills $ | avoided adverse fills $ |')
      print('|---|---|---|---|---|---|---|---|---|---|---|')
      for rule in ('R1','R2'):
        for k in (1,2):
          a={s:run(W[s],rule,k,cad,pess) for s in sl}
          d=[a[s][0]-base[s][0] for s in sl]; kc2=collections.Counter(a[s][1] for s in sl)
          random.seed(7); bs=sorted(sum(random.choice(d) for _ in d) for _ in range(2000))
          lost=sum(-x for x in d if x<0); gain=sum(x for x in d if x>0)
          print(f"| {rule} | {k} | {sum(a[s][0] for s in sl):+.3f} | {sum(d):+.3f} | [{bs[50]:+.3f}, {bs[1949]:+.3f}] | {kc2['pair']} | {kc2['one']} | {kc2['none']} | {sum(a[s][2] for s in sl)} | {lost:.3f} | {gain:.3f} |")
if __name__=='__main__': main(sys.argv[1])
