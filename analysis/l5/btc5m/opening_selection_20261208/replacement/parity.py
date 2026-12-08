import json,sys; sys.path.insert(0,'tools'); from sim import *
tapes=json.load(open(sys.argv[1])); rows=json.load(open(sys.argv[2]))
for stop in (180,240,285):
  for st in (True,False):
    agree=0;tot=0;out=[]
    for r in rows:
        if r['outcome'] not in('PAIRED','STRANDED') or r['w'] not in tapes: continue
        T=tapes[r['w']];T0=t0(r['w']); tf=fills(T,r['side'],r['px'],r['t'],T0+300,False) or r['t']
        o='DOWN' if r['side']=='UP' else 'UP'; tc=fills(T,o,round(CAP-r['px'],2),tf,T0+stop,st)
        pred='PAIRED' if tc else 'STRANDED'; tot+=1; agree+=pred==r['outcome']; out.append((r['w'],r['side'],r['px'],r['outcome'][0],pred[0]))
    print(stop,'strict' if st else 'optim',agree,'/',tot,[o for o in out if o[3]!=o[4]])
