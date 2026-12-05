import io,contextlib,statistics as st,random
with contextlib.redirect_stdout(io.StringIO()):
    import latelock as LL
L=LL.L
for T in (0,60):
  for name,cs in (('EARLY',LL.EARLY),('OOS',LL.LATE)):
    d=[]
    for slug,w in L.W.items():
        if w['id_campaign'] not in cs: continue
        up=w['out_up_won']=='True';fee=L.f(w['out_venue_fees_usd']) or 0
        inv,_=LL.run(slug,T);d.append(L.pnl(inv,up)-fee-L.f(w['out_settled_pnl']))
    n=len(d);m=st.mean(d);se=st.stdev(d)/n**.5
    random.seed(1);bs=sorted(sum(random.choice(d) for _ in d) for _ in range(5000))
    print('T=%d %-5s n=%d sum %+.4f mean %+.5f se %.5f t=%.2f  boot90%% sum [%+.4f,%+.4f] nonzero %d'%(T,name,n,sum(d),m,se,m/se if se else 0,bs[250],bs[4750],sum(abs(x)>1e-9 for x in d)))
