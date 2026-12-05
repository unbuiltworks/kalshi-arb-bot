import json,collections
O=json.load(open('r1_outcomes.json'))
rep={};steps=collections.defaultdict(list)
for fn in open('r1_logfiles.txt').read().split():
    t=open(fn).read()
    ms=[d['message'] for d in json.loads(t)['deploy']] if t.lstrip().startswith('{"scope') else [json.loads(l)['message'] for l in t.splitlines() if l.strip()]
    for m in ms:
        lab,_,b=m.partition(' ')
        if lab=='L5_BTC5M_SESSION_REPORT':
            j=json.loads(b);mk=j.get('market','')
            if '2026-12-05-0' in mk and '0230z'<=mk[-5:]<='0425z': rep[mk[-5:]]=j
        elif lab=='L5_BTC5M_STEP':
            j=json.loads(b);mk=j.get('market','')
            if '2026-12-05-0' in mk and '0230z'<=mk[-5:]<='0425z': steps[mk[-5:]].append(j)
lane_settle={'0425z':'-0.010100'}
T=collections.Counter();rows=[]
for w in sorted(rep):
    j=rep[w];o=O.get(w) or O.get('cpc-btc-updown-5m-2026-12-05-'+w)
    upw=o['up_won'] if isinstance(o,dict) else o
    rk=(j.get('recovery_by_kind') or {}).get('MAKER') or {}
    rq=float(rk.get('filled_qty') or 0);rc=float(rk.get('filled_cost_usd') or 0)
    rside=[x['side'] for x in rk.get('orders',[])]
    rleg=0.0
    if rq>0: rleg=rq*(1.0 if (rside[0]=='UP')==upw else 0.0)-rc
    st=json.loads(json.dumps(j['by_strategy']['STRADDLE']))
    win_pay=float(st['payoff_if_up_usd' if upw else 'payoff_if_down_usd'])
    drops=sum(len((s.get('sizing') or {}).get('dropped_places') or []) for s in steps[w])
    ss=sorted(steps[w],key=lambda s:s['utc']);peak=max((float((s.get('account') or {}).get('own_usd') or 0) for s in ss),default=0)
    ww=any(False for _ in [])
    rows.append((w,'UP' if upw else 'DOWN',win_pay,float(j['fills_cost_usd']),j['submitted'],j['filled_orders'],len(rk.get('orders',[])),rq,rc,rleg,peak))
    T['ww']+=bool(st.get('win_win'));T['locked_pos']+=float(st['locked_floor_usd'])>0
    T['net']+=win_pay or 0;T['cost']+=float(j['fills_cost_usd']);T['rleg']+=rleg;T['rq']+=rq;T['rec_orders']+=len(rk.get('orders',[]));T['rec_filled']+=rq>0;T['peak']=max(T['peak'],peak)
    T['pos']+=(win_pay or 0)>0;T['neg']+=(win_pay or 0)<0
print('win outcome settled fills_cost submitted filled rec_orders rec_qty rec_cost rec_leg_settled peak_own_usd')
for r in rows: print('%s %-4s %+.4f %.4f %3s %3s %d %.2f %.4f %+.4f %.4f'%r)
print(dict(T))
print('keys by_strategy',list(rep['0230z']['by_strategy']['STRADDLE'].keys()))
