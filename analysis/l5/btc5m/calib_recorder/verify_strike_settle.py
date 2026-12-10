import json,urllib.request,datetime as dt,time,sys
G="https://gateway.polymarket.us"
def get(u):
    with urllib.request.urlopen(urllib.request.Request(G+u,headers={"Accept":"application/json"}),timeout=10) as r: return json.loads(r.read())
def ep(s): return int(dt.datetime.fromisoformat(s.replace("Z","+00:00")).timestamp())
start=dt.datetime(2026,12,10,0,0,tzinfo=dt.timezone.utc); out=[]
now=time.time()
for i in range(0,24*12):
    ws=start+dt.timedelta(minutes=5*i)
    if ws.timestamp()+300>now-120: break
    slug="cpc-btc-updown-5m-"+ws.strftime("%Y-%m-%d-%H%Mz")
    try: m=get("/v1/market/slug/"+slug)["market"]
    except Exception as e: out.append({"slug":slug,"err":str(e)}); continue
    t=m["assetPriceTerms"]; W0,W1=ep(t["windowStart"]),ep(t["windowEnd"])
    c=get(f"/v1/asset-prices/history?assets=crypto:btc&bucket=ASSET_PRICE_BUCKET_1S&from={W0-3}&to={W1+2}")["series"][0]["candles"]
    by={x["timestamp"]:(x["close"],x["tickCount"]) for x in c}
    k=t["priceToBeat"]["value"]; sp=(t.get("settlementPrice") or {}).get("value")
    out.append({"slug":slug,"strike":k,"cand_ws_m1":by.get(W0-1),"cand_ws":by.get(W0),"settle_px":sp,
     "cand_we_m1":by.get(W1-1),"cand_we":by.get(W1),"outcomePrices":m.get("outcomePrices"),
     "implied_up":None if by.get(W1-1) is None else float(by[W1-1][0])>=float(k)})
json.dump(out,open(sys.argv[1],"w"),indent=0)
