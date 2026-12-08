import random
exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'arms.py')).read().split("ARMS={")[0])
ST=False  # calibrated model = at-price prints count (optimistic), orders at the step best bid (no reject)
def run_rule(w,rule,budget=None,seed=0):
    Tw=T[w]; T0=sim.t0(w); y=sim.settle(Tw,T0); inv=Inv(); t=T0+10; n=0
    rng=random.Random(hash((w,seed)))
    steps=[]; tt=T0+10
    while tt<T0+285: steps.append(tt); tt+=STEP
    if rule=='naive': pick=set(rng.sample(range(len(steps)),min(budget,len(steps)))) if budget else set()
    for k,t in enumerate(steps):
        b=bk(Tw,t)
        if not b: continue
        pay=inv.pay(); cands=[]
        for side,p in (('UP',b[0]),('DOWN',b[1])):
            if p<=0.01 or not inv.ok_after(side,Q,p): continue
            new={s:pay[s]+(Q*(1-p) if s==side else -Q*p) for s in pay}
            cands.append((min(new.values())-min(pay.values()),side,p))
        if not cands: continue
        if rule=='floor':
            imp=[c for c in cands if c[0]>1e-12]            # buys that raise the worst-case payoff
            bal=abs(inv.q['UP']-inv.q['DOWN'])<1e-9
            if imp: c=max(imp)
            elif bal: # flat/balanced: open the side whose bid is higher (market favourite) -- same opening rule as the baseline
                c=max(cands,key=lambda c:c[2])
            else: continue
        elif rule=='naive':
            if k not in pick: continue
            c=rng.choice(cands)
        if fillt(Tw,c[1],c[2],t,t+STEP,ST): inv.add(c[1],Q,c[2]); n+=1
    return inv,y,n
res={}
for rule in ('floor',):
    R={w:run_rule(w,rule) for w in WS}; res[rule]=R
naive_runs=[]
for seed in range(20):
    naive_runs.append({w:run_rule(w,'naive',budget=max(1,round(res['floor'][w][2]*1.6)),seed=seed) for w in WS})
def summ(R,name):
    nets=[i.settle(y) for i,y,_ in R.values()]; sp=[i.split(y) for i,y,_ in R.values()]
    print(f"{name:28s} fills {sum(n for *_,n in R.values()):4d} net {sum(nets):+.4f} /win {sum(nets)/len(nets):+.5f} matched {sum(a for a,_ in sp):+.4f} resid {sum(b for _,b in sp):+.4f} worst {min(nets):+.4f}")
    return sum(nets),sum(n for *_,n in R.values())
summ(res['floor'],'S floor-raising selection')
tot=[summ(r,'naive same-count seed%d'%i) for i,r in enumerate(naive_runs[:3])]
import statistics
allv=[sum(i.settle(y) for i,y,_ in r.values()) for r in naive_runs]; alln=[sum(n for *_,n in r.values()) for r in naive_runs]
print('naive 20 seeds: net mean %+.4f sd %.4f fills mean %.0f'%(statistics.mean(allv),statistics.pstdev(allv),statistics.mean(alln)))
