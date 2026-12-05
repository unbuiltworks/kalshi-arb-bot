"""Stricter control: per window, drop the SAME extending contracts per 10c PRICE BUCKET as the rule did,
chosen at random among the replayed extending candidates in that bucket (so the control removes equally
cheap / equally priced inventory). Answers: is the rule just 'drop cheap extensions' (rejected before)?"""
import os,sys,random,collections,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import replay as R, evaluate as E
SEEDS=int(os.environ.get('SEEDS','200'))
def bucket(p): return min(int(p*10),9)
for nm in sys.argv[2:]:
    lock=0.01 if nm.endswith('+lock') else None;rule=E.RULES[nm[:-5] if lock else nm]
    res=collections.defaultdict(lambda:[0.0,[0.0]*SEEDS,0])
    for slug,fl in sorted(E.W.items()):
        up=E.UPW[slug];sp=E.split(slug)
        R.DROPS.clear();inv,_,_,_=R.run(fl,rule=rule,lock_m=lock);v=R.settle(inv,up)
        need=collections.Counter()
        for x,q,k in R.DROPS:
            if k=='EXT': need[bucket(x['p'])]+=q
        b_inv,_,_,cand=R.run(fl,lock_m=lock);base=R.settle(b_inv,up)
        rng=random.Random(hash(slug)&0xffff)
        for j in range(SEEDS):
            fd=collections.Counter()
            for b,q in need.items():
                cb=[(i,qq) for i,qq in cand if bucket(fl[i]['p'])==b]
                for i,qq in R.random_drop(cb,q,rng).items(): fd[i]+=qq
            i2,_,_,_=R.run(fl,forced_drop=dict(fd),lock_m=lock)
            for key in (sp,'ALL','CURRENT' if sp!='EARLY' else None):
                if key: res[key][1][j]+=R.settle(i2,up)-base
        for key in (sp,'ALL','CURRENT' if sp!='EARLY' else None):
            if key: res[key][0]+=v-base;res[key][2]+=1
    print('==',nm,'(price-bucket-matched random control)')
    for key in ('EARLY','OOS','FRESH','AB','CURRENT','ALL'):
        d,pl,n=res[key];pct=sum(1 for z in pl if z<d-1e-12)/SEEDS
        print('  %-8s n%3d rule %+.4f  control mean %+.4f sd %.4f  rule beats %3.0f%% of controls'%(key,n,d,st.mean(pl),st.stdev(pl),100*pct))
