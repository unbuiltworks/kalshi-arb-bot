import json,collections,time,sys
R=[json.loads(l) for l in open(sys.argv[1])]
by=collections.defaultdict(list)
for r in R: by[r['slug']].append(r)
q=lambda xs,p: sorted(xs)[min(len(xs)-1,int(p*len(xs)))] if xs else None
out={}
for s,rs in by.items():
    rs.sort(key=lambda r:r['t'])
    us=[r for r in rs if r['dec'].get('usable') and 'edge' in r['dec']]
    E=[float(r['dec']['edge']) for r in us]; RT=[float(r['dec']['rt']) for r in us]
    ok=[r for r in us if r['dec'].get('ok')]
    o={'n':len(rs),'usable':len(us),'minutes':round((rs[-1]['t']-rs[0]['t'])/60,1),
       'edge_p50_p90_p99_max':[round(q(E,p),4) for p in (.5,.9,.99,1.0)],'rt_max':round(max(RT),4) if RT else None,
       'edge_ge_3c':sum(e>=0.03 for e in E),'edge_ge_2c':sum(e>=0.02 for e in E),'rule_pass':len(ok),
       'rule_pass_times':[time.strftime('%H:%M:%S',time.gmtime(r['t'])) for r in ok][:20],
       'pm_spread_p50':q([float(r['pm']['ask'])-float(r['pm']['bid']) for r in rs],.5),
       'price_range':[min(float(r['pm']['bid']) for r in rs),max(float(r['pm']['ask']) for r in rs)],
       'fetch_lat_pm_p50':q([r['lat'][0] for r in rs],.5),'fetch_lat_intl_p50':q([r['lat'][1] for r in rs],.5)}
    # lead/lag: intl mid change -> pmus mid change same direction
    im=lambda r:(float(r['intl']['bid'])+float(r['intl']['ask']))/2; pmid=lambda r:(float(r['pm']['bid'])+float(r['pm']['ask']))/2
    lags=[];pend=None
    for a,b in zip(rs,rs[1:]):
        di=im(b)-im(a); dp=pmid(b)-pmid(a)
        if pend is None and abs(di)>=0.01 and dp==0: pend=(b['t'],di)
        elif pend and dp!=0:
            lags.append(round(b['t']-pend[0],1)); pend=None
    o['intl_move_then_pmus_move_lag_s']={'n':len(lags),'p50':q(lags,.5),'p90':q(lags,.9)}
    # episodes edge>=2c durations
    ep=[];cur=None
    for r in us:
        e=float(r['dec']['edge'])
        if e>=0.02: cur=[r['t'],r['t'],e] if cur is None else [cur[0],r['t'],max(cur[2],e)]
        elif cur: ep.append(cur); cur=None
    if cur: ep.append(cur)
    o['episodes_edge_ge_2c']=[(time.strftime('%H:%M:%S',time.gmtime(a)),round(b-a+1,1),round(m,4)) for a,b,m in ep]
    out[s]=o
print(json.dumps(out,indent=1))
json.dump(out,open(sys.argv[1]+'.summary.json','w'),indent=1)
