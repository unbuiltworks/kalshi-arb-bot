import json,urllib.request,datetime as dt,os,sys,time
G="https://gateway.polymarket.us"
def get(u):
    for i in range(4):
        try: return json.load(urllib.request.urlopen(u,timeout=20))
        except Exception as e: err=e; time.sleep(1+i)
    print('FAIL',u,err); return None
for day in sys.argv[1:]:
    d0=int(dt.datetime.fromisoformat(day+"T00:00:00+00:00").timestamp())
    idx={}
    for h in range(-1,24):
        a=d0+h*3600; j=get(f"{G}/v1/asset-prices/history?assets=crypto:btc&bucket=ASSET_PRICE_BUCKET_1S&from={a}&to={a+3600}")
        if j:
            for c in j['series'][0]['candles']: idx[c['timestamp']]=float(c['close'])
    json.dump(idx,open(f"data/idx_{day}.json","w"))
    meta={}
    for m in range(0,1440,5):
        hh,mm=divmod(m,60); slug=f"cpc-btc-updown-5m-{day}-{hh:02d}{mm:02d}z"
        j=get(f"{G}/v1/market/slug/{slug}")
        if not j: continue
        t=j['market'].get('assetPriceTerms') or {}
        meta[slug]=dict(ptb=(t.get('priceToBeat') or {}).get('value'),settle=(t.get('settlementPrice') or {}).get('value'),ws=t.get('windowStart'),we=t.get('windowEnd'),idx=t.get('indexSymbol'),status=j['market'].get('status'),op=j['market'].get('outcomePrices'))
    json.dump(meta,open(f"data/meta_{day}.json","w"))
    print(day,len(idx),len(meta))
