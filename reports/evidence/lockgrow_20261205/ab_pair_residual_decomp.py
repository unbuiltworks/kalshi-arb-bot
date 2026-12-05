import json,sys
from decimal import Decimal as D
win={'1500z':'D','1505z':'D','1510z':'D','1515z':'U','1520z':'U','1525z':'U','1530z':'D','1535z':'D','1540z':'U','1545z':'D','1550z':'D','1555z':'D','1600z':'U','1605z':'D','1610z':'D','1615z':'U','1620z':'U','1625z':'D','1630z':'D','1635z':'U','1640z':'U','1645z':'U','1650z':'D','1655z':'U'}
inv={}
for l in open(sys.argv[1]):
    m=json.loads(l)['message']
    if not m.startswith('L5_BTC5M_STEP'): continue
    j=json.loads(m[14:]); mk=j['market'][-5:]
    if mk not in win: continue
    iv=inv.setdefault(mk,{'UP':[D(0),D(0)],'DOWN':[D(0),D(0)]})
    for s,q,p,oid in (j.get('fills') or []): iv[s][0]+=D(q); iv[s][1]+=D(q)*D(p)
arm=lambda k:'B' if ((int(k[:2])*60+int(k[2:4]))//5)%2 else 'A'
agg={}
for k,iv in sorted(inv.items()):
    qu,cu=iv['UP']; qd,cd=iv['DOWN']; au=cu/qu if qu else D(0); ad=cd/qd if qd else D(0)
    q=min(qu,qd); pair=q*(1-au-ad)
    if qu>qd: h,ex,ah,hw='UP',qu-qd,au,win[k]=='U'
    elif qd>qu: h,ex,ah,hw='DOWN',qd-qu,ad,win[k]=='D'
    else: h,ex,ah,hw='=',D(0),D(0),False
    res=ex*((1 if hw else 0)-ah)
    a=agg.setdefault(arm(k),[D(0),D(0),D(0),D(0),0,0])
    a[0]+=pair; a[1]+=res; a[2]+=ex*ah; a[3]+=ex*(1-ah) if True else 0; a[4]+=1 if ex else 0; a[5]+=1 if (ex and hw) else 0
    print(k,arm(k),'pair_q',q,'pair_cost',round(au+ad,4),'pair_pnl',round(pair,4),'heavy',h,'excess',ex,'avg',round(ah,3),'won' if hw else ('lost' if ex else ''),'res',round(res,4))
for A,a in sorted(agg.items()): print('ARM',A,'pair_pnl',round(a[0],4),'residual_pnl',round(a[1],4),'residual_cost',round(a[2],4),'unbalanced',a[4],'heavy_won',a[5],'expected_heavy_wins(sum avg px)',)
