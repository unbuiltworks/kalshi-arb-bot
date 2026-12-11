from attr import *
from decimal import Decimal as Dd
def pairing(w):
    q={'UP':[], 'DOWN':[]}
    for i,f in enumerate(w['fills']):
        f['i']=i; f['pairs']=[]; f['val']=Dd(0)
    for f in w['fills']:
        oth='DOWN' if f['side']=='UP' else 'UP'; rem=f['q']
        while rem>0 and q[oth]:
            lot=q[oth][0]; m=min(rem,lot[1])
            lot[0]['val']+=m*(1-lot[0]['px']-f['px']); lot[0]['pairs'].append((f['i'],m))
            f['completes']=f.get('completes',[])+[(lot[0]['i'],m)]
            lot[1]-=m; rem-=m
            if lot[1]==0: q[oth].pop(0)
        if rem>0: q[f['side']].append([f,rem])
    for s in q:
        for f,r in q[s]:
            f['resq']=r; f['val']+=r*((1 if w['o']==s else 0)-f['px'])
    return w
W2=[pairing(w) for w in W if w['o']]
def adds(): 
    for w in W2:
        for f in w['fills']:
            yield w,f
