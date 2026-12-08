import json,glob,datetime as dt
exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'arms.py')).read().split("ARMS={")[0])
SP=__import__('os').environ['L5_ACCUM_DATA']+'/'
P=[];F={}
for f in sorted(glob.glob(SP+'campaign_1630/w1*.json')+glob.glob(SP+'campaign_1845/w1*.json')):
  for x in json.load(open(f))['deploy']:
    m=x['message']
    if not m.startswith('L5_BTC5M_STEP'): continue
    s=json.loads(m[14:]); w=s['market'][-5:]; t=dt.datetime.fromisoformat(s['utc']).timestamp()
    for p in s.get('placed') or []: P.append((w,t,p[0],float(p[1]),p[3]))
    for fl in s.get('fills') or []: F.setdefault(fl[3],t)
P=sorted(set(P),key=lambda r:r[1]); M={True:[0,0,0,0],False:[0,0,0,0]}
for i,(w,t,side,px,oid) in enumerate(P):
  if w not in WS: continue
  nxt=[r[1] for r in P[i+1:] if r[0]==w and r[2]==side]
  end=F.get(oid, nxt[0] if nxt else t+60); live=oid in F
  for st in (True,False):
    r=sim.fills(T[w],side,px,t-1,end+2,st) is not None
    M[st][2*live+r]+=1
for st in (True,False): print('strict' if st else 'optim','live0/rep0 %d live0/rep1 %d live1/rep0 %d live1/rep1 %d'%tuple(M[st]))
