import json,sys
from decimal import Decimal as D
sys.path.insert(0,'.')
from src import pmus_rn1_marginal_inv as MI
S=sys.argv[1] if len(sys.argv)>1 else './'
L=[json.loads(l.split(' ',1)[1]) for l in open(S+'rn1q.txt')]
def P(o):
    pr=(o.get('directional') or {}).get('prob') or {}
    return D(pr['p']) if pr.get('p') else None
last={}; INV=D('0.01'); res={}; n=0; flat=0
for r in sorted(L,key=lambda r:r['t']):
    last[r['slug']]=r
    pre=(r.get('trading_first') or {}).get('pre_reward_edge') or {}
    for sd in ('YES','NO'):
        e=pre.get(sd)
        if not e or 'adaptive' not in e: continue
        ad=e['adaptive']; pos={k:D(v) for k,v in r['pos'].items()}
        base=D(ad['base'])+D(ad['unc'])+D(ad['vol']); te=D(e['trading_edge'])
        p=P(r) or D(e['fair_conservative'])
        oth=[(P(o),MI.conservative_net(D(o['pos']['YES']),D(o['pos']['NO']))) for s,o in last.items() if s!=r['slug']]
        oth=[x for x in oth if x[1]>0]
        n+=1; flat+=pos['YES']==pos['NO']
        for q in (2,5):
            ot='NO' if sd=='YES' else 'YES'
            ra=base+INV*max(D(0),pos[sd]+q-pos[ot])
            rb=base+MI.charge(sd,D(q),pos,p,oth,D('0.01'),INV)['charge']
            k=res.setdefault(q,[0,0,0,0]); k[0]+=te>=ra; k[1]+=te>=rb; k[2]+=float(ra); k[3]+=float(rb)
print('side-evals',n,'flat',flat, L[0]['t'][:19],L[-1]['t'][:19], sorted(set(r['slug'] for r in L)))
for q in (2,5):
    k=res[q]; print('q',q,'executable a',k[0],'b',k[1],'mean required a %.4f b %.4f'%(k[2]/n,k[3]/n))
