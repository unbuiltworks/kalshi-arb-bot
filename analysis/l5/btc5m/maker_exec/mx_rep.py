import json,sys,collections,statistics as st
sys.path.insert(0,'/tmp/claude-0/s/528723647497/scratchpad')
from mx_orders import orders,ts
for f in sys.argv[1:]:
  R=json.load(open(f));O,W=orders(R)
  gaps=[];whys=collections.Counter();rest_block=0;n=0
  for w,L in W.items():
    for i,(t,r) in enumerate(L):
      for fl in r.get('fills') or []:
        side=fl[0];n+=1
        for t2,r2 in L[i+1:]:
          if (r2.get('t_in_window_s') or 0)>240: whys['<window_end>']+=1;break
          pl=[p for p in r2.get('placed') or [] if p[0]==side]
          if pl: gaps.append(t2-t);break
          ae=r2.get('accumulation_eval') or {}
          whys[str(ae.get('why'))[:40]]+=1
  print(f,'fills',n,'replenished',len(gaps),'median gap %.0fs'%(st.median(gaps) if gaps else -1))
  print(' blocking whys (step counts):',whys.most_common(8))
