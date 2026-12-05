"""Evaluate marginal-acquisition rules on 131 windows: settled delta vs actual, matched vs residual,
capital, contracts, and the percentile of the rule's delta among equal-volume random-drop controls
(same contracts dropped per window, drawn from the same replayed extending candidates)."""
import os,sys,pickle,collections,random,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import replay as R
F=pickle.load(open(sys.argv[1],'rb'));SEEDS=int(os.environ.get('SEEDS','300'))
W=collections.defaultdict(list)
for x in F: W[x['slug']].append(x)
def split(slug):
    k=slug[-16:]
    return 'EARLY' if k<'2026-12-04-1405z' else ('OOS' if k<'2026-12-05-0320z' else ('FRESH' if k<'2026-12-05-1500z' else 'AB'))
UPW={s:v[0]['won'] if v[0]['side']=='UP' else not v[0]['won'] for s,v in W.items()}
TICK=0.005
RULES={
 'no_avg_down':           lambda st,x: st['last'][st['side']] is None or st['p']>=st['last'][st['side']]-TICK,
 'no_avg_down_2c':        lambda st,x: st['last'][st['side']] is None or st['p']>=st['last'][st['side']]-0.02-TICK,
 #: the frozen release rule: as no_avg_down, but STRADDLE_RECOVERY fills are never judged
 'no_avg_down_rx':        lambda st,x: x.get('step_why')=='RECOVERY_MAKER' or st['last'][st['side']] is None or st['p']>=st['last'][st['side']]-TICK,
 #: RETENTION CANDIDATES (research only; NOT in the frozen A/B): the guard as no_avg_down_rx, except
 #: (a) a window already locked (replayed worst outcome >= $0.01) may extend below the anchor -- lock-preserve
 #:     still truncates so the lock never falls; (b) the anchor expires N s after our last fill on that side.
 'navd_unless_locked':    lambda st,x: RULES['no_avg_down_rx'](st,x) or R.mp(st['inv'])>=0.01-1e-12,
 'navd_exp15':            lambda st,x: RULES['no_avg_down_rx'](st,x) or _age(st)>15,
 'navd_exp30':            lambda st,x: RULES['no_avg_down_rx'](st,x) or _age(st)>30,
 'navd_exp60':            lambda st,x: RULES['no_avg_down_rx'](st,x) or _age(st)>60,
 #: LATE-EXTENSION CUTOFF (research; blocker study 2026-12-05, NOT in any A/B): the frozen guard, plus no
 #: EXTENDING contracts at t >= T seconds into the window (completions are never judged). Grid fixed in advance.
 'navd_late150':          lambda st,x: RULES['no_avg_down_rx'](st,x) and (x.get('step_why')=='RECOVERY_MAKER' or st['t']<150),
 'navd_late180':          lambda st,x: RULES['no_avg_down_rx'](st,x) and (x.get('step_why')=='RECOVERY_MAKER' or st['t']<180),
 'navd_late210':          lambda st,x: RULES['no_avg_down_rx'](st,x) and (x.get('step_why')=='RECOVERY_MAKER' or st['t']<210),
 'navd_late240':          lambda st,x: RULES['no_avg_down_rx'](st,x) and (x.get('step_why')=='RECOVERY_MAKER' or st['t']<240),
 'no_avg_down_if_heavy':  lambda st,x: st['last'][st['side']] is None or st['p']>=st['last'][st['side']]-TICK
                                        or st['inv'][st['side']][0]<=st['inv']['DOWN' if st['side']=='UP' else 'UP'][0]+1e-9,
}
def _age(st):
    import datetime as _d
    lt=st['last_t'][st['side']]
    if lt is None: return 1e9
    a,b=st['t'],lt
    try: return (a-b).total_seconds()
    except AttributeError: return float(a)-float(b)
def evaluate(name,rule,lock_m=None):
    rows=[]
    for slug,fl in sorted(W.items()):
        up=UPW[slug]
        b_inv,b_k,_,_=R.run(fl)                   # actual (sanity: identity replay)
        inv,k,drop,cand=R.run(fl,rule=rule,lock_m=lock_m)
        base=R.settle(b_inv,up);v=R.settle(inv,up)
        bm,br=R.split_matched(b_k,up);vm,vr=R.split_matched(k,up)
        rng=random.Random(hash(slug)&0xffff);pl=[]
        bq=sum(q for _,q,_ in b_k);vq=sum(q for _,q,_ in k)
        dq=bq-vq   # total contracts removed by the rule (ext + truncated completions), matched by the control
        for _ in range(SEEDS):
            c_inv,c_k,_,c_cand=R.run(fl,lock_m=lock_m)  # candidates under the same composition
            # control: drop the same number of EXTENDING contracts at random, then re-run with forced drops
            fd=R.random_drop(c_cand,drop,rng)
            i2,k2,_,_=R.run(fl,forced_drop=fd,lock_m=lock_m)
            pl.append(R.settle(i2,up))
        rows.append(dict(slug=slug,split=split(slug),base=base,v=v,bm=bm,br=br,vm=vm,vr=vr,drop=drop,
                         cap_b=b_inv['UP'][1]+b_inv['DOWN'][1],cap_v=inv['UP'][1]+inv['DOWN'][1],bq=bq,vq=vq,pl=pl))
    out=[]
    for sp in ('EARLY','OOS','FRESH','AB','ALL'):
        r=[x for x in rows if sp=='ALL' or x['split']==sp]
        d=[x['v']-x['base'] for x in r];n=len(r)
        # placebo distribution of the SUM of deltas: seed j across windows
        pls=[sum(x['pl'][j]-x['base'] for x in r) for j in range(SEEDS)]
        pct=sum(1 for z in pls if z<sum(d)-1e-12)/SEEDS
        se=st.stdev(d)/n**.5 if n>1 else 0
        out.append('%-6s n%3d delta %+.4f (t %+.2f) | placebo mean %+.4f  rule beats %3.0f%% of controls | matched %+.4f->%+.4f resid %+.4f->%+.4f | neg win %d->%d | cap %.2f->%.2f ct %.2f->%.2f dropped %.2f'%(
            sp,n,sum(d),(st.mean(d)/se if se else 0),st.mean(pls),100*pct,sum(x['bm'] for x in r),sum(x['vm'] for x in r),sum(x['br'] for x in r),sum(x['vr'] for x in r),
            sum(x['base']<-1e-9 for x in r),sum(x['v']<-1e-9 for x in r),sum(x['cap_b'] for x in r),sum(x['cap_v'] for x in r),sum(x['bq'] for x in r),sum(x['vq'] for x in r),sum(x['drop'] for x in r)))
    return out,rows
if __name__=='__main__':
    names=sys.argv[2:] or list(RULES)
    for nm in names:
        lock=None
        if nm.endswith('+lock'): nm0=nm[:-5];lock=0.01
        else: nm0=nm
        rule=None if nm0=='lock_only' else RULES[nm0]
        out,_=evaluate(nm,rule,lock)
        print('==',nm);print('\n'.join(out))
