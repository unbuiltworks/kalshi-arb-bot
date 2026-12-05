import io,contextlib,sys,os,random,collections,statistics as st
sys.path.insert(0,'scripts/l5_btc5m_eval')
with contextlib.redirect_stdout(io.StringIO()):
    import extrule as E
from classes import split
for rule in ('ext_dog_t>=60','ext_traj_dog_t>=60'):
    R=E.RULES[rule];d=[];paths=collections.Counter();pq=collections.Counter();blocked={}
    for s in E.L.W:
        blk={i:x['q'] for i,x in enumerate(E.AN[s]) if x['ext'] and R(x)};blocked[s]=sum(blk.values())
        for i in blk: paths[E.AN[s][i]['why']]+=1;pq[E.AN[s][i]['why']]+=E.AN[s][i]['q']
        d.append(E.pnl(s,E.replay(s,blk))-E.BASE[s])
    n=len(d);print(rule,'pooled delta %+.4f t %+.2f n %d'%(sum(d),st.mean(d)/(st.stdev(d)/n**.5),n),'blocked by path',{k:(paths[k],round(pq[k],2)) for k in paths})
    bs=[];rng=random.Random(1)
    for _ in range(2000): bs.append(sum(rng.choice(d) for _ in range(n)))
    bs.sort();print('  bootstrap 90%% CI [%+.4f, %+.4f]  P(<=0) %.3f'%(bs[100],bs[1900],sum(x<=0 for x in bs)/2000))
    pl=[]
    for seed in range(300):
        rng=random.Random(seed);tot=0
        for s in E.L.W:
            units=[(i,k) for i,x in enumerate(E.AN[s]) if x['ext'] for k in range(int(round(x['q']*100)))]
            c=collections.Counter(i for i,_ in rng.sample(units,min(len(units),int(round(blocked[s]*100)))))
            tot+=E.pnl(s,E.replay(s,{i:v/100 for i,v in c.items()}))-E.BASE[s]
        pl.append(tot)
    print('  placebo mean %+.4f  rule percentile %.3f'%(st.mean(pl),sum(x<sum(d) for x in pl)/300))
