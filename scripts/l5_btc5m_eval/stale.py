"""Stale-quote test: was a fill's price ABOVE the lane's own BTC fair value for that side at the STEP before the fill?
Fills are actual; replay drops fills where p_side(pre) < px - m and the fill lowers the worst outcome (no completion blocked)."""
import io,contextlib,os,sys,collections,statistics as st
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
with contextlib.redirect_stdout(io.StringIO()):
    import fvguard as G
L=G.L
# descriptive: realized value of fills by (px - p_side_pre) bucket
B=collections.defaultdict(list)
for slug,w in L.W.items():
    up=w['out_up_won']=='True'
    for t,s,q,p,o in L.fills_of(slug):
        a=G.pside(slug,t-5,s)
        if a is None: continue
        V=1.0 if (s=='UP')==up else 0.0
        g=p-a
        k='<-0.10' if g<-0.10 else '-0.10..-0.03' if g<-0.03 else '-0.03..+0.03' if g<=0.03 else '+0.03..+0.10' if g<=0.10 else '>+0.10'
        B[k].append((V-p,q,w['id_campaign']>='2026-12-04_1405z'))
print('fill price minus lane fair value (pre-fill) -> realized edge per contract (V - px)')
for k in ('<-0.10','-0.10..-0.03','-0.03..+0.03','+0.03..+0.10','>+0.10'):
    v=B[k]
    for nm,sel in (('early',lambda x:not x[2]),('OOS',lambda x:x[2])):
        g=[x for x in v if sel(x)]
        if len(g)>1: print('  %-14s %-5s n=%3d edge %+.4f se %.4f  qty-weighted $ %+.4f'%(k,nm,len(g),st.mean(x[0] for x in g),st.stdev(x[0] for x in g)/len(g)**.5,sum(x[0]*x[1] for x in g)))
def run(slug,m):
    inv={'UP':[0.0,0.0],'DOWN':[0.0,0.0]}
    for t,s,q,p,o in L.fills_of(slug):
        a=G.pside(slug,t-5,s)
        if a is not None and a<p-m:
            t2={k:v[:] for k,v in inv.items()};t2[s][0]+=q;t2[s][1]+=q*p
            if L.mp(t2)<L.mp(inv)-1e-12: continue
        inv[s][0]+=q;inv[s][1]+=q*p
    return inv
for nm,cs in (('EARLY',G.EARLY),('OOS',G.LATE)):
    for m in (0.0,0.03,0.05,0.10):
        d=[]
        for slug,w in L.W.items():
            if w['id_campaign'] not in cs: continue
            up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
            d.append(L.pnl(run(slug,m),up)-fee-L.f(w['out_settled_pnl']))
        print('%-5s m=%.2f delta %+.4f t=%.2f'%(nm,m,sum(d),(sum(d)/len(d))/(st.stdev(d)/len(d)**.5)))
