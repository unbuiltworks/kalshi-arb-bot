import pickle,numpy as np
def ok(r,ks): return all(r.get(k) is not None for k in ks)
import math,collections
exec(open('t1an.py').read().split("BM=[r for r")[0].split("BO,POP=pickle")[0]+open('t1an.py').read().split("# --- regression with window-clustered SE")[1].split("random_sub=")[0])
MOD,POP,LIVE=pickle.load(open('t1ours.pkl','rb'))
for r in MOD+LIVE: r['who']='B'   # 'B' indicator = our fills here
print('| conditioning | ours(model) train | ours(model) holdout | ours(live, pooled) |\n|---|---|---|---|')
for lab,spec in (('raw','B'),('+(e)','Be'),('+(b)','Beb'),('+(a)','Beba')):
    c=[]
    for S in ([r for r in MOD if not r['hold']]+[r for r in POP if not r['hold']],[r for r in MOD if r['hold']]+[r for r in POP if r['hold']],LIVE+POP):
        co,n,_,_=ols(S,'mm5',spec); c.append('%+.4f ± %.4f'%co['Bosona'])
    print(f'| {lab} | '+' | '.join(c)+' |')
