import json,sys,collections,datetime as dt
OUT=json.load(open('outcomes.json'))
def T(s): return int(s.rsplit('-',1)[1])
for name in sys.argv[1:]:
    rows=[json.loads(l) for l in open(name+'.jsonl')]
    byw=collections.defaultdict(list)
    for x in rows:
        if x['type']=='TRADE' and x['slug'].startswith('btc-updown-5m-') and x['slug'] in OUT and T(x['slug'])<1794434400: byw[x['slug']].append(x)
    A=collections.defaultdict(lambda:[0,0.,0.,0])  # n,cost,pnl,wins
    def add(k,c,p,w): a=A[k]; a[0]+=1;a[1]+=c;a[2]+=p;a[3]+=w
    for s,f in byw.items():
        win='Up' if OUT[s]['op'][0]=='1' else 'Down'; t0=T(s); q={'Up':0.,'Down':0.}
        for x in sorted(f,key=lambda x:x['timestamp']):
            o=x['outcome']; oth='Down' if o=='Up' else 'Up'; w=o==win
            pnl=(x['size'] if w else 0)-x['usdc_size']
            role='OPEN' if q[o]==0 and q[oth]==0 else ('COMPLETE(lighter side)' if q[o]<q[oth] else 'EXTEND(heavier/equal side)')
            add(('role',role),x['usdc_size'],pnl,w)
            add(('px',f"{min(9,int(x['price']*10))/10:.1f}"),x['usdc_size'],pnl,w)
            add(('t',f"{min(5,max(0,(x['timestamp']-t0)//60))}m"),x['usdc_size'],pnl,w)
            if x['price']<=0.10: add(('cheap<=10c',role+(' late>=180s' if x['timestamp']-t0>=180 else ' early')),x['usdc_size'],pnl,w)
            q[o]+=x['size']
    print('\n==',name,'fill-level outcome P&L (payout if side won minus cost), no allocation')
    for k in sorted(A): n,c,p,w=A[k]; print(f"  {k[0]:11s} {k[1]:34s} fills {n:6d} cost {c:10.0f} pnl {p:9.0f} ROI {100*p/c:6.1f}% winrate {w/n:.1%}")
