import json,subprocess,concurrent.futures as cf
slugs=sorted({json.loads(l)['slug'] for l in open('br_act.jsonl') if 'btc-updown-5m' in l})
def g(s):
    try:
        r=subprocess.run(['curl','-s','-m','20','https://gamma-api.polymarket.com/events?slug='+s],capture_output=True,text=True).stdout
        m=json.loads(r)[0]['markets'][0]; return s,{'op':json.loads(m['outcomePrices']),'oc':json.loads(m['outcomes']),'closed':m.get('closed')}
    except Exception as e: return s,None
out={}
with cf.ThreadPoolExecutor(16) as ex:
    for s,v in ex.map(g,slugs):
        if v: out[s]=v
json.dump(out,open('brout/outcomes_br.json','w')); print(len(slugs),len(out))
