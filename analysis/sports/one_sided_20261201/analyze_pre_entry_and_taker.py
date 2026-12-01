"""Task 1 (pre-entry features) and Task 2 (selective taker replay) from events.jsonl + markets.json + fills.json."""
import gzip,json,sys,collections,statistics as st,math
from decimal import Decimal as D,ROUND_CEILING
from datetime import datetime as DT
def ts(s):return DT.fromisoformat(s.replace("Z","+00:00")).timestamp()
M={r["slug"]:r for r in json.load(open("markets.json"))}
F=collections.defaultdict(list)
for j in json.load(open("fills.json")):F[j["slug"]].append(j)
E={}
for l in gzip.open("events.jsonl.gz","rt"):
    d=json.loads(l);E[d["slug"]]=d["events"]
def fee(p,q):return (D("0.095")*q*p*(1-p)).quantize(D("0.01"),rounding=ROUND_CEILING)
def bbo(ev):
    out=[]
    for e in ev:
        if e.get("bid") not in(None,"") and e.get("ask") not in(None,""):
            try:b,a=D(str(e["bid"])),D(str(e["ask"]))
            except Exception:continue
            if 0<b<a<1:out.append((ts(e["t"]),b,a,e["k"]))
    return out
# ---------------- Task 1
def feats(s):
    ev=E.get(s);fl=sorted(F[s],key=lambda j:j["t"])
    if not ev:return None
    t0=ts(fl[0]["t"]);pre=[e for e in ev if ts(e["t"])<t0]
    B=[x for x in bbo(pre)]
    if len(B)<2:return None
    w=lambda sec:[x for x in B if x[0]>=t0-sec]
    last=B[-1];mid=lambda x:(x[1]+x[2])/2
    f={"obs_min":(t0-B[0][0])/60,"spread":float(last[2]-last[1]),"mid":float(mid(last)),"extremity":abs(float(mid(last))-0.5),"bbo_age_s":t0-last[0]}
    for sec,nm in((600,"10m"),(1800,"30m")):
        W=w(sec)
        f["jumps_"+nm]=sum(1 for e in pre if e["k"]=="jump_pause" and ts(e["t"])>=t0-sec)
        f["volp_"+nm]=sum(1 for e in pre if e["k"]=="VOL_PAUSE" and ts(e["t"])>=t0-sec)
        if len(W)>=2:
            ms=[float(mid(x)) for x in W];f["range_"+nm]=max(ms)-min(ms)
            d=[b-a for a,b in zip(ms,ms[1:]) if b!=a];f["revs_"+nm]=sum(1 for a,b in zip(d,d[1:]) if a*b<0)
            f["drift_"+nm]=ms[-1]-ms[0]
            f["avg_spread_"+nm]=sum(float(x[2]-x[1]) for x in W)/len(W)
    f["orders_pre"]=sum(1 for e in pre if e["k"]=="ORDER")
    ph=[e.get("phase") for e in pre if e.get("phase")];f["phase"]=ph[-1] if ph else None
    # did the last pre-fill move go toward our filled side (adverse)? YES fill after mid fell / NO fill after mid rose
    side=fl[0]["side"];dr=f.get("drift_10m")
    f["adverse_drift_10m"]=None if dr is None else (-dr if side=="YES" else dr)
    f["fill_px"]=float(fl[0]["px"]);f["fill_qty"]=float(fl[0]["qty"])
    return f
def grp(r):
    if int(r["alt"])==0:return "one-sided"
    net=D(r["pe"])+D(r["res"] or 0)
    return "two-way profit" if net>0 else "two-way loss/flat"
T1=[]
for s,r in M.items():
    f=feats(s)
    if f:T1.append(dict(slug=s,era=r["era"][0],sport=r["sport"],group=grp(r),**f))
json.dump(T1,open("task1_pre_entry_features.json","w"),indent=0)
print("TASK1 markets with pre-entry data:",len(T1),collections.Counter((x["era"],x["group"]) for x in T1))
keys=["obs_min","bbo_age_s","spread","avg_spread_30m","extremity","jumps_10m","jumps_30m","volp_30m","range_10m","range_30m","revs_30m","adverse_drift_10m","orders_pre","fill_qty"]
def med(v):
    v=[x for x in v if x is not None];return (st.median(v),len(v)) if v else (None,0)
def auc(a,b):
    a=[x for x in a if x is not None];b=[x for x in b if x is not None]
    if not a or not b:return None
    return sum((x>y)+0.5*(x==y) for x in a for y in b)/(len(a)*len(b))
