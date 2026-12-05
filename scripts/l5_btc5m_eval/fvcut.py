"""Fair-value-confirmed completion (taker) after an adverse first fill.
Rule (fixed a priori): at the first STEP >= first-fill + H s, if the filled side's contract mid fell >= M AND the
lane's own BTC fair value for that side fell >= M over the same interval, buy the residual on the opposite side
at that STEP's top-of-book ASK (depth-checked), paying the full API taker fee 0.0695*p*(1-p) per contract with no
rebate and no rounding benefit, then STOP trading the window. Otherwise the window is unchanged (actual fills).
Fills before the decision are actual; no maker fill is invented."""
import io,contextlib,os,sys,collections,statistics as st,json
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import lockreplay as L
FEE=0.0695
def steps(slug): return sorted([r for r in L.S[slug] if r['why']!='SYNTHETIC_VENUE_FINAL'],key=lambda r:L.f(r['t']))
def cut(slug,w,H=30,M=0.05):
    up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
    base=L.f(w['out_settled_pnl'])
    if w['post_has_fill']!='True': return base,base,None
    side=w['post_ff_side'];t0=L.f(w['post_ff_t_est']);st_=steps(slug)
    r0=next((r for r in st_ if L.f(r['t'])>=t0),None);rH=next((r for r in st_ if L.f(r['t'])>=t0+H),None)
    if r0 is None or rH is None: return base,base,None
    sg=lambda x:x if side=='UP' else 1-x
    try:
        dm=sg(L.f(rH['up_mid']))-sg(L.f(r0['up_mid']));dp=sg(L.f(rH['p_up']))-sg(L.f(r0['p_up']))
    except TypeError: return base,base,'NA'
    if not (dm<=-M and dp<=-M): return base,base,'NOTRIG'
    tH=L.f(rH['t']);inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
    for t,s,q,p,o in L.fills_of(slug):
        if t<=tH: inv[s][0]+=q;inv[s][1]+=q*p
    res=inv['UP'][0]-inv['DOWN'][0];opp='DOWN' if res>0 else 'UP';q=round(abs(res),2)
    if q<=0: return base,L.pnl(inv,up)-fee,'FLAT'
    # opposite ask from the UP book: buying DOWN at ask_down = 1 - bid_up ; buying UP at ask_up
    a=(1-L.f(rH['bid'])) if opp=='DOWN' else L.f(rH['ask'])
    depth=L.f(rH['bid_shares'] if opp=='DOWN' else rH['ask_shares']) or 0
    if a is None or depth<q: return base,base,'NODEPTH'
    inv[opp][0]+=q;inv[opp][1]+=q*a+FEE*a*(1-a)*q
    return base,L.pnl(inv,up)-fee,'CUT'
camps=sorted({w['id_campaign'] for w in L.W.values()})
EARLY=[c for c in camps if c<'2026-12-04_1405z'];LATE=[c for c in camps if c>='2026-12-04_1405z']
for name,cs in (('EARLY',EARLY),('OOS',LATE),('ALL',camps)):
    for H,M in ((30,0.05),(15,0.05),(30,0.08),(60,0.05)):
        d=[];c=collections.Counter();bs=0;ns=0;cut_d=[]
        for slug,w in L.W.items():
            if w['id_campaign'] not in cs: continue
            b,n,k=cut(slug,w,H,M);c[k]+=1;d.append(n-b);bs+=b;ns+=n
            if k=='CUT': cut_d.append(n-b)
        se=st.stdev(d)/len(d)**.5
        print('%-5s H=%2d M=%.2f base %+.4f rule %+.4f delta %+.4f t=%.2f | cuts %d (mean delta/cut %+.4f, positive %d) %s'%(name,H,M,bs,ns,ns-bs,(sum(d)/len(d))/se,len(cut_d),st.mean(cut_d) if cut_d else 0,sum(x>0 for x in cut_d),dict(c)))
