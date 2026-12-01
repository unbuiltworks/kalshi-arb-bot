"""Robustness: wait-then-take rule incl. effect on two-way markets; lock-blocked completions."""
import gzip,json,collections
from decimal import Decimal as D,ROUND_CEILING
from datetime import datetime as DT
ts=lambda s:DT.fromisoformat(s.replace("Z","+00:00")).timestamp()
M={r["slug"]:r for r in json.load(open("markets.json"))}
F=collections.defaultdict(list)
for j in json.load(open("fills.json")):F[j["slug"]].append(j)
E={json.loads(l)["slug"]:json.loads(l)["events"] for l in gzip.open("events.jsonl.gz","rt")}
fee=lambda p,q:(D("0.095")*q*p*(1-p)).quantize(D("0.01"),rounding=ROUND_CEILING)
def bbo(ev):
    o=[]
    for e in ev:
        try:b,a=D(str(e["bid"])),D(str(e["ask"]))
        except Exception:continue
        if 0<b<a<1:o.append((ts(e["t"]),b,a))
    return o
# time from first fill to first opposite-side fill, two-way markets
ttp={}
for s,r in M.items():
    if int(r["alt"])>0 and r["era"][0] in "AC":
        fl=sorted(F[s],key=lambda j:j["t"]);t0=ts(fl[0]["t"]);o=next(j for j in fl if j["side"]!=fl[0]["side"])
        ttp[s]=(ts(o["t"])-t0)/60
for era in "AC":
    v=sorted(x for s,x in ttp.items() if M[s]["era"][0]==era)
    print("era",era,"two-way markets",len(v),"minutes to first opposite fill: median %.1f p75 %.1f p90 %.1f"%(v[len(v)//2],v[int(len(v)*.75)],v[int(len(v)*.9)]),"| paired within 1/5/15/30 min:",[sum(1 for x in v if x<=T) for T in(1,5,15,30)])
print("\nwait-then-take on one-sided markets (take at first quote >= T min after the last fill, any price; pnl incl fee)")
one=[r for r in M.values() if int(r["alt"])==0]
for T in (0,1,5,15,30,60):
    for era in "AC":
        tot=D(0);act=D(0);n=0;costs=[]
        for r in one:
            if r["era"][0]!=era:continue
            s=r["slug"];q=D(r["r"]);c=D(r["rc"])/q;fl=sorted(F[s],key=lambda j:j["t"]);tl=ts(fl[-1]["t"])
            B=[x for x in bbo(E.get(s) or []) if x[0]>=tl+T*60 and x[0]>tl]
            if not (E.get(s) and [x for x in bbo(E[s]) if x[0]>tl]):continue
            act+=D(r["res"])
            if not B:tot+=D(r["res"]);continue
            t,b,a=B[0];opp=(1-b) if r["heavy"]=="YES" else a;f=fee(opp,q);tot+=q*(1-c-opp)-f;n+=1;costs.append(float(c+opp+f/q))
        aff=sum(1 for s,x in ttp.items() if M[s]["era"][0]==era and x>T)
        costs.sort()
        print(f"T={T:3}m era {era}: taken {n:2} policy {tot:7.2f} vs actual {act:7.2f} | median pair cost {costs[len(costs)//2] if costs else 0:.3f} | two-way markets that had NOT paired by T (would also be taken): {aff}")
print("\ncompletion bids refused by the submission lock, one-sided markets:")
for r in one:
    ev=E.get(r["slug"]) or []
    n=sum(1 for e in ev if e["k"]=="place_refused_submission_lock" and "complete" in str(e.get("stage")))
    if n:print(r["slug"],n,r["res"])
