"""Where does the residual come from? LIFO-attribute the final residual contracts on the residual side to the fills
(path, time, price) that bought them; compare purchase price, the market mid at the fill and the mid later with
the win rate. If mid-at-fill is calibrated but we keep buying the falling side, the problem is WHEN/WHAT we add,
not pricing; if mid itself is miscalibrated, a fair-value input would help."""
import io,contextlib,os,sys,collections,math,json
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
    import legs as G
from classes import split
by=collections.defaultdict(list)
for x in G.LEGS: by[x['slug']].append(x)
A=collections.defaultdict(lambda:collections.Counter())
for slug,v in by.items():
    w=L.W[slug];up=w['out_up_won']=='True';ts,ms=G.mids(slug)
    qu=sum(x['q'] for x in v if x['side']=='UP');qd=sum(x['q'] for x in v if x['side']=='DOWN')
    rs='UP' if qu>qd else 'DOWN';rq=round(abs(qu-qd),6)
    if rq<1e-9: continue
    won=(rs=='UP')==up
    for x in sorted([x for x in v if x['side']==rs],key=lambda x:-x['t']):
        if rq<=1e-9: break
        q=min(rq,x['q']);rq-=q
        m0=G.mid_at(ts,ms,x['t']);m0=None if m0 is None else (m0 if rs=='UP' else 1-m0)
        m240=G.mid_at(ts,ms,max(240,x['t']));m240=None if m240 is None else (m240 if rs=='UP' else 1-m240)
        tb='t<60' if x['t']<60 else ('t60-180' if x['t']<180 else 't>=180')
        for k in ('ALL',x['split'],'path:'+x['why'],'time:'+tb,'path:%s %s'%(x['why'],tb)):
            a=A[k];a['q']+=q;a['cost']+=q*x['p'];a['won']+=q*won;a['n']+=1
            if m0 is not None: a['m0q']+=q;a['m0']+=q*m0;a['m0won']+=q*won
            if m240 is not None: a['m240q']+=q;a['m240']+=q*m240;a['m240won']+=q*won
            a['var']+=q*q*x['p']*(1-x['p'])
for k in sorted(A,key=lambda k:(k.split(':')[0],-A[k]['q'])):
    a=A[k];z=(a['won']-a['cost'])/math.sqrt(a['var']) if a['var']>0 else 0
    print('%-34s n%4d q%5.2f  paid %.3f/c  mid@fill %.3f  mid@max(240,t) %.3f  won %.3f  resid pnl %+.4f  z(won-paid) %+.2f'%(k,a['n'],a['q'],a['cost']/a['q'],
        a['m0']/a['m0q'] if a['m0q'] else float('nan'),a['m240']/a['m240q'] if a['m240q'] else float('nan'),a['won']/a['q'],a['won']-a['cost'],z))
