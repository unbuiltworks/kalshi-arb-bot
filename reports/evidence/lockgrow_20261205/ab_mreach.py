import json,sys
from decimal import Decimal as D
st={'1500z': '-0.007200', '1505z': '0.01400', '1510z': '0.005600', '1515z': '0.003600', '1520z': '0.013100', '1525z': '0.011300', '1530z': '-0.000200', '1535z': '-0.009800', '1540z': '0.001500', '1545z': '-0.010000', '1550z': '-0.019800', '1555z': '-0.020800', '1600z': '0.027900', '1605z': '-0.009600', '1610z': '-0.011600', '1615z': '-0.006600', '1620z': '-0.005600', '1625z': '-0.012800', '1630z': '-0.01800', '1635z': '-0.016800', '1640z': '-0.018300', '1645z': '0.004700', '1650z': '-0.009500','1655z':'-0.015600'}
inv={}; M={}; fills={}
for l in open(sys.argv[1]):
    m=json.loads(l)['message']
    if not m.startswith('L5_BTC5M_STEP'): continue
    j=json.loads(m[14:]); mk=(j.get('market') or '')[-5:]
    if mk not in st: continue
    iv=inv.setdefault(mk,{'UP':[D(0),D(0)],'DOWN':[D(0),D(0)]})
    for s,q,p,oid in (j.get('fills') or []):
        iv[s][0]+=D(q); iv[s][1]+=D(q)*D(p); fills[mk]=fills.get(mk,0)+1
        c=iv['UP'][1]+iv['DOWN'][1]; f=min(iv['UP'][0],iv['DOWN'][0])-c
        M[mk]=max(M.get(mk,D('-9')),f)
arm=lambda k:'B' if ((int(k[:2])*60+int(k[2:4]))//5)%2 else 'A'
out={}
for A in 'AB':
    ks=[k for k in st if arm(k)==A]
    reached=[k for k in ks if M.get(k,D(-9))>=D('0.01')]
    lockpos=[k for k in ks if M.get(k,D(-9))>0]
    gb=[M[k]-D(st[k]) for k in reached]
    kept=[k for k in reached if D(st[k])>0]
    final_floor=[]
    for k in ks:
        iv=inv[k]; c=iv['UP'][1]+iv['DOWN'][1]; final_floor.append(min(iv['UP'][0],iv['DOWN'][0])-c)
    print(A,'n',len(ks),'fills',sum(fills.get(k,0) for k in ks),'M>0',len(lockpos),'M>=0.01',len(reached),'kept_positive',len(kept),
          'sumM_reached',sum(M[k] for k in reached),'giveback_sum',sum(gb),'max_giveback',max(gb) if gb else None,
          'final_floor_sum',round(sum(final_floor),6),'settled',sum(D(st[k]) for k in ks))
    for k in ks: print('  ',k,'M',M.get(k),'settled',st[k],'ff',round(min(inv[k]['UP'][0],inv[k]['DOWN'][0])-inv[k]['UP'][1]-inv[k]['DOWN'][1],4))
