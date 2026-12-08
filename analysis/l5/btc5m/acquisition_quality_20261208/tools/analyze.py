import json,math,statistics as st,sys
B='/tmp/claude-0/s/528723647497/scratchpad/aq/out'
R=json.load(open(f'{B}/fills.json'))
def ms(x):
    x=[v for v in x if v is not None]
    if len(x)<2: return (float('nan'),float('nan'),len(x))
    return (st.mean(x),st.pstdev(x)/math.sqrt(len(x)),len(x))
def roi(rs):  # $-weighted ROI with SE by window clustering
    c=sum(r['p']*r['q'] for r in rs); pn=sum(r['pnl'] for r in rs)
    by={}
    for r in rs: by.setdefault(r['s'],[0,0]); by[r['s']][0]+=r['pnl']; by[r['s']][1]+=r['p']*r['q']
    n=len(by); mc=c/n if n else 1
    e=[(a-pn/c*b)/mc for a,b in by.values()] if c else []
    se=st.pstdev(e)/math.sqrt(n) if n>1 else float('nan')
    return pn,(pn/c if c else float('nan')),se,len(rs)
def fmt(t): return '%+.4f±%.4f (n=%d)'%t
def edge(r): return (1 if r['won'] else 0)-r['p']
def line(name,rs):
    pn,ro,se,n=roi(rs); e=ms([edge(r) for r in rs])
    print(f"| {name} | {n} | {pn:+,.0f} | {ro*100:+.1f}% ± {se*100:.1f} | {e[0]:+.4f} ± {e[1]:.4f} |")
