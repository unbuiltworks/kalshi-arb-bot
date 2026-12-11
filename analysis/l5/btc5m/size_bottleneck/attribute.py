"""Size-bottleneck attribution over saved L5_BTC5M_STEP dumps (offline, read-only).
Usage: cd <dir with saved {deploy:[{timestamp,message}]} dumps>; python3 attribute.py
Findings (2026-12-11, ccd2b79e): see commit message."""
import json,glob,collections,sys
seen=set();rows=[]
for f in glob.glob('*.txt')+glob.glob('*.json'):
  try: d=json.load(open(f))
  except Exception: continue
  L=d.get('deploy') if isinstance(d,dict) else None
  if not L: continue
  for x in L:
    m=x.get('message','')
    if 'L5_BTC5M_STEP' not in m: continue
    try: j=json.loads(m[m.index('{'):])
    except Exception: continue
    k=(j.get('proc'),j.get('step_seq'),j.get('market'))
    if k in seen: continue
    seen.add(k); rows.append(j)
print('steps',len(rows))
mk=collections.Counter(j.get('market') for j in rows); print(len(mk),'markets')
C=collections.Counter()
for j in rows:
  a=j.get('accumulation_eval') or {}
  act=a.get('action'); ww=(a.get('winwin') or {})
  if act=='PLACE':
    C['dacc_place_proposed']+=1
    if ww.get('kept')==0: C['dacc_place_dropped_winwin']+=1
    if j.get('placed'): C['step_has_placed']+=1
    C['bind:%s'%a.get('binding')]+=1
  else:
    C['dacc:%s'%a.get('why')]+=1
  C['entry:%s'%((j.get('entry') or {}).get('why'))]+=1
for k,v in sorted(C.items(),key=lambda x:-x[1]): print(v,k)
print()
by=collections.defaultdict(list)
for j in rows: by[j.get('market')].append(j)
for m,js in sorted(by.items()):
  js.sort(key=lambda j:j.get('utc') or '')
  c=collections.Counter(); qs=[];held=None;procs=set()
  for j in js:
    procs.add(j.get('proc'))
    a=j.get('accumulation_eval') or {}
    if a.get('action')=='PLACE':
      c['prop']+=1; qs.append(a.get('qty'))
      if (a.get('winwin') or {}).get('kept')==0: c['ww_drop']+=1
    if (j.get('entry') or {}).get('why')=='PAYOFF_NO_QUANTITY': c['core_pnq']+=1
    if j.get('placed'): c['placed']+=len(j['placed'])
    if j.get('fills'): c['fills']+=len(j['fills'])
    h=(a.get('ledger') or {}).get('held')
    if h: held=h
  print(m[-16:],len(js),'steps',js[0].get('utc','')[11:19],'-',js[-1].get('utc','')[11:19],dict(c),'held',held,'qprop',sorted(set(qs)),procs)

from decimal import Decimal as D
import statistics
from src import l5_winwin_decide as WW
C=collections.Counter(); usd=collections.Counter(); ex=[]
for j in rows:
  a=j.get('accumulation_eval') or {}
  if a.get('action')!='PLACE' or (a.get('winwin') or {}).get('kept')!=0: continue
  side=a['side']; px=D(a['price']); q=D(a['qty']); p=j.get('p_up')
  h=a['ledger']['held']; hu,hd=D(h['UP']),D(h['DOWN'])
  fc=D(a['ledger']['filled_cost_usd'])
  inv={'YES':(hu,fc*hu/(hu+hd) if hu+hd>0 else D(0)),'NO':(hd,fc*hd/(hu+hd) if hu+hd>0 else D(0))}
  sm={'UP':'YES','DOWN':'NO'}
  role='complete' if (hd>hu if side=='UP' else hu>hd) else ('open' if (hu if side=='UP' else hd)==0 else 'extend')
  if p is None: C['p_none']+=1; continue
  p=D(str(p)); lo,hi=max(D('0.01'),p-D('0.02')),min(D('0.99'),p+D('0.02'))
  r=WW.decide(semantics='binary',inventory=inv,outstanding=[],candidates=[{'side':sm[side],'px':px,'qty':q,'role':role}],fair_yes_lo=lo,fair_yes_hi=hi,tick='0.01',min_qty='0.01',qty_step='0.01',px_min='0.01')
  why=r['decisions'][0].get('why') if not r['kept'] else 'KEPT_offline(outstanding/core interaction)'
  fair= lo if side=='UP' else 1-hi
  C[(role,why)]+=1; usd[(role,why)]+=px*q
  ex.append((j['market'][-5:],j['utc'][11:19],side,str(px),str(q),'fair',str(fair),'dacc_val',a.get('candidates') and [c['value'] for c in a['candidates'] if c['side']==side][0],why))
for k,v in C.items(): print(v,k,'usd',usd.get(k))
gap=[float(D(e[3])-D(e[6])) for e in ex if e[-1]=='no_positive_conservative_ev']
import statistics; print('px - conservative fair: median',statistics.median(gap),'min',min(gap),'max',max(gap))
for e in ex[-14:]: print(e)
C=collections.Counter(); comp=collections.Counter(); gaps=[]
for j in rows:
  s=j.get('sizing') or {}
  for sd,w in (s.get('side_refusals') or {}).items():
    if w: C[w.split(':',1)[-1] if w.startswith('PAYOFF') else w]+=1
  c=s.get('completion') or {}
  m=c.get('maker') or {}
  if m:
    comp[m.get('action')]+=1
    if m.get('book_bid') and m.get('cap_price'):
      gaps.append(float(D(m['book_bid'])-D(m['cap_price'])))
      comp['bid_above_cap' if D(m['book_bid'])>D(m['cap_price']) else 'cap_at_or_above_bid']+=1
    comp['qty=%s'%c.get('qty')]+=1
print('core side refusals',C.most_common(12)); print('completion',comp.most_common(15))
import statistics
if gaps: print('book_bid - completion cap: median',statistics.median(gaps),'n',len(gaps))
