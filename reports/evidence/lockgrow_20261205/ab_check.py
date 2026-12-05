import json,sys
from decimal import Decimal as D
files=[l.strip() for l in open(sys.argv[1]) if l.strip()]
extra=sys.argv[2:]  # optional extra json strings files
seen=set(); rows=[]
for f in files:
    d=json.load(open(f))
    for e in d['deploy']:
        k=(e['timestamp'],e['message'][:200])
        if k in seen: continue
        seen.add(k); rows.append(e)
rows.sort(key=lambda e:e['timestamp'])
inv={}; rec={}; viol=[]; labs={}; reports={}; settled={}; blocked=[]
EPS=D('0.0000001')
def I(m): return inv.setdefault(m,{'UP':[D(0),D(0)],'DOWN':[D(0),D(0)]})
for e in rows:
    m=e['message']; lab=m.split(' ',1)[0]; ts=e['timestamp'][11:19]
    labs[lab]=labs.get(lab,0)+1
    try: j=json.loads(m.split(' ',1)[1])
    except Exception:
        if 'Error' in m or 'Traceback' in m or 'RECOVERY' in m: viol.append((ts,'RAW',m[:200]))
        continue
    full=j.get('market') or ''
    mk=full[-5:]
    if full and not ('cpc-btc-updown-5m-2026-12-05-1500z'<=full<='cpc-btc-updown-5m-2026-12-05-1655z') and lab not in ('L5_BTC5M_PERSISTENT_WINDOW','L5_BTC5M_MIDWINDOW_SETTLEMENT'): continue
    if lab=='L5_BTC5M_STEP':
        iv=I(mk)
        for s,q,p,oid in (j.get('fills') or []):
            iv[s][0]+=D(q); iv[s][1]+=D(q)*D(p)
        why=j.get('why') or ''
        if 'RECOVERY_ERROR' in why or 'HISTORY_UNREADABLE' in why: viol.append((ts,mk,'O5',why))
        if j.get('halted_reason'): viol.append((ts,mk,'HALT',j.get('halted_reason')))
        if j.get('arming_refusal'): viol.append((ts,mk,'ARMREF',j.get('arming_refusal')))
        for s,p,q,oid in (j.get('placed') or []):
            p=D(p); o='UP' if s=='DOWN' else 'DOWN'
            if why=='RECOVERY_MAKER':
                rec.setdefault(mk,[]).append((ts,s,p,q,oid))
                # lower-outcome side
                cu=iv['UP'][1]+iv['DOWN'][1]
                pu=iv['UP'][0]-cu; pd=iv['DOWN'][0]-cu
                low='UP' if pu<pd else ('DOWN' if pd<pu else None)
                if s!=low: viol.append((ts,mk,'O2-side',s,low,str(pu),str(pd)))
                continue
            if iv[o][0]>iv[s][0] and iv[o][0]>0:
                avg=iv[o][1]/iv[o][0]
                # completion check vs light side: only qty up to the deficit is completion
                if p+avg>D('0.96')+EPS:
                    viol.append((ts,mk,'O3?',s,str(p),'heavy_avg',str(round(avg,4)),'sum',str(round(p+avg,4)),why))
        # O1 filled-state caps
        cu=iv['UP'][1]+iv['DOWN'][1]
        for s in ('UP','DOWN'):
            if iv[s][1]>D('0.30')+EPS: viol.append((ts,mk,'O1-side',s,str(iv[s][1])))
        if cu>D('0.55')+EPS: viol.append((ts,mk,'O1-agg',str(cu)))
        wl=cu-min(iv['UP'][0],iv['DOWN'][0])
        if wl>D('0.20')+EPS: viol.append((ts,mk,'O1-winloss',str(wl)))
    elif lab=='L5_BTC5M_SESSION_REPORT':
        reports[mk]=j
        #: a window that settles before its own report is booked only here
        if j.get('settled_net_usd') is not None and mk not in settled:
            settled[mk]=j.get('settled_net_usd')
    elif lab=='L5_BTC5M_MIDWINDOW_SETTLEMENT' or lab=='L5_BTC5M_PERSISTENT_WINDOW':
        for s_ in ((j.get('settlement') or {}).get('settled') or []):
            settled[s_['market'][-5:]]=s_.get('settlement_pnl')
        for u in ((j.get('settlement') or {}).get('unreadable') or []): viol.append((ts,mk,'SETTLE_UNREADABLE',u))
    elif lab=='L5_BTC5M_SETTLEMENT_RECOVERY':
        #: boot-time GET-only recovery books windows still pending at disarm
        for s_ in (j.get('recovered') or []):
            if s_.get('settlement_pnl') is not None and s_['market'][-5:] not in settled:
                settled[s_['market'][-5:]]=s_.get('settlement_pnl')
    elif lab=='L5_BTC5M_BLOCKED':
        blocked.append((ts,mk,j.get('reason')))
    elif lab not in ('L5_BTC5M_CLOSE','L5_BTC5M_START'):
        pass
