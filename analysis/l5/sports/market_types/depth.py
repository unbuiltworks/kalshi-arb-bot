"""One-shot two-venue book snapshot for verified pairs (up to 15 per sport x kind x period, nearest 50/50): spread and
top-of-book / top-3 size on both venues. Public GETs. usage: depth.py inv2.json"""
import json, sys, time, urllib.request, collections
from concurrent.futures import ThreadPoolExecutor
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research-client"}), timeout=15) as r: return json.load(r)
    except Exception: return None
inv=json.load(open(sys.argv[1])); by=collections.defaultdict(list)
for o in inv:
    for r in o["rows"]:
        if r["why"]=="ok" and r.get("ub") and r.get("ua"):
            mid=(float(r["ub"])+float(r["ua"]))/2
            if 0.15<=mid<=0.85: by[(o["ev"].split("-")[0],r["kind"],r["period"])].append((abs(mid-.5),r["slug"],r["tok"]))
pairs=[(k,s,t) for k,v in by.items() for _d,s,t in sorted(v)[:15]]
def one(x):
    k,s,t=x
    u=get("https://gateway.polymarket.us/v1/markets/%s/book"%s); i=get("https://clob.polymarket.com/book?token_id="+t)
    try:
        d=u["marketData"]; ub=sorted(((float(a["px"]["value"]),float(a["qty"])) for a in d.get("bids") or []),reverse=True); ua=sorted((float(a["px"]["value"]),float(a["qty"])) for a in d.get("offers") or [])
        ib=sorted(((float(a["price"]),float(a["size"])) for a in i.get("bids",[])),reverse=True); ia=sorted((float(a["price"]),float(a["size"])) for a in i.get("asks",[]))
        if not(ub and ua and ib and ia): return k,None
        return k,{"us_sp":ua[0][0]-ub[0][0],"us_top":min(ub[0][1],ua[0][1]),"us_top3":min(sum(q for _p,q in ub[:3]),sum(q for _p,q in ua[:3])),
                  "in_sp":ia[0][0]-ib[0][0],"in_top":min(ib[0][1],ia[0][1]),"in_top3_usd":min(sum(p*q for p,q in ib[:3]),sum((1-p)*q for p,q in ia[:3]))}
    except Exception: return k,None
with ThreadPoolExecutor(6) as p: res=list(p.map(one,pairs))
agg=collections.defaultdict(list)
for k,v in res:
    agg[k].append(v)
med=lambda xs: sorted(xs)[len(xs)//2] if xs else float("nan")
print("| sport | kind | period | pairs sampled | two-sided both venues | US spread c (median) | US top size | US top-3 size | intl spread c (median) | intl <=3c wide | intl top size | intl top-3 $ |"); print("|---|---|---|---|---|---|---|---|---|---|---|---|")
out={}
for k in sorted(agg):
    ok=[v for v in agg[k] if v]
    if not ok: print("| %s | %s | %s | %d | 0 | - | - | - | - | - | - | - |"%(k+(len(agg[k]),))); continue
    row=(len(agg[k]),len(ok),med([v["us_sp"] for v in ok])*100,med([v["us_top"] for v in ok]),med([v["us_top3"] for v in ok]),med([v["in_sp"] for v in ok])*100,
         sum(1 for v in ok if v["in_sp"]<=0.03+1e-9)/len(ok)*100,med([v["in_top"] for v in ok]),med([v["in_top3_usd"] for v in ok]))
    out["|".join(k)]=row
    print("| %s | %s | %s | %d | %d | %.1f | %.0f | %.0f | %.1f | %.0f%% | %.0f | %.0f |"%(k+row))
json.dump(out,open("depth.json","w"),indent=1)