for era in ("A","C","AC"):
    R=[x for x in T1 if x["era"] in era]
    G=collections.defaultdict(list)
    for x in R:G[x["group"]].append(x)
    print(f"\n-- era {era}: n="+str({g:len(v) for g,v in G.items()})+"   (median; AUC = P(one-sided > two-way), 0.5 = no separation)")
    for k in keys:
        o=[x.get(k) for x in G["one-sided"]];tw=[x.get(k) for x in G["two-way profit"]+G["two-way loss/flat"]];tp=[x.get(k) for x in G["two-way profit"]]
        a=auc(o,tw);fm=lambda m:"   -  " if m[0] is None else f"{m[0]:7.3f}"
        print(f"{k:20} one-sided {fm(med(o))} (n{med(o)[1]:3}) | two-way {fm(med(tw))} (n{med(tw)[1]:3}) | two-way-profit {fm(med(tp))} | AUC {a if a is None else round(a,2)}")
    print("phase:",{g:dict(collections.Counter(x["phase"] for x in v)) for g,v in G.items()})
# ---------------- Task 2
print("\n\nTASK2 selective taker replay on one-sided markets")
rows=[]
for s,r in M.items():
    if int(r["alt"])!=0:continue
    heavy=r["heavy"];q=D(r["r"]);c=D(r["rc"])/q;res=D(r["res"]);fl=sorted(F[s],key=lambda j:j["t"])
    tl=ts(fl[-1]["t"]);ev=E.get(s) or []
    B=[x for x in bbo(ev) if x[0]>tl]
    row=dict(slug=s,era=r["era"][0],sport=r["sport"],heavy=heavy,qty=str(q),avg_cost=str(c),actual=str(res),bbo_points=len(B),life_min=(B[-1][0]-tl)/60 if B else 0)
    if B:
        path=[]
        for t,b,a,k in B:
            opp=(1-b) if heavy=="YES" else a
            f=fee(opp,q);pnl=q*(1-c-opp)-f;pc=c+opp+f/q
            path.append((t,opp,pc,pnl))
        row["first_pair_cost"]=str(path[0][2]);row["first_delay_s"]=path[0][0]-tl;row["immediate_pnl"]=str(path[0][3])
        best=min(path,key=lambda x:x[2]);row["best_pair_cost"]=str(best[2]);row["best_pnl"]=str(best[3]);row["best_after_min"]=(best[0]-tl)/60
        for X in ("0.97","0.99","1.00","1.02","1.05","1.10"):
            hit=next((p for p in path if p[2]<=D(X)),None)
            row["rule_"+X]=str(hit[3]) if hit else None;row["rule_"+X+"_min"]=(hit[0]-tl)/60 if hit else None
    rows.append(row)
json.dump(rows,open("task2_taker_replay.json","w"),indent=0)
cov=[r for r in rows if r["bbo_points"]>0]
print("one-sided markets:",len(rows),"with post-fill BBO:",len(cov),"| actual total all:",sum(D(r["actual"]) for r in rows),"| actual total covered:",sum(D(r["actual"]) for r in cov))
print("not covered:",[(r["slug"],r["actual"]) for r in rows if r["bbo_points"]==0])
act=sum(D(r["actual"]) for r in cov)
print(f"{'policy':28}{'trig':>5}{'policy net':>11}{'vs actual':>10}")
def pol(name,fn):
    tot=D(0);n=0
    for r in cov:
        v=fn(r)
        if v is None:tot+=D(r["actual"])
        else:tot+=D(v);n+=1
    print(f"{name:28}{n:5}{tot:11.2f}{tot-act:+10.2f}")
pol("hold (actual)",lambda r:None)
pol("immediate taker",lambda r:r["immediate_pnl"])
for X in ("0.97","0.99","1.00","1.02","1.05","1.10"):pol("first pair cost <= "+X,lambda r,X=X:r["rule_"+X])
pol("hindsight best (upper bound)",lambda r:r["best_pnl"] if D(r["best_pnl"])>D(r["actual"]) else None)
for era in "ABC":
    c2=[r for r in cov if r["era"]==era]
    if c2:print("era",era,"n",len(c2),"actual",sum(D(r["actual"]) for r in c2),"rule<=1.00",sum(D(r["rule_1.00"] or r["actual"]) for r in c2),"rule<=1.05",sum(D(r["rule_1.05"] or r["actual"]) for r in c2),"immediate",sum(D(r["immediate_pnl"]) for r in c2))
print("\nper market: slug qty cost actual | first pc (delay s) | best pc (after min) | pts life_min")
for r in sorted(cov,key=lambda r:D(r["actual"])):
    print(f"{r['slug'][:44]:44} {r['qty']:>5} {float(r['avg_cost']):.2f} {float(r['actual']):6.2f} | {float(r['first_pair_cost']):.3f} ({r['first_delay_s']:6.0f}) | {float(r['best_pair_cost']):.3f} ({r['best_after_min']:6.1f}) | {r['bbo_points']:4} {r['life_min']:7.0f}")
