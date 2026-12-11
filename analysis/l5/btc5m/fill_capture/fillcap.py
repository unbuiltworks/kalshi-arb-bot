"""Winner-side maker fill gap: what the STEP tape can and cannot say (OFFLINE; real fills, inferred outcome; ids never printed)."""
import sys;sys.argv=['x'];exec(open(__file__.rsplit('/',1)[0]+'/side_sel_loader.py').read().split('# ---------------- Part 1/2')[0])
from datetime import datetime
W=windows(['fcvtape2','fcvtape3','fcvtape4'])
def ts(r): return datetime.fromisoformat(r['utc']).timestamp()
def ownbook(r,s,key='depth'):
  d=r.get(key) or {}
  try: b,a,bq,aq=float(d['bid']),float(d['ask']),float(d['bid_shares']),float(d['ask_shares'])
  except Exception: return None
  return (b,a,bq,aq) if s=='UP' else (round(1-a,4),round(1-b,4),aq,bq)
P=[]
for w,(L,o,d) in sorted(W.items()):
  if o is None: continue
  idx={}
  for i,r in enumerate(L):
    for p in r.get('placed') or []: idx.setdefault(p[3],{'i':i,'side':p[0],'px':float(p[1]),'q':float(p[2])})
    for f in r.get('fills') or []:
      if f[3] in idx: idx[f[3]].setdefault('fi',i)
    for c in r.get('cancelled') or []:
      if c in idx: idx[c].setdefault('ci',i)
  for k,p in idx.items():
    i=p['i'];s=p['side'];px=p['px'];r=L[i]
    bk=ownbook(r,s,'depth_at_decision') or ownbook(r,s)
    end=p.get('fi',p.get('ci',len(L)-1))
    rel=None if not bk else round((px-bk[0])*100)
    # grid evidence strictly after placement step, up to and incl the detect/terminal step
    life=[ownbook(L[j],s) for j in range(i+1,end+1)]; life=[x for x in life if x]
    thr=any(x[0]<px-1e-9 or x[1]<=px+1e-9 for x in life); tch=any(x[0]<=px+1e-9 for x in life)
    # size at our level when best bid == px, first vs min (includes our own qty)
    lv=[x[2] for x in life if abs(x[0]-px)<1e-9]
    fill='fi' in p
    rec=dict(w=w,side=s,px=px,q=p['q'],win=(s==o),rel=rel,q0=(bk[2] if bk and rel==0 else (0 if rel and rel>0 else None)),
      spread=(round((bk[1]-bk[0])*100) if bk else None),fill=fill,canc='ci' in p,
      age=(ts(L[end])-ts(r)) if end>i else 0.0, age_lo=(ts(L[end-1])-ts(r)) if end-1>i else 0.0,
      thr=thr,tch=tch,lvl_dec=(lv[0]-min(lv)) if len(lv)>1 else None,
      m0=mid(r,s),mT=mid(L[end],s) if mid(L[end],s) is not None else None,
      m30=at(L,end,30,lambda r_:mid(r_,s)),fvT=pmod(L[end],s),fv0=pmod(r,s),tl=300-T(r),t0=ts(r))
    P.append(rec)
