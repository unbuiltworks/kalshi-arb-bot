from rep import *
LC=[]
for slug,r in REP.items():
    for o in r.get('orders') or []:
        v=o.get('venue') or {}
        if o.get('cancel_sent_at') and 'CANCEL' in (o.get('venue_state') or ''):
            x=A.ts(v.get('lastTransactTime'))-A.ts(o['cancel_sent_at'])
            if 0<x<2: LC.append(x)
LC.sort()
def windows():
    for camp,hh in camps.items():
        for h in hh:
            slug=f'cpc-btc-updown-5m-2026-12-08-{h}z'
            yield camp,slug
def orders(slug):
    rep=REP.get(slug) or {};os_=rep.get('orders') or [];out=[]
    for o in os_:
        v=o.get('venue') or {}
        tc=A.ts(v.get('createTime'));tl=A.ts(v.get('lastTransactTime')) or tc
        filled=float(o.get('filled_qty') or 0)
        held={'UP':0.0,'DOWN':0.0}
        for o2 in os_:
            q2=float(o2.get('filled_qty') or 0);t2=A.ts((o2.get('venue') or {}).get('lastTransactTime'))
            if o2 is not o and q2>0 and t2 is not None and t2<=tc: held[o2['side']]+=q2
        opp='DOWN' if o['side']=='UP' else 'UP'
        role='COMPLETION' if held[opp]>held[o['side']]+1e-9 else 'OPENING'
        out.append(dict(oid=o['venue_order_id'],side=o['side'],px=float(o['price']),q=float(o['qty']),filled=filled,
            tc=tc,tl=tl,rej='REJECT' in (o.get('venue_state') or ''),role=role))
    out.sort(key=lambda x:x['tc'] or 0)
    # FIFO completion assignment
    fills=[o for o in out if o['filled']>0]; fills.sort(key=lambda x:x['tl'])
    for o in fills: o['rem']=o['filled'];o['pairs']=[]
    for c in fills:
        if c['role']!='COMPLETION':continue
        need=c['filled']
        for op in fills:
            if op['role']=='OPENING' and op['side']!=c['side'] and op['tl']<=c['tl'] and op['rem']>1e-9 and need>1e-9:
                m=min(op['rem'],need);op['rem']-=m;need-=m;op['pairs'].append((c,m))
    return out
