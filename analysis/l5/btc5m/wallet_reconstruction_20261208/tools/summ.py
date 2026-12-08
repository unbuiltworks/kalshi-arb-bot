import json,sys,statistics as st,collections,datetime as dt
def pct(a,p):
    a=sorted(a); return a[min(len(a)-1,int(p*len(a)))] if a else None
for name in sys.argv[1:]:
    d=json.load(open(name+'_recon.json')); r=d['res']; m=d['misc']
    lo=min(x['T'] for x in r); hi=max(x['T'] for x in r)
    avail=(hi-lo)//300+1
    S=lambda k,rr=r: sum(x[k] for x in rr)
    print(f"\n== {name}: windows traded {len(r)} of {avail} available ({dt.datetime.utcfromtimestamp(lo)}..{dt.datetime.utcfromtimestamp(hi)})")
    print(f" cost {S('cost'):.0f} net_model {S('net'):.2f} net_obs(merge+redeem-cost) {S('net_obs'):.2f} matched {S('matched'):.2f} resid {S('resid'):.2f} merged {S('merged'):.0f} redeemed {S('redeemed'):.0f}")
    gap=[x['net_obs']-x['net'] for x in r]; print(f" obs-model gap: sum {sum(gap):.2f} median {st.median(gap):.3f} |gap|>1: {sum(abs(g)>1 for g in gap)}")
    print(f" wallet-wide rebates/rewards (all markets): {dict((k,round(v,2)) for k,v in m.items())}")
    nets=[x['net'] for x in r]; w=[n for n in nets if n>0]; l=[n for n in nets if n<=0]
    print(f" per traded window: mean {st.mean(nets):.2f} median {st.median(nets):.2f} win {len(w)} avg {st.mean(w):.2f} loss {len(l)} avg {st.mean(l):.2f} p1 {pct(nets,.01):.1f} p5 {pct(nets,.05):.1f} p95 {pct(nets,.95):.1f} p99 {pct(nets,.99):.1f} min {min(nets):.1f} max {max(nets):.1f}; per available window {sum(nets)/avail:.2f}")
    print(f" ROI on cost {100*S('net')/S('cost'):.2f}%  both-sides {sum(x['both'] for x in r)/len(r):.1%}  matched share of qty {S('M')/max(1,S('M')+S('R')):.1%}  heavy-side won {sum(x['heavy_won'] for x in r if x['R']>0)/max(1,sum(x['R']>0 for x in r)):.1%}")
    ow=[x for x in r if x['op_won']]; ol=[x for x in r if not x['op_won']]
    for lab,g in (('opening side WON (favourable)',ow),('opening side LOST (adverse)',ol)):
        print(f"  {lab}: n {len(g)} net {S('net',g):.0f} mean {st.mean([x['net'] for x in g]):.2f} matched {S('matched',g):.0f} resid {S('resid',g):.0f} both {sum(x['both'] for x in g)/len(g):.0%} med cost {st.median([x['cost'] for x in g]):.0f}")
    lc=S('late_cost'); lp=S('late_pay'); ln=S('late_n')
    print(f" late cheap (1-10c, >=180s, lighter side) buys: fills {ln} in {sum(x['late_n']>0 for x in r)} windows cost {lc:.2f} payout {lp:.2f} incr net {lp-lc:.2f} ROI {100*(lp-lc)/max(lc,1e-9):.1f}% hit-windows {sum(1 for x in r if x['late_n'] and x['late_pay']>0)}")
    sz=[s for x in r for s in x['sizes']]; usd=[s for x in r for s in x['usd']]; dts=[s for x in r for s in x['dts']]
    print(f" fills {len(sz)} per window med {st.median([x['n'] for x in r])} p90 {pct([x['n'] for x in r],.9)}; size sh p10/50/90 {pct(sz,.1)}/{pct(sz,.5)}/{pct(sz,.9)}; usd p50/p90 {pct(usd,.5):.2f}/{pct(usd,.9):.2f}")
    print(f" fill time rel window start s: p5 {pct(dts,.05)} p25 {pct(dts,.25)} p50 {pct(dts,.5)} p75 {pct(dts,.75)} p95 {pct(dts,.95)} share before start {sum(t<0 for t in dts)/len(dts):.1%} share last 60s {sum(240<=t<300 for t in dts)/len(dts):.1%} after end {sum(t>=300 for t in dts)/len(dts):.1%}")
    pxb=collections.Counter(min(9,int(p*10)) for x in r for p in x['px']); print(" price deciles share:", {f"{k/10:.1f}":round(v/len(sz),3) for k,v in sorted(pxb.items())})
    print(f" first fill t0 med {st.median([x['t0'] for x in r])}; time to both sides med {st.median([x['both_dt'] for x in r if x['both_dt'] is not None])}s; heavy-side max shares p50/p90/p99 {pct([x['heavy_max'] for x in r],.5):.0f}/{pct([x['heavy_max'] for x in r],.9):.0f}/{pct([x['heavy_max'] for x in r],.99):.0f}; max imbalance p50/p90/p99 {pct([x['imb'] for x in r],.5):.0f}/{pct([x['imb'] for x in r],.9):.0f}/{pct([x['imb'] for x in r],.99):.0f}; cost p50/p90/max {pct([x['cost'] for x in r],.5):.0f}/{pct([x['cost'] for x in r],.9):.0f}/{max(x['cost'] for x in r):.0f}")
    ml=[l for x in r for l in x['merge_lag']]
    print(f" merges {len(ml)} in {sum(x['merge_n']>0 for x in r)} windows; lag after window end s p10/50/90 {pct(ml,.1)}/{pct(ml,.5)}/{pct(ml,.9)}; before end {sum(l<0 for l in ml)/max(1,len(ml)):.1%}; merged/M {S('merged')/max(1,S('M')):.1%}")
    # daily
    day=collections.defaultdict(float)
    for x in r: day[dt.datetime.utcfromtimestamp(x['T']).date().isoformat()]+=x['net']
    print(" daily net:", {k[5:]:round(v) for k,v in sorted(day.items())})
