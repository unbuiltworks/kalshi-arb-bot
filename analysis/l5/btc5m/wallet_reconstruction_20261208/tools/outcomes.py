import json,sys,glob,urllib.request,urllib.parse,time,os
slugs=set()
for f in sys.argv[1:]:
    for l in open(f):
        s=json.loads(l)['slug']
        if s.startswith('btc-updown-5m-'): slugs.add(s)
out='outcomes.json'; have=json.load(open(out)) if os.path.exists(out) else {}
todo=sorted(slugs-set(have)); print(len(slugs),len(todo))
for i in range(0,len(todo),40):
    q=urllib.parse.urlencode([('slug',s) for s in todo[i:i+40]]+[('limit',100),('closed','true')])
    for k in range(5):
        try:
            d=json.loads(urllib.request.urlopen(urllib.request.Request('https://gamma-api.polymarket.com/markets?'+q,headers={'User-Agent':'research-client'}),timeout=60).read());break
        except Exception as e: print(e); time.sleep(3)
    for m in d:
        have[m['slug']]={'op':json.loads(m.get('outcomePrices') or '[]'),'oc':json.loads(m.get('outcomes') or '[]'),'closed':m.get('closed'),'fee':m.get('feesEnabled'),'cid':m.get('conditionId')}
    time.sleep(0.2)
json.dump(have,open(out,'w')); print('got',len(have))
