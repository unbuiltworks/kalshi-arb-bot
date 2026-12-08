import json,glob,sys,datetime as dt
exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'arms.py')).read().split("ARMS={")[0])
SP=__import__('os').environ['L5_ACCUM_DATA']+'/'
files=sorted(glob.glob(SP+'campaign_1630/w1*.json')+glob.glob(SP+'campaign_1845/w1*.json'))
F={}
for f in files:
  for x in json.load(open(f))['deploy']:
    m=x['message']
    if not m.startswith('L5_BTC5M_STEP'): continue
    s=json.loads(m[14:]); w=s['market'][-5:]
    for fl in s.get('fills') or []:
      k=(w,fl[3]); 
      if k not in F: F[k]=(dt.datetime.fromisoformat(s['utc'].replace('Z','+00:00')).timestamp(),fl[0],float(fl[2]),float(fl[1]))
W={}
for (w,_),v in F.items(): W.setdefault(w,[]).append(v)
agree={True:0,False:0}; n=0
for w in sorted(W):
  L=sorted(W[w]); 
  if w not in WS: continue
  t1,s1,p1,q1=L[0]; live='PAIR' if len({x[1] for x in L})==2 else 'STRAND'
  o=other(s1); p2=round(CAP-p1,2); out=[]
  for st in (True,False):
    tc=sim.fills(T[w],o,p2,t1,sim.t0(w)+285,st); r='PAIR' if tc else 'STRAND'; out.append(r); agree[st]+= (r==live)
  n+=1; print(w,s1,p1,'live',live,'replay strict/optim',out)
print('windows',n,'agree strict',agree[True],'optim',agree[False])
