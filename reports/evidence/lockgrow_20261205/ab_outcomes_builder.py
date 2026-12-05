import json,sys
from decimal import Decimal as D
inv={};settled={};lastmid={}
for l in open(sys.argv[1]):
    m=json.loads(l)['message']; t=m.split(' ')[0]
    try: j=json.loads(m[len(t)+1:])
    except Exception: continue
    mk=(j.get('market') or '')[-5:]
    if t=='L5_BTC5M_STEP':
        iv=inv.setdefault(mk,{'UP':[D(0),D(0)],'DOWN':[D(0),D(0)]})
        for s,q,p,o in j.get('fills') or []: iv[s][0]+=D(q); iv[s][1]+=D(q)*D(p)
        if j.get('bid') and j.get('ask'): lastmid[mk]=(D(j['bid'])+D(j['ask']))/2
    elif t=='L5_BTC5M_SESSION_REPORT' and j.get('settled_net_usd') is not None: settled.setdefault(mk,D(j['settled_net_usd']))
    elif t in ('L5_BTC5M_MIDWINDOW_SETTLEMENT','L5_BTC5M_PERSISTENT_WINDOW'):
        for s in (j.get('settlement') or {}).get('settled') or []: settled[s['market'][-5:]]=D(s['settlement_pnl'])
out={}
for mk,p in sorted(settled.items()):
    iv=inv.get(mk); c=iv['UP'][1]+iv['DOWN'][1]; pu=iv['UP'][0]-c; pd=iv['DOWN'][0]-c
    if abs(pu-pd)>D('0.00001'):
        w = True if abs(p-pu)<D('0.00001') else (False if abs(p-pd)<D('0.00001') else None); src='pnl'
    else:
        w = bool(lastmid.get(mk,D('0.5'))>D('0.5')); src='mid(heuristic)'
    out[mk]={'up_won':w,'src':src}
print(out)
json.dump(out,open(sys.argv[2],'w'),indent=1)
