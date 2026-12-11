import json,glob,re
from decimal import Decimal as Dd
D='/root/.claude/projects/-home-user-kalshi-arb-bot/25810578-579e-58a1-b347-d472915aca64/tool-results/'
def allmsgs():
    out=[]
    for f in glob.glob(D+'*.txt'):
        try: d=json.load(open(f))
        except Exception: continue
        if not isinstance(d,dict) or 'deploy' not in d: continue
        for m in d['deploy']:
            if isinstance(m,dict) and 'message' in m: out.append((d.get('deploymentId'),m))
    return out
def windows():
    rep={};pnl={};outc={}
    for dep,m in allmsgs():
        msg=m['message']
        if ' ' not in msg: continue
        t,b=msg.split(' ',1)
        try: j=json.loads(b)
        except Exception: continue
        if t=='L5_BTC5M_SESSION_REPORT' and j.get('market'):
            k=j['market']
            old=rep.get(k)
            if old is None or len(json.dumps(j))>=len(json.dumps(old)): rep[k]=j
            sr=j.get('settle_recon') or {}
            if sr.get('outcome_own'): outc[k]=sr['outcome_own']
        if t=='L5_BTC5M_MIDWINDOW_SETTLEMENT':
            for s in (j.get('settlement') or {}).get('settled',[]): pnl[s['market']]=s.get('settlement_pnl')
        if t.startswith('L5_BTC5M_SETTLE_RECON') and j.get('market') and j.get('outcome_own'):
            outc[j['market']]=j['outcome_own']
    W=[]
    for k,j in sorted(rep.items()):
        bs=j.get('by_strategy') or {}
        if not bs: continue
        U=sum(Dd(v.get('up_qty') or 0) for v in bs.values()); Dn=sum(Dd(v.get('down_qty') or 0) for v in bs.values())
        C=sum(Dd(v.get('cost_total_usd') or 0) for v in bs.values())
        if U+Dn==0: continue
        o=outc.get(k)
        p=pnl.get(k)
        if o is None and p is not None and U!=Dn:
            o='UP' if Dd(p)==U-C else ('DOWN' if Dd(p)==Dn-C else None)
        fills=[]
        for od in j.get('orders') or []:
            fq=Dd(od.get('filled_qty') or 0)
            if fq>0:
                v=od.get('venue') or {}
                fills.append(dict(t=v.get('createTime') or '', tf=v.get('lastTransactTime') or '',side=od['side'],px=Dd(od['price']),q=fq))
        fsum={s:sum(f['q'] for f in fills if f['side']==s) for s in('UP','DOWN')}
        W.append(dict(m=k,o=o,U=U,D=Dn,C=C,pnl_log=p,bs=bs,fills=sorted(fills,key=lambda f:f['tf']),fills_ok=(fsum['UP']==U and fsum['DOWN']==Dn)))
    return W
