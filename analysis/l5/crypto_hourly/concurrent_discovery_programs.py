import urllib.parse
import json,urllib.request,collections,sys,re
B="https://gateway.polymarket.us"
def g(p):
    r=urllib.request.Request(B+p,headers={"User-Agent":"research-client/1.0"})
    return json.load(urllib.request.urlopen(r,timeout=30))
evs=[];off=0
while True:
    d=g(f"/v1/events?limit=100&offset={off}&active=true&closed=false")
    L=d.get("events",d) if isinstance(d,dict) else d
    if not L: break
    evs+=L; off+=len(L)
    if len(L)<100: break
ser=collections.defaultdict(list)
for e in evs:
    ss=(e.get("seriesSlug") or "")
    if not re.search(r"btc|bitcoin|eth|sol|xrp|crypto",ss+(e.get("slug") or "")): continue
    for m in e.get("markets") or []: ser[ss].append(m)
out={}
for ss,ms in sorted(ser.items()):
    syms=[m.get("slug") for m in ms][:60]
    inc={}
    try:
        q="&".join("symbols="+urllib.parse.quote(s) for s in syms[:30])
        inc=g("/v1/incentives?"+q)
    except Exception as ex: inc={"err":str(ex)}
    rows=inc.get("incentives",inc) if isinstance(inc,dict) else inc
    out[ss]={"n":len(ms),"sample":syms[:2],"inc":rows if isinstance(rows,list) else inc,
             "mkeys":sorted(ms[0].keys())}
    print(ss,len(ms),"inc_rows",len(rows) if isinstance(rows,list) else rows)
json.dump(out,open(sys.argv[1],"w"),default=str)
