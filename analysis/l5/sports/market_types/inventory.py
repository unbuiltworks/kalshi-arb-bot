"""Fresh paired inventory: for each event (NBA/NHL/NFL/CBB/CFB, starting 28 Nov..1 Dec) read the US event detail and the
international event back to back, classify + resolve every market; coverage by sport x kind x period; reasons; incentives."""
import json, sys, time, urllib.request, collections
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, sys.argv[1])
from src import pmus_market_types as MT
def get(u):
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "research-client"}), timeout=30) as r: return json.load(r)
        except Exception as e: err = e; time.sleep(2)
    return None
evs=[e["slug"] for e in json.load(open("us_events.json")) if e["slug"].split("-")[0] in ("nba","nhl","nfl","cbb","cfb")
     and "2026-11-28"<=(e.get("startTime") or "")[:10]<="2026-12-01" and (e.get("marketCounts") or {}).get("numMarkets",0)>1]
PER=("fg","1h","2h","q1","q2","q3","q4","p1","p2","p3")
def one(ev):
    d=get("https://gateway.polymarket.us/v1/events/slug/"+ev); ie=get("https://gamma-api.polymarket.com/events?slug="+ev)
    ue=(d or {}).get("event") or {}
    rows=[]
    for m in ue.get("markets") or []:
        if m.get("closed") or not m.get("active"): continue
        k=MT.kind_of(m)
        if k=="moneyline": continue
        row={"ev":ev,"slug":m["slug"],"type":m.get("sportsMarketType"),"kind":k,"period":None,"why":None,
             "ub":(m.get("bestBidQuote") or {}).get("value"),"ua":(m.get("bestAskQuote") or {}).get("value")}
        try:
            spec=MT.classify(m); row["kind"]=spec["kind"]; row["period"]=spec["period"]
            try:
                r=MT.resolve(spec,m,ie,periods=PER,prop_yes_only=True); row.update(why="ok",intl=r["intl_slug"],idx=r["index"],gap=r["price_gap"],tok=r["token"])
            except MT.Refusal as x:
                row["why"]=x.why
                if x.why in("price_sanity_failed","orientation_price_reversed","orientation_unverified:no_two_sided_price"): row["structural"]=True
        except MT.Refusal as x: row["why"]="classify:"+x.why
        rows.append(row)
    return {"ev":ev,"intl":bool(ie),"live":(ue.get("eventState") or {}).get("period") if isinstance(ue.get("eventState"),dict) else None,"start":ue.get("startTime"),"rows":rows}
with ThreadPoolExecutor(4) as p: out=list(p.map(one,evs))
json.dump(out,open("inv2.json","w")); print(len(out), sum(len(o["rows"]) for o in out))
