from qmodel import *
A=[o for o in ORD if o['w'] in T and 'best' in o]
cut=sorted(o['t0'] for o in A)[0]
tr=[o for o in A if o['w']<'1800z']; ho=[o for o in A if o['w']>='1800z']
def rej_pred(o): return round(o['px']-o['best'],2)>0
def full(S,alpha):
    M=[0,0,0,0]; E=0
    for o in S:
        lf=o['state']=='FILLED'
        p=False if rej_pred(o) else predict(o,alpha=alpha)
        M[2*lf+p]+=1
    return M
print('train orders',len(tr),'holdout',len(ho))
print('reject rule px>step best: train',[(o['state'],rej_pred(o)) for o in tr if rej_pred(o) or o['state']=='REJECTED'])
print('holdout',[(o['state'],rej_pred(o)) for o in ho if rej_pred(o) or o['state']=='REJECTED'])
for a in (0,0.001,0.01,0.03,0.1,0.3,1):
    print('alpha',a,'train',full(tr,a),'holdout',full(ho,a))
