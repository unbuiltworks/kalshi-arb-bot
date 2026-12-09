import json, sys, time, urllib.request, urllib.parse
G="https://gateway.polymarket.us"
def get(p, timeout=20):
    r=urllib.request.Request(G+p, headers={"User-Agent":"research-client/1.0","Accept":"application/json"})
    with urllib.request.urlopen(r, timeout=timeout) as f: return json.load(f)
def incentives_all(extra="", maxpages=60):
    out=[]; tok=""; pages=0
    while pages<maxpages:
        q="/v1/incentives?"+extra+(("&" if extra else "")+"pageToken="+urllib.parse.quote(tok) if tok else "")
        d=get(q); out+=d.get("programs") or []; tok=d.get("nextPageToken") or ""; pages+=1
        if not tok: break
    return out,pages