def rate(X): return f"{sum(x['fill'] for x in X)}/{len(X)} ({100*sum(x['fill'] for x in X)/max(1,len(X)):.0f}%)"
def med(v): v=sorted(v); return None if not v else v[len(v)//2]
print('placements',len(P),'fills',sum(x['fill'] for x in P),'cancels',sum(x['canc'] for x in P))
print('\n## A. fill rate by placement price vs own-side best bid at decision (ticks), winner/loser')
for lab,f in (('improve (>best bid, alone at top)',lambda x:x['rel'] is not None and x['rel']>0),('join best bid',lambda x:x['rel']==0),('below best bid',lambda x:x['rel'] is not None and x['rel']<0),('no book',lambda x:x['rel'] is None)):
  X=[x for x in P if f(x)]
  print(f"{lab:36s} n={len(X):3d} winner {rate([x for x in X if x['win']]):14s} loser {rate([x for x in X if not x['win']])}")
print('\n## B. live fills by 5 s grid evidence between placement and fill detection')
for wn in (True,False):
  F=[x for x in P if x['fill'] and x['win']==wn]
  c=collections.Counter('THROUGH' if x['thr'] else 'TOUCH_ONLY' if x['tch'] else 'NO_GRID_EVIDENCE' for x in F)
  c2=collections.Counter((('improve' if (x['rel'] or 0)>0 else 'join' if x['rel']==0 else 'below'), 'THR' if x['thr'] else 'TCH' if x['tch'] else 'NONE') for x in F)
  print('winner' if wn else 'loser ', len(F), dict(c), dict(c2))
  print('   detected in first step after placement (age<=~5-6 s):',sum(x['age']<=6.5 for x in F),' median age upper bound %.1fs lower %.1fs'%(med([x['age'] for x in F]),med([x['age_lo'] for x in F])))
print('\n## C. quote age (s, upper bound = fill-detect step) and cancel timing')
for lab,X in (('winner fills',[x for x in P if x['fill'] and x['win']]),('loser fills',[x for x in P if x['fill'] and not x['win']]),('winner cancels',[x for x in P if x['canc'] and x['win']]),('loser cancels',[x for x in P if x['canc'] and not x['win']])):
  a=sorted(x['age'] for x in X)
  print(f"{lab:15s} n={len(X):3d} age p25/50/75 = {a[len(a)//4] if a else '-'} / {med(a)} / {a[3*len(a)//4] if a else '-'}".replace("'",""))
print('\n## D. adverse selection vs stale quote vs queue (fills; mids own-side; FV = controller p)')
for wn in (True,False):
  F=[x for x in P if x['fill'] and x['win']==wn and x['m0'] is not None and x['mT'] is not None]
  dm=[x['mT']-x['m0'] for x in F]; post=[x['m30']-x['mT'] for x in F if x['m30'] is not None]
  stale=[x for x in F if x['fvT'] is not None and x['fvT']<x['px']]   # fill when own FV already below our price
  oldq=[x for x in F if x['age']>20]
  print(('winner' if wn else 'loser '),f"n={len(F)} mid drift place->fill mean {sum(dm)/max(1,len(dm)):+.3f}; fill->+30s {sum(post)/max(1,len(post)):+.3f}; FV<px at fill {len(stale)}; age>20s {len(oldq)}; px-mid0 mean {sum(x['px']-x['m0'] for x in F)/max(1,len(F)):+.3f}")
J=[x for x in P if x['rel']==0 and x['q0'] is not None]
print('join-best-bid queue ahead (incl our size? no: snapshot BEFORE our order) median shares: winner fill',med([x['q0'] for x in J if x['win'] and x['fill']]),'winner nofill',med([x['q0'] for x in J if x['win'] and not x['fill']]),'loser fill',med([x['q0'] for x in J if not x['win'] and x['fill']]),'loser nofill',med([x['q0'] for x in J if not x['win'] and not x['fill']]))
print('\n## E. conditional fill economics, chronological halves (per-contract settle value - px; real fills, inferred outcome, fee 0 maker)')
ws=sorted({x['w'] for x in P}); h=len(ws)//2
for nm,S_ in (('first half',set(ws[:h])),('second half',set(ws[h:]))):
  for lab,f in (('improve',lambda x:(x['rel'] or 0)>0),('join',lambda x:x['rel']==0),('below',lambda x:x['rel'] is not None and x['rel']<0)):
    X=[x for x in P if x['w'] in S_ and f(x)]; F=[x for x in X if x['fill']]
    e=sum(x['q']*((1 if x['win'] else 0)-x['px']) for x in F); qq=sum(x['q'] for x in F)
    print(f"{nm:11s} {lab:8s} placed {len(X):3d} fill {rate(X):12s} winshare of fills {sum(x['win'] for x in F)}/{len(F)}  $ {e:+.3f}  per ct {e/max(qq,1e-9):+.3f}")
print('\n## F. ticks below best bid at decision (rel) for fills with NO grid evidence vs non-fills')
for wn in (True,False):
  print('winner' if wn else 'loser ','NONE-fills',sorted(collections.Counter(x['rel'] for x in P if x['fill'] and x['win']==wn and not x['thr'] and not x['tch']).items()),
        ' non-fills',sorted(collections.Counter(x['rel'] for x in P if not x['fill'] and x['win']==wn).items()))
gaps=[ts(L[j])-ts(L[j-1]) for L,o,d in W.values() for j in range(1,len(L))]
print('STEP cadence median %.2fs p90 %.2fs'%(med(gaps),sorted(gaps)[int(.9*len(gaps))]))
# spread at decision for NONE fills
print('spread ticks at decision, winner NONE fills',med([x['spread'] for x in P if x['fill'] and x['win'] and not x['thr'] and not x['tch']]),'winner nonfills',med([x['spread'] for x in P if not x['fill'] and x['win']]))
print('\n## G. join-best-bid fills: per-window $ (real fills, inferred outcome), bootstrap')
import random;random.seed(1)
for lab,f in (('join',lambda x:x['rel']==0),('below',lambda x:x['rel'] is not None and x['rel']<0)):
  per=collections.defaultdict(float)
  for x in P:
    if f(x) and x['fill']: per[x['w']]+=x['q']*((1 if x['win'] else 0)-x['px'])
  v=list(per.values());bs=sorted(sum(random.choice(v) for _ in v) for _ in range(4000))
  print(lab,'windows',len(v),'>0',sum(a>0 for a in v),'total %+.3f boot95 [%+.3f,%+.3f]'%(sum(v),bs[100],bs[3900]))
