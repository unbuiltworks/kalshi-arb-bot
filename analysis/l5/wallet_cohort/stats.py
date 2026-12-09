import json, numpy as np, sys
rows=json.load(open("./rows.json"))
rng=np.random.default_rng(251)
def cls(r):
    if r["trades_per_day"]>=50 and r["pnl"]<0: return "losing_bot"
    ms=r["maker_share"] if r["maker_share"] is not None else 0
    if r["incent"]>0 and r["incent"]>=0.5*abs(r["pnl"]) and ms>=0.5: return "incentive_farmer"
    if ms>=0.6 and (r["sell_share"]>=0.2 or r["both_share"]>=0.3): return "market_maker"
    if r["cross_share"]>=0.5: return "cross_market_arb"
    if r["med_entries"]>=5 and r["extend_share"]>=0.5: return "continuous_accumulator"
    return "directional"
V=[r for r in rows if r.get("n_res",0)>=5]
for r in V: r["cls"]=cls(r)
def auc(x,y):
    x=np.asarray(x,float);y=np.asarray(y,int);m=~np.isnan(x);x,y=x[m],y[m]
    if y.sum()==0 or y.sum()==len(y): return np.nan
    from scipy.stats import rankdata
    rk=rankdata(x);n1=y.sum();n0=len(y)-n1
    return (rk[y==1].sum()-n1*(n1+1)/2)/(n1*n0)
def ci(x,y):
    x=np.asarray(x,float);y=np.asarray(y,int);b=[]
    for _ in range(2000):
        i=rng.integers(0,len(x),len(x)); a=auc(x[i],y[i])
        if not np.isnan(a): b.append(a)
    return auc(x,y),np.percentile(b,2.5),np.percentile(b,97.5)
f=lambda v: np.nan if v is None else v
L=[]
p=lambda s:L.append(s)
p(f"Usable wallets (>=5 resolved conditions): {len(V)} of {len(rows)}")
import collections
p("Source: "+str(dict(collections.Counter(r['src'] for r in V))))
prof=[r for r in V if r["pnl"]>0]; p(f"Reconciled P&L >0: {len(prof)}, <=0: {len(V)-len(prof)}")
agree=[(r["pnl"]>0)==(r["lb_month"]>0) for r in V if r["lb_month"] is not None]
p(f"Sign agreement reconciled vs platform MONTH leaderboard: {np.mean(agree):.2f} (n={len(agree)}; windows differ, cross-check only)")
p(f"Truncated (heavy) wallets: {sum(r['truncated'] for r in V)}")
p("\n## Class table (sums over wallets, USD, reconciled, resolved conditions in window)")
p("| class | n | profitable | P&L | matched | residual | exits/other | in cross-mkt events | markout5m (n fills) | verified incentives | median ROI |")
p("|---|---|---|---|---|---|---|---|---|---|---|")
for c in ["continuous_accumulator","directional","market_maker","cross_market_arb","incentive_farmer","losing_bot"]:
    G=[r for r in V if r["cls"]==c]
    if not G: p(f"| {c} | 0 |||||||||"); continue
    s=lambda k:sum(r[k] or 0 for r in G)
    p(f"| {c} | {len(G)} | {sum(r['pnl']>0 for r in G)} | {s('pnl'):,.0f} | {s('pnl_matched'):,.0f} | {s('pnl_residual'):,.0f} | {s('pnl')-s('pnl_matched')-s('pnl_residual'):,.0f} | {s('pnl_cross'):,.0f} | {s('markout5m'):,.0f} ({s('markout_n'):.0f}) | {s('incent'):,.0f} | {np.median([f(r['roi']) for r in G]):.3f} |")
feats=["trades_per_day","maker_share","fee_taker_share","med_entries","both_share","sell_share","cross_share","extend_share","avgdown_share","med_span_min","med_cond_cost","sports_share"]
p("\n## Discrimination: in-sample AUC for P&L>0 (whole window), bootstrap 95% CI; median profitable vs unprofitable")
p("| feature | AUC | CI | median prof | median unprof |"); p("|---|---|---|---|---|")
y=[int(r["pnl"]>0) for r in V]
for k in feats:
    x=[f(r[k]) for r in V]; a,lo,hi=ci(x,y)
    p(f"| {k} | {a:.2f} | [{lo:.2f},{hi:.2f}] | {np.nanmedian([f(r[k]) for r in V if r['pnl']>0]):.3g} | {np.nanmedian([f(r[k]) for r in V if r['pnl']<=0]):.3g} |")
W=[r for r in V if r.get("P1")]
y2=[int(r["pnl_P2"]>0) for r in W]
p(f"\n## Out-of-sample: P1 features (and P1 P&L) -> sign of P2 P&L (n={len(W)}, P2 positive {sum(y2)})")
p("| P1 feature | AUC | CI |"); p("|---|---|---|")
for k in ["med_entries","both_share","extend_share","fee_taker_share","sell_share"]:
    a,lo,hi=ci([r["P1"][k] for r in W],y2); p(f"| {k} | {a:.2f} | [{lo:.2f},{hi:.2f}] |")
a,lo,hi=ci([r["pnl_P1"] for r in W],y2); p(f"| P1 P&L (persistence) | {a:.2f} | [{lo:.2f},{hi:.2f}] |")
# aggregate matched vs residual sign across profitable/unprofitable
for nm,G in [("profitable",prof),("unprofitable",[r for r in V if r['pnl']<=0])]:
    p(f"\n{nm}: matched {sum(r['pnl_matched'] for r in G):,.0f}, residual {sum(r['pnl_residual'] for r in G):,.0f}, incentives {sum(r['incent'] for r in G):,.0f}; share of wallets with matched>0: {np.mean([r['pnl_matched']>0 for r in G if r['pnl_matched']]) if any(r['pnl_matched'] for r in G) else float('nan'):.2f}")
open(sys.argv[1],"w").write("\n".join(L)+"\n"); print("\n".join(L))
