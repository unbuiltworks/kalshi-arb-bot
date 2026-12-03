import pickle,collections as C
exec(open("/tmp/claude-0/-home-user-kalshi-arb-bot/28b833c0-379f-504e-93f3-11b00c905c6f/scratchpad/loss296.py").read().split("rows=[]")[0])
ww=lambda p:p[0]>0 and p[1]>0
tot=C.Counter();n=0
for w,r in res.items():
    f=[e for e in r["log"] if e["ev"].startswith("FILL")]
    if not f: continue
    n+=1;y=r["y"];fs=f[0]["side"];opp="DOWN" if fs=="UP" else "UP"
    grp="WW" if any(ww(e["after"]) for e in f) else "noWW"
    sp={s:sum(e["px"]*e["qty"] for e in f if e["side"]==s) for s in ("UP","DOWN")}
    for s,lab in ((fs,"first"),(opp,"opp")):
        q,spd,p=sim_best_bid(r["smp"],s,f[0]["t"],max(0,0.30-sp[s]),y)
        tot[(grp,lab,"spend")]+=spd;tot[(grp,lab,"pnl")]+=p;tot[("ALL",lab,"spend")]+=spd;tot[("ALL",lab,"pnl")]+=p
    # time-of-first-fill: does opp accumulation start right after fill? also from window open, unconditional both sides
    for s in ("UP","DOWN"):
        q,spd,p=sim_best_bid(r["smp"],s,0,0.30,y); tot[("OPEN","both","spend")]+=spd; tot[("OPEN","both","pnl")]+=p
print("windows",n)
for g in ("WW","noWW","ALL"):
    for lab in ("first","opp"):
        s_,p_=tot[(g,lab,"spend")],tot[(g,lab,"pnl")];print(f"{g:5} {lab:5} spend ${s_:.2f} settled ${p_:+.2f} ({100*p_/s_:+.1f}%)")
s_,p_=tot[("OPEN","both","spend")],tot[("OPEN","both","pnl")];print(f"both sides from open, best-bid, $0.30/side: spend ${s_:.2f} settled ${p_:+.2f} ({100*p_/s_:+.1f}%)")
