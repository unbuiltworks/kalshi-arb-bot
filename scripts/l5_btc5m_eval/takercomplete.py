"""Missed executable completions: at each STEP with residual q on side s (avg cost c_s), if buying q of the
opposite side at that STEP's top-of-book ask a (+1 tick slippage) with full taker fee 0.0695*a*(1-a)
gives c_s + a' + fee <= CAP and displayed depth >= q, take it (taker fill at a displayed price with depth),
then continue with the actual later fills. CAP=0.96 is the production completion cap (not tuned).
Reports how often this existed and what it would have done to settled P&L. No maker fill is invented."""
import io,contextlib,os,sys,collections,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import fvguard as G
L=G.L;FEE=0.0695;TICK=0.01
def run(slug,CAP,maxusd=0.10):
    st_=sorted([r for r in L.S[slug] if r['why']!='SYNTHETIC_VENUE_FINAL'],key=lambda r:L.f(r['t']))
    fl=L.fills_of(slug);inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]};i=0;n=0;spent=0.0
    for r in st_:
        t=L.f(r['t'])
        while i<len(fl) and fl[i][0]<=t:
            _,s,q,p,o=fl[i];inv[s][0]+=q;inv[s][1]+=q*p;i+=1
        res=round(inv['UP'][0]-inv['DOWN'][0],2)
        if abs(res)<0.01 or t>285: continue
        s='UP' if res>0 else 'DOWN';opp='DOWN' if s=='UP' else 'UP';q=abs(res)
        bid,ask=L.f(r['bid']),L.f(r['ask'])
        if bid is None or ask is None: continue
        a=(1-bid if opp=='DOWN' else ask)+TICK;depth=L.f(r['bid_shares'] if opp=='DOWN' else r['ask_shares']) or 0
        cs=inv[s][1]/inv[s][0]
        if cs+a+FEE*a*(1-a)<=CAP and depth>=q and spent+q*a<=maxusd:
            inv[opp][0]+=q;inv[opp][1]+=q*a+FEE*a*(1-a)*q;n+=1;spent+=q*a
    while i<len(fl):
        _,s,q,p,o=fl[i];inv[s][0]+=q;inv[s][1]+=q*p;i+=1
    return inv,n
for nm,cs in (('EARLY',G.EARLY),('OOS',G.LATE)):
    for CAP in (0.96,0.98,1.00):
        d=[];n=0;w_=0
        for slug,w in L.W.items():
            if w['id_campaign'] not in cs: continue
            up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
            inv,k=run(slug,CAP);n+=k;w_+=k>0
            d.append(L.pnl(inv,up)-fee-L.f(w['out_settled_pnl']))
        print('%-5s CAP %.2f takes %3d in %2d windows  delta %+.4f t=%.2f  windows improved %d worsened %d'%(nm,CAP,n,w_,sum(d),(sum(d)/len(d))/(st.stdev(d)/len(d)**.5),sum(x>1e-9 for x in d),sum(x<-1e-9 for x in d)))
