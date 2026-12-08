import json,sys,collections,statistics as st,datetime as dt
name=sys.argv[1]; OUT=json.load(open('outcomes.json'))
rows=[json.loads(l) for l in open(name+'.jsonl')]
W=collections.defaultdict(lambda:{'f':[],'m':[],'r':[]}); misc=collections.Counter()
for x in rows:
    s=x['slug']
    if x['type'] in('MAKER_REBATE','TAKER_REBATE','REWARD'): misc[x['type']]+=x['usdc_size']; continue
    if not s.startswith('btc-updown-5m-'): continue
    w=W[s]
    if x['type']=='TRADE': w['f'].append(x)
    elif x['type']=='MERGE': w['m'].append(x)
    elif x['type']=='REDEEM': w['r'].append(x)
LO=int(sys.argv[2]); HI=int(sys.argv[3])  # window start range (inclusive/exclusive)
res=[]
for s,w in W.items():
    T=int(s.rsplit('-',1)[1])
    if not (LO<=T<HI) or not w['f'] or s not in OUT: continue
    o=OUT[s]; win='Up' if o['op'][0]=='1' else 'Down'
    f=sorted(w['f'],key=lambda x:x['timestamp'])
    q={'Up':0.,'Down':0.}; c={'Up':0.,'Down':0.}
    both_t=None; heavy_max=0; imb=0
    for x in f:
        q[x['outcome']]+=x['size']; c[x['outcome']]+=x['usdc_size']
        if both_t is None and q['Up']>0 and q['Down']>0: both_t=x['timestamp']
        heavy_max=max(heavy_max,q['Up'],q['Down']); imb=max(imb,abs(q['Up']-q['Down']))
    M=min(q.values()); H='Up' if q['Up']>=q['Down'] else 'Down'; L='Down' if H=='Up' else 'Up'
    au={k:(c[k]/q[k] if q[k] else 0) for k in q}
    mcost=M*(au['Up']+au['Down']); R=q[H]-M; rcost=R*au[H]
    cost=c['Up']+c['Down']
    matched=M-mcost; resid=(R if win==H else 0)-rcost
    net_model=q[win]-cost
    merged=sum(x['size'] for x in w['m']); redeemed=sum(x['usdc_size'] for x in w['r'])
    net_obs=merged+redeemed-cost
    first=f[0]; op_side=first['outcome']
    # late cheap opposite buys: price<=0.10, ts>=T+180, on the side lighter BEFORE the buy
    qq={'Up':0.,'Down':0.}; late=[]
    for x in f:
        o2='Down' if x['outcome']=='Up' else 'Up'
        if 0.01<=x['price']<=0.10 and x['timestamp']>=T+180 and qq[x['outcome']]<qq[o2]:
            late.append(x)
        qq[x['outcome']]+=x['size']
    lc=sum(x['usdc_size'] for x in late); lp=sum(x['size'] for x in late if x['outcome']==win)
    mts=[x['timestamp'] for x in w['m']]
    res.append(dict(s=s,T=T,win=win,n=len(f),cost=cost,qU=q['Up'],qD=q['Down'],M=M,R=R,H=H,matched=matched,resid=resid,
      net=net_model,net_obs=net_obs,merged=merged,redeemed=redeemed,both=q['Up']>0 and q['Down']>0,
      both_dt=(both_t-first['timestamp']) if both_t else None,heavy_max=heavy_max,imb=imb,
      op=op_side,op_won=op_side==win,op_px=first['price'],t0=first['timestamp']-T,tl=f[-1]['timestamp']-T,
      sizes=[x['size'] for x in f],usd=[x['usdc_size'] for x in f],px=[x['price'] for x in f],
      dts=[x['timestamp']-T for x in f],late_cost=lc,late_pay=lp,late_n=len(late),
      merge_lag=[m-T-300 for m in mts],merge_n=len(mts),heavy_won=H==win))
json.dump(dict(res=res,misc=misc),open(name+'_recon.json','w'))
print(name,len(res))
