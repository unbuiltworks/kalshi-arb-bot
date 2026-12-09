import json, urllib.request, collections, time
def get(u):
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research-client"}), timeout=30) as r: return json.load(r)
        except Exception as e: err=e; time.sleep(2)
    return {}
d=json.load(open("us_details.json"))
want=["nfl-was-ari-2026-11-29","nfl-lv-cle-2026-11-29","nba-bos-sa-2026-11-29","nba-lal-mem-2026-11-29"]
want+= [k for k in d if k.startswith("nhl-") and "11-29" in k][:2]+[k for k in d if k.startswith("cbb-") and "11-29" in k][:2]+[k for k in d if k.startswith("cfb-")][:2]
out=collections.defaultdict(lambda:[0,0,set(),None])
for ev in want:
    ms=[m for m in d[ev].get("markets") or [] if m.get("active") and not m.get("closed")]
    typ={m["slug"]:m.get("sportsMarketType") for m in ms}
    sl=list(typ)
    for i in range(0,len(sl),10):
        r=get("https://gateway.polymarket.us/v1/incentives?"+"&".join("symbols="+x for x in sl[i:i+10]))
        got={p.get("marketSlug"):p for p in r.get("programs") or []}
        for s in sl[i:i+10]:
            k=(ev.split("-")[0],typ[s]); out[k][0]+=1
            if s in got:
                out[k][1]+=1
                for tp in got[s].get("timePeriods") or []:
                    out[k][2].add((tp.get("programId"),tp.get("rewardPool"),tp.get("status"),tp.get("period")))
                out[k][3]=out[k][3] or got[s]
json.dump({"|".join(k):[v[0],v[1],sorted(map(str,v[2])),v[3]] for k,v in out.items()},open("incentives.json","w"),indent=1)
for k in sorted(out):
    if out[k][1]: print(k,out[k][0],out[k][1],sorted(map(str,out[k][2]))[:3])
print("families with no programme:",sum(1 for k in out if not out[k][1]),"of",len(out))
