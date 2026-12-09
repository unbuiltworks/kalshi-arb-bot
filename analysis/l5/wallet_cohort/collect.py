import json, time, random, os, sys, urllib.request, urllib.parse
D="https://data-api.polymarket.com/v2"; G="https://gamma-api.polymarket.com"
OUT="/tmp/claude-0/s/528723647497/scratchpad/cohort/raw"
T0=int(time.mktime((2026,11,9,0,0,0,0,0,0))); T1=int(time.mktime((2026,12,9,0,0,0,0,0,0)))
def get(url, tries=4):
    for i in range(tries):
        time.sleep(0.22)
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"research-client"}),timeout=40) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (400,404,410): return {"error":e.code}
            time.sleep(2*(i+1))
        except Exception: time.sleep(2*(i+1))
    return {"error":"fail"}
def pages(url, maxp):
    out=[]; cur=None
    for _ in range(maxp):
        u=url+("&cursor="+urllib.parse.quote(cur) if cur else "")
        d=get(u)
        if "data" not in d: break
        out+=d["data"]; p=d.get("pagination",{})
        if not p.get("has_more"): break
        cur=p.get("next_cursor")
    return out
def save(n,o): json.dump(o,open(f"{OUT}/{n}","w"))
random.seed(251)
# 1 tapes
if not os.path.exists(f"{OUT}/tape.json"):
    evs=[]
    for off in [0,50,100,150]:
        evs+=get(f"{G}/events?offset={off}&tag_slug=sports&closed=true&limit=50&end_date_min=2026-11-25&end_date_max=2026-12-08&order=volume&ascending=false")
    # diversify: by slug prefix, max 6 per prefix
    seen={};pick=[]
    for e in evs:
        pre=e["slug"].split("-")[0]
        if seen.get(pre,0)>=6: continue
        seen[pre]=seen.get(pre,0)+1; pick.append(e)
        if len(pick)>=45: break
    tape={}
    for e in pick:
        ms=sorted(e.get("markets",[]),key=lambda m:-float(m.get("volume") or 0))[:2]
        for m in ms:
            c=m["conditionId"]
            tape[c]={"event":e["slug"],"rows":pages(f"{D}/trades?condition={c}&limit=500&takerOnly=false",6)}
        print("tape",e["slug"],flush=True)
    save("tape.json",tape)
tape=json.load(open(f"{OUT}/tape.json"))
# 2 leaderboard
if not os.path.exists(f"{OUT}/lb_top.json"):
    save("lb_top.json",pages(f"{D}/leaderboard?category=SPORTS&timePeriod=MONTH&orderBy=PNL&limit=50",6))
lb=json.load(open(f"{OUT}/lb_top.json"))
# 3 sample
if not os.path.exists(f"{OUT}/sample.json"):
    S={}
    lbw=[x["user_id"].lower() for x in lb]
    idx=sorted(set(list(range(0,10))+random.sample(range(10,len(lbw)),25)))
    for i in idx: S[lbw[i]]="lb_top"
    cnt={}
    for c,v in tape.items():
        for r in v["rows"]: w=r["proxy_wallet"].lower(); cnt[w]=cnt.get(w,0)+1
    ws=sorted([w for w in cnt if w not in S],key=lambda w:cnt[w])
    n=len(ws); terc=[ws[:n//3],ws[n//3:2*n//3],ws[2*n//3:]]
    for k,t in enumerate(terc):
        for w in random.sample(t,min(len(t),45)): S[w]=f"tape_t{k+1}"
    save("sample.json",S)
S=json.load(open(f"{OUT}/sample.json")); print("sample",len(S),flush=True)
# 4 per wallet
os.makedirs(f"{OUT}/w",exist_ok=True)
for i,w in enumerate(S):
    f=f"{OUT}/w/{w}.json"
    if os.path.exists(f): continue
    r={"lb":{p:get(f"{D}/leaderboard?category=SPORTS&timePeriod={p}&orderBy=PNL&user={w}").get("data") for p in ["WEEK","MONTH","ALL"]},
       "lb_all":get(f"{D}/leaderboard?category=OVERALL&timePeriod=MONTH&orderBy=PNL&user={w}").get("data"),
       "act":pages(f"{D}/activity?user={w}&limit=500&start={T0}&end={T1}",12),
       "tk":pages(f"{D}/trades?user={w}&limit=500&takerOnly=true",2),
       "al":pages(f"{D}/trades?user={w}&limit=500&takerOnly=false",2)}
    save(f"w/{w}.json",r); print("w",i,len(r["act"]),flush=True)
# 5 resolutions
conds=set()
for w in S:
    for a in json.load(open(f"{OUT}/w/{w}.json"))["act"]:
        if a.get("condition_id"): conds.add(a["condition_id"])
res=json.load(open(f"{OUT}/res.json")) if os.path.exists(f"{OUT}/res.json") else {}
todo=[c for c in conds if c not in res]; print("conds",len(conds),"todo",len(todo),flush=True)
for k in range(0,len(todo),40):
    b=todo[k:k+40]; q="&".join("condition_ids="+c for c in b)
    for cl in ["true","false"]:
        d=get(f"{G}/markets?{q}&closed={cl}&limit=100")
        if isinstance(d,list):
            for m in d:
                ev=(m.get("events") or [{}])[0]
                res[m["conditionId"]]={"o":m.get("outcomes"),"p":m.get("outcomePrices"),"closed":m.get("closed"),"ev":ev.get("slug"),"tags":m.get("sportsMarketType") or m.get("category"),"q":m.get("question")}
    for c in b: res.setdefault(c,None)
    if k%800==0: save("res.json",res); print("res",k,flush=True)
save("res.json",res); print("DONE",flush=True)
