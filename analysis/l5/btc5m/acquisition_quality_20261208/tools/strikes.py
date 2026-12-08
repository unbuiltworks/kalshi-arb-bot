import json,subprocess,sys
ks=[l.split()[0] for l in open('jobs.txt')]
out={}
for i in range(0,len(ks),40):
    b=ks[i:i+40]; url="https://gamma-api.polymarket.com/markets?closed=true&limit=100&"+"&".join("slug="+k for k in b)
    d=json.loads(subprocess.run(["curl","-sf","-m","60",url],capture_output=True,check=True).stdout)
    for m in d:
        em=(m.get('events') or [{}])[0].get('eventMetadata') or {}
        out[m['slug']]={'ptb':em.get('priceToBeat'),'fin':em.get('finalPrice'),'tok':json.loads(m['clobTokenIds']),'op':json.loads(m['outcomePrices']),'res':m.get('resolutionSource')}
json.dump(out,open('strikes.json','w'));print(len(out),sum(v['ptb'] is not None for v in out.values()))