print('## coverage');print('fills',len(R),'with tape',sum('pre10' in r for r in R))
opens=[r for r in R if r['role']=='OPEN']
print('## OPEN timing (fill seconds into window)')
for h in (False,True):
    t=sorted(r['t'] for r in opens if r['hold']==h);print('holdout' if h else 'train',len(t),'median',st.median(t),'p10',t[len(t)//10],'p90',t[9*len(t)//10],'share<=5s %.3f'%(sum(x<=5 for x in t)/len(t)),'share<=15s %.3f'%(sum(x<=15 for x in t)/len(t)))
print('## Q1 OPEN: price vs pre-fill market consensus (median trade price of that token over the 10 s before the fill)')
print('| bucket | fills | P&L $ | ROI ± SE | outcome edge/share ± SE |\n|---|---|---|---|---|')
for h in (False,True):
    rs=[r for r in opens if r['hold']==h]; tag='hold' if h else 'train'
    line(f'{tag} all OPEN',rs)
    for lo,hi,lab in ((-1,-0.02,'fill < mkt−2c'),(-0.02,0.02,'within ±2c'),(0.02,1,'fill > mkt+2c')):
        line(f'{tag} {lab}',[r for r in rs if r.get('pre10') is not None and lo<=r['p']-r['pre10']<hi])
    line(f'{tag} no pre-fill trade',[r for r in rs if r.get('pre10') is None])
d=ms([r['pre10']-r['p'] for r in opens if r.get('pre10') is not None]);print('mean (mkt_pre10 − fill price) on OPEN',fmt(d))
d=ms([r['post5']-r['p'] for r in opens if r.get('post5') is not None]);print('5s markout (post5 − fill) OPEN',fmt(d))
d=ms([r['post30']-r['p'] for r in opens if r.get('post30') is not None]);print('30s markout OPEN',fmt(d))
print('## OPEN by fill time')
print('| bucket | fills | P&L $ | ROI ± SE | edge/share ± SE |\n|---|---|---|---|---|')
for lo,hi in ((-999,1),(1,15),(15,45),(45,75),(75,150),(150,301)):
    line(f't∈[{lo},{hi})',[r for r in opens if lo<=r['t']<hi])
print('## OPEN by price')
print('| bucket | fills | P&L $ | ROI ± SE | edge/share ± SE |\n|---|---|---|---|---|')
for lo,hi in ((0,.3),(.3,.45),(.45,.55),(.55,.7),(.7,1.01)):
    line(f'p∈[{lo},{hi})',[r for r in opens if lo<=r['p']<hi])
print('## Q2 bought-side price move before OPEN (pre10 − pre60 window [t−70,t−55]); and side vs window open')
for lab,rs in (('profitable',[r for r in opens if r['won']]),('unprofitable',[r for r in opens if not r['won']])):
    a=ms([r['pre10']-r['pre60'] for r in rs if r.get('pre10') is not None and r.get('pre60') is not None])
    b=ms([r['p']-r['open'] for r in rs if r.get('open') is not None])
    c=[r['pre10']-r['pre60'] for r in rs if r.get('pre10') is not None and r.get('pre60') is not None]
    print(lab,'move60',fmt(a),'share fell>3c %.3f'%(sum(x<-0.03 for x in c)/max(1,len(c))),'| fill − window-open price',fmt(b))
rs=[r for r in opens if r.get('pre10') is not None and r.get('pre60') is not None]
print('| move60 of bought side | fills | P&L $ | ROI ± SE | edge/share ± SE |\n|---|---|---|---|---|')
for lo,hi in ((-1,-.05),(-.05,-.01),(-.01,.01),(.01,.05),(.05,1)):
    line(f'[{lo},{hi})',[r for r in rs if lo<=r['pre10']-r['pre60']<hi])
print('## Q3 EXTEND (heavier-or-equal side adds)')
ex=[r for r in R if r['role']=='EXTEND' and not r['first_side_fill']]
print('| feature bucket | fills | P&L $ | ROI ± SE | edge/share ± SE |\n|---|---|---|---|---|')
line('all EXTEND',ex)
for lab,f in (('price below own avg cost (more attractive)',lambda r:r['avg_side'] and r['p']<r['avg_side']-0.005),
              ('price above own avg cost (chasing)',lambda r:r['avg_side'] and r['p']>r['avg_side']+0.005),
              ('fill < mkt pre10 −1c',lambda r:r.get('pre10') is not None and r['p']<r['pre10']-0.01),
              ('fill > mkt pre10 +1c',lambda r:r.get('pre10') is not None and r['p']>r['pre10']+0.01),
              ('side fell >3c in prior 60s',lambda r:r.get('pre60') is not None and r.get('pre10') is not None and r['pre10']-r['pre60']<-0.03),
              ('side rose >3c in prior 60s',lambda r:r.get('pre60') is not None and r.get('pre10') is not None and r['pre10']-r['pre60']>0.03),
              ('t<60',lambda r:r['t']<60),('t 60-180',lambda r:60<=r['t']<180),('t>=180',lambda r:r['t']>=180),
              ('one-sided so far (other inv 0)',lambda r:r['inv_oth']==0),('both sides held',lambda r:r['inv_oth']>0),
              ('p<0.3',lambda r:r['p']<.3),('p 0.3-0.7',lambda r:.3<=r['p']<.7),('p>=0.7',lambda r:r['p']>=.7)):
    for h in (False,True): line(('hold ' if h else 'train ')+lab,[r for r in ex if r['hold']==h and f(r)])
print('## OPEN by fill size (USD) and markouts by split')
print('| bucket | fills | P&L $ | ROI ± SE | edge/share ± SE |\n|---|---|---|---|---|')
for h in (False,True):
    for lo,hi in ((0,5),(5,25),(25,100),(100,1e9)):
        line(('hold ' if h else 'train ')+f'usd∈[{lo},{hi})',[r for r in opens if r['hold']==h and lo<=r['p']*r['q']<hi])
for h in (False,True):
    rs=[r for r in opens if r['hold']==h]
    print('hold' if h else 'train','5s markout',fmt(ms([r['post5']-r['p'] for r in rs if r.get('post5') is not None])),'30s',fmt(ms([r['post30']-r['p'] for r in rs if r.get('post30') is not None])),'pre10-fill',fmt(ms([r['pre10']-r['p'] for r in rs if r.get('pre10') is not None])))
ex2=[r for r in R if r['role']!='OPEN']
for h in (False,True):
    rs=[r for r in ex2 if r['hold']==h]
    print('nonOPEN','hold' if h else 'train','5s markout',fmt(ms([r['post5']-r['p'] for r in rs if r.get('post5') is not None])),'30s',fmt(ms([r['post30']-r['p'] for r in rs if r.get('post30') is not None])))
