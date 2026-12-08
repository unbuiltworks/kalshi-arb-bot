import csv,json,datetime as dt
exec(open(__import__('os').path.join(__import__('os').path.dirname(__file__),'arms.py')).read().split("ARMS={")[0])
SP=__import__('os').environ['L5_ACCUM_DATA']+'/'
INS={'1635z','1640z','1645z','1650z','1655z','1700z','1705z','1710z','1715z','1720z','1725z','1845z','1850z','1855z','1900z','1905z','1910z','1915z','1920z','1925z','1930z','1935z','1940z'}
def legs(fillf,o,p1,pieces):
    """pieces: [(frac,price)] -> list of filled fracs"""
    return [(fr,pp) for fr,pp in pieces if fillf(o,pp)]
def value(win,p1,got):
    q=Q; filled=sum(fr for fr,_ in got)*q; cost=q*p1+sum(fr*q*pp for fr,pp in got)
    return (q if win else 0)+(0 if win else filled)-cost
def report(name,rows):
    for st in ('strict','optim'):
        d=[r[st] for r in rows]; inc=[b-a for a,b in d]
        worse=[x for x in inc if x<-1e-9]; strands_base=sum(1 for r in rows if r['ns'][st][0]); strands_flex=sum(1 for r in rows if r['ns'][st][1])
        print(f"{name} {st}: n {len(rows)} base {sum(a for a,_ in d):+.4f} flex {sum(b for _,b in d):+.4f} incr {sum(inc):+.4f} /win {sum(inc)/len(rows):+.5f} better {sum(1 for x in inc if x>1e-9)} worse {len(worse)} worst_incr {min(inc):+.4f} full-strands base/flex {strands_base}/{strands_flex} worst_window base {min(a for a,_ in d):+.4f} flex {min(b for _,b in d):+.4f}")
# A: 12-08 tape windows not used to choose k; opening simulated at favourite bid t+10 (the replay opening)
rows=[]
for w in WS:
    if w in INS: continue
    Tw=T[w]; T0=sim.t0(w); y=sim.settle(Tw,T0); r={'ns':{}}
    for st,flag in (('strict',True),('optim',False)):
        o_=None
        for t in [T0+10+5*k for k in range(10)]:
            b=bk(Tw,t)
            if not b: continue
            mid=(b[0]+1-b[1])/2; s1='UP' if mid>=0.5 else 'DOWN'; p1=b[0] if s1=='UP' else b[1]
            tf=sim.fills(Tw,s1,p1,t,t+5,flag)
            if tf: o_=(s1,p1,tf); break
        if not o_: r[st]=(0,0); r['ns'][st]=(False,False); continue
        s1,p1,tf=o_; o=other(s1); win=(y==1)==(s1=='UP'); cp=round(CAP-p1,2)
        f=lambda side,pp: sim.fills(Tw,side,pp,tf,T0+285,flag) is not None
        gb=legs(f,o,p1,[(1,cp)]); gf=legs(f,o,p1,[(1/3,cp),(2/3,round(cp-0.02,2))])
        r[st]=(value(win,p1,gb),value(win,p1,gf)); r['ns'][st]=(not gb, not gf)
    rows.append(r)
report('A 12-08 held-out tape (36)',rows)
# B: 12-04 live first fill per window; completion judged on STEP books (5-7 s): strict = opposite ask < price, optim = ask <= price
fills=list(csv.DictReader(open(SP+'fri/fills.csv'))); steps=list(csv.DictReader(open(SP+'fri/steps.csv')))
sett={r['window']:r['winner'] for r in csv.DictReader(open(SP+'friday/settlement.csv'))}
rows=[]
for w in sorted(sett):
    F=sorted([f for f in fills if f['window']==w],key=lambda f:float(f['t_fill_s']))
    if not F: continue
    f0=F[0]; s1=f0['side']; p1=float(f0['own_price']); t1=float(f0['t_fill_s']); o=other(s1); win=sett[w]==s1; cp=round(CAP-p1,2)
    S=[s for s in steps if s['window']==w and float(s['t_s'])>t1 and float(s['t_s'])<285 and s['yes_bid'] and s['yes_ask']]
    r={'ns':{}}
    for st in ('strict','optim'):
        def f(side,pp):
            for s in S:
                ask=float(s['yes_ask']) if side=='UP' else round(1-float(s['yes_bid']),2)
                if (ask<pp-1e-9) if st=='strict' else (ask<=pp+1e-9): return True
            return False
        gb=legs(f,o,p1,[(1,cp)]); gf=legs(f,o,p1,[(1/3,cp),(2/3,round(cp-0.02,2))])
        r[st]=(value(win,p1,gb),value(win,p1,gf)); r['ns'][st]=(not gb,not gf)
    rows.append(r)
report('B 12-04 first-leg, STEP books (24)',rows)