for k,v in rec.items():
    if len(v)>1: viol.append((k,'O2-count',len(v)))
print('labels',labs)
print('blocked',blocked[-10:],len(blocked))
print('recovery',{k:[(a,b,str(c),d) for a,b,c,d,_ in v] for k,v in rec.items()})
print('settled',settled)
for mk,v in sorted(inv.items()):
    cu=v['UP'][1]+v['DOWN'][1]
    print(mk,'UP',v['UP'][0],round(v['UP'][1],4),'DOWN',v['DOWN'][0],round(v['DOWN'][1],4),'payoff U/D',round(v['UP'][0]-cu,4),round(v['DOWN'][0]-cu,4))
for mk,r in sorted(reports.items()):
    bs=r.get('by_strategy') or {}
    rk=r.get('recovery_by_kind')
    print('REPORT',mk,'armed',r.get('transport_armed'),'sub',r.get('submitted'),'filled',r.get('filled_orders'),'cost',r.get('fills_cost_usd'),'close',(r.get('close') or {}).get('clean'),'ras',(r.get('reconcile_after_settlement') or {}).get('agrees'),'unc',r.get('submit_uncertain'),
          'strat',{k:(x.get('payoff_if_up_usd'),x.get('payoff_if_down_usd')) for k,x in bs.items()},'rbk',None if rk is None else {k:(x.get('filled_qty'),x.get('filled_cost_usd'),[o.get('class') for o in x.get('orders',[])]) if isinstance(x,dict) and 'orders' in x else x for k,x in rk.items()})
print('VIOLATIONS',len(viol))
for v in viol: print('  ',v)
# ---- outcomes, recovery campaign guard mirror, settled vs venue outcome
import os
cf=os.path.join(os.path.dirname(os.path.abspath(__file__)),'ab_outcomes.json')
oc=json.load(open(cf)) if os.path.exists(cf) else {}
net=D(0); rec_rows=[]
for mk,v in sorted(rec.items()):
    for ts,s,p,q,oid in v:
        # filled qty from fills on that order id
        fq=D(0)
        for e in rows:
            m=e['message']
            if oid in m and m.startswith('L5_BTC5M_STEP'):
                j=json.loads(m.split(' ',1)[1])
                for fs,qq,pp,o2 in (j.get('fills') or []):
                    if o2==oid: fq+=D(qq)
        c=fq*p
        w=oc.get(mk,{}).get('up_won')
        pay=(fq if ((s=='UP')==w) else D(0)) if isinstance(w,bool) else D(0)
        net+=pay-c; rec_rows.append((mk,s,str(p),str(fq),'won' if isinstance(w,bool) and (s=='UP')==w else ('lost' if isinstance(w,bool) else 'UNSETTLED'),str(pay-c)))
print('recovery legs',rec_rows)
print('recovery campaign locked_loss (mirror)',max(D(0),-net),'limit 0.20')
tot=D(0)
for mk,v in sorted(inv.items()):
    w=oc.get(mk,{}).get('up_won')
    if not isinstance(w,bool): continue
    cu=v['UP'][1]+v['DOWN'][1]; po=(v['UP'][0] if w else v['DOWN'][0])-cu; tot+=po
    sp=settled.get(mk)
    flag='' if sp is None or abs(D(sp)-po)<D('0.000001') else ' MISMATCH'
    print('settle',mk,'UP' if w else 'DOWN','ours',round(po,6),'lane',sp,flag)
print('campaign settled sum (venue outcomes)',round(tot,6))
# ---- by A/B arm (slug parity: odd 5-minute index -> B)
def arm(mk):
    h,mi=int(mk[:2]),int(mk[2:4]); return 'B' if ((h*60+mi)//5)%2 else 'A'
for A in ('A','B'):
    ms=[m for m in sorted(set(inv)|set(settled)) if arm(m)==A]
    sp=[D(str(settled[m])) for m in ms if settled.get(m) is not None]
    print('ARM',A,'windows_with_activity',len([m for m in ms if m in inv]),'lane_settled_sum',sum(sp),'losing',sum(1 for x in sp if x<0),
          'filled_cost',sum(inv[m]['UP'][1]+inv[m]['DOWN'][1] for m in ms if m in inv))
