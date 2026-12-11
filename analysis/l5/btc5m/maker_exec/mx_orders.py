import json,sys,datetime as dt,collections
ts=lambda s:dt.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
def own(r,side):
  b,a=r.get('bid'),r.get('ask')
  if b is None or a is None: return None
  b,a=float(b),float(a)
  return (b,a) if side=='UP' else (round(1-a,4),round(1-b,4))
def orders(R):
  O={};W=collections.defaultdict(list)
  for r in R:
    w=r['market'][-5:];t=ts(r['utc']);W[w].append((t,r))
    for side,px,q,oid in r.get('placed') or []:
      O[oid]=dict(w=w,side=side,px=float(px),q=float(q),t0=t,tin=r.get('t_in_window_s'),bo=own(r,side),fq=0.0,tf=None,tend=None,path=[])
    for oid in r.get('cancelled') or []:
      if oid in O and O[oid]['tend'] is None:O[oid]['tend']=t
    for side,q,px,oid in r.get('fills') or []:
      if oid in O:
        O[oid]['fq']+=float(q); O[oid]['tf']=O[oid]['tf'] or t
  for o in O.values():
    end=min(x for x in (o['tend'],o['tf'],o['t0']+400) if x)
    o['path']=[own(r,o['side']) for t,r in W[o['w']] if o['t0']<t<=end+1 and own(r,o['side'])]
  return list(O.values()),W
def classify(o):
  b,a=o['bo'] or (None,None)
  if b is None: return 'nobook'
  sp=round(a-b,2); d=round(o['px']-b,2)
  pos='join' if abs(d)<1e-9 else ('behind%d'%round(-d*100) if d<0 else 'improve%d'%round(d*100))
  return pos,sp
if __name__=='__main__':
  for f in sys.argv[1:]:
    R=json.load(open(f));O,W=orders(R)
    c=collections.defaultdict(lambda:[0,0,0.0])
    sp=collections.Counter()
    for o in O:
      k=classify(o); 
      if k=='nobook': continue
      pos,s=k; c[pos][0]+=1; c[pos][1]+=o['fq']>0; c[pos][2]+=(o['tf']-o['t0']) if o['tf'] else 0
      sp[(pos,'sp>1' if s>0.0101 else 'sp=1')]+=1
    print(f,len(O),'orders')
    for k,v in sorted(c.items()): print(' %-10s n=%3d filled=%3d rate=%.2f meanTTF=%.0fs'%(k,v[0],v[1],v[1]/v[0],v[2]/max(v[1],1)))
    print(' spread at placement',dict(sp))
