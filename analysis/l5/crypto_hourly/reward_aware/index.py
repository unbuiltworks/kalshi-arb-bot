"""Read-only capture of the venue's public reference-index candles (/v1/asset-prices/history, 1S). Research only."""
import json, sys, time
sys.path.insert(0, sys.argv[1]); import lib
STOP=float(sys.argv[2]); out=open(sys.argv[1]+"/index_1s.jsonl","a"); last=int(time.time())-3500
while time.time()<STOP:
    t0=time.time()
    try:
        d=lib.get(f"/v1/asset-prices/history?assets=crypto:btc&assets=crypto:eth&assets=crypto:sol&assets=crypto:xrp&from={last}&to=0&bucket=ASSET_PRICE_BUCKET_1S")
        mx=last
        for s in d.get("series") or []:
            c=[[x["timestamp"],x["close"],x.get("tickCount")] for x in s.get("candles") or [] if x["timestamp"]>=last]
            if c: mx=max(mx,c[-1][0])
            out.write(json.dumps({"t":t0,"a":s["asset"]["symbol"],"c":c})+"\n")
        out.flush(); last=max(last,mx-2)
    except Exception as e:
        out.write(json.dumps({"t":t0,"err":str(e)[:200]})+"\n"); out.flush()
    time.sleep(max(1,20-(time.time()-t0)))
