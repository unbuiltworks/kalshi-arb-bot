"""Per-market reconstruction from fills.json + settlements.json + venue audit. Run inside this directory."""
import json,sys,collections,re
from decimal import Decimal as D
fl=json.load(open("fills.json"))
settle={j["slug"]:D(str(j["px"])) for j in json.load(open("settlements.json"))}
fl.sort(key=lambda j:j["t"]);print("fills",len(fl),"settle px",len(settle))
print("first tagged",min(j["t"] for j in fl if j.get("phase"))[:16])
aud=json.load(open("venue_audit_20261201T1211Z.json")); ven={k:D(v) for k,v in aud["realized_by_market"].items()}
M=collections.defaultdict(list)
for j in fl:M[j["slug"]].append(j)
def era(t): return "A 14-17Nov legacy" if t<"2026-11-17T23:30" else "B 17-21Nov reward" if t<"2026-11-22T01:00" else "C 22Nov+ RN1"
rows=[]
for s,L in M.items():
    q={"YES":D(0),"NO":D(0)};c={"YES":D(0),"NO":D(0)};ph=collections.Counter();alt=0;last=None;phq={"YES":collections.Counter(),"NO":collections.Counter()}
    for j in L:
        n=D(str(j["qty"]));q[j["side"]]+=n;c[j["side"]]+=n*D(str(j["px"]));p=j.get("phase") or "untagged";ph[p]+=n;phq[j["side"]][p]+=n
        if last and last!=j["side"]:alt+=1
        last=j["side"]
    m=min(q.values());heavy="YES" if q["YES"]>q["NO"] else "NO" if q["NO"]>q["YES"] else None
    pe=m*(1-c["YES"]/q["YES"]-c["NO"]/q["NO"]) if m>0 else D(0)
    r=abs(q["YES"]-q["NO"]);rc=(c[heavy]/q[heavy]*r) if heavy else D(0)
    res=None;src=None
    if r==0:res=D(0);src="flat"
    elif s in settle:
        px=settle[s];win=(px==1) if heavy=="YES" else (px==0)
        res=(r-rc) if win else -rc;src="settle_px"
        if px not in(0,1):res=r*(px if heavy=="YES" else 1-px)-rc
    elif s in ven and ven[s]!=0:res=ven[s];src="venue"
    pset=set(ph)
    cls="untagged" if pset=={"untagged"} else "live" if pset=={"live"} else "pregame" if pset=={"pregame"} else "mixed"
    hp=None
    if heavy:
        hp=phq[heavy].most_common(1)[0][0]
    rows.append(dict(slug=s,sport=s.split("-")[1],era=era(L[0]["t"]),cls=cls,n=len(L),contracts=q["YES"]+q["NO"],matched=m,pe=pe,r=r,rc=rc,res=res,src=src,alt=alt,both=m>0,heavy_phase=hp,phq=phq,heavy=heavy))
json.dump([{k:(str(v) if isinstance(v,D) else v) for k,v in r.items() if k!="phq"} for r in rows],open("markets.json","w"))
def agg(key,rows,title):
    print("\n==",title)
    G=collections.defaultdict(list)
    for r in rows:G[key(r)].append(r)
    print(f"{'group':34}{'mk':>4}{'fills':>6}{'ctr':>7}{'pair%':>6}{'pairedge':>9}{'resid$':>8}{'net':>8}{'unres':>6}{'rescost':>8}")
    for g in sorted(G):
        R=G[g];ct=sum(r['contracts'] for r in R);mt=sum(r['matched'] for r in R)
        pe=sum(r['pe'] for r in R);rs=sum(r['res'] for r in R if r['res'] is not None);un=sum(1 for r in R if r['res'] is None)
        print(f"{str(g):34}{len(R):4}{sum(r['n'] for r in R):6}{ct:7.0f}{(200*mt/ct if ct else 0):6.0f}{pe:9.2f}{rs:8.2f}{pe+rs:8.2f}{un:6}{sum(r['rc'] for r in R):8.2f}")
agg(lambda r:r["era"],rows,"by era (all)")
agg(lambda r:(r["era"][:1],r["cls"]),rows,"era x phase class")
T=[r for r in rows if r["cls"]!="untagged"]
agg(lambda r:r["cls"],T,"tagged markets by phase class")
agg(lambda r:(r["cls"],r["sport"]),T,"tagged: phase x sport")
# residual by phase of heavy side fills (pro rata)
print("\n== residual P&L attributed pro rata to phase of heavy-side fills (tagged-era markets)")
A=collections.Counter();C=collections.Counter()
for r in T:
    if r["heavy"] and r["res"] is not None:
        tot=sum(r["phq"][r["heavy"]].values())
        for p,n in r["phq"][r["heavy"]].items():A[p]+=float(r["res"])*float(n/tot);C[p]+=float(r["rc"])*float(n/tot)
print({k:round(v,2) for k,v in A.items()},"residual cost",{k:round(v,2) for k,v in C.items()})
# two-way flow
print("\n== two-way flow vs outcome (all markets with result)")
K=[r for r in rows if r["res"] is not None]
def b(r):
    net=r["pe"]+r["res"];return "profit" if net>0 else "flat0" if net==0 else "loss"
G=collections.defaultdict(list)
for r in K:G[b(r)].append(r)
for g,R in G.items():
    n=len(R);print(g,n,"avg fills %.1f"%(sum(r['n'] for r in R)/n),"both-sides %.0f%%"%(100*sum(r['both'] for r in R)/n),"avg alternations %.1f"%(sum(r['alt'] for r in R)/n),"pair%% %.0f"%(200*sum(r['matched'] for r in R)/sum(r['contracts'] for r in R)),"net %.2f"%sum(r['pe']+r['res'] for r in R))
agg(lambda r:("alt>=3" if r["alt"]>=3 else "alt1-2" if r["alt"]>=1 else "one-sided"),K,"by side alternations (two-way flow)")
agg(lambda r:(r["era"][:1],"alt>=3" if r["alt"]>=3 else "alt1-2" if r["alt"]>=1 else "one-sided"),K,"era x alternations")
agg(lambda r:r["sport"],K,"by sport (all eras)")
print("src",collections.Counter(r["src"] for r in rows))
