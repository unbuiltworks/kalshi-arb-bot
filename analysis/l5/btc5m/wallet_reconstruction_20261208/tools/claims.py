import json,collections,math,datetime as dt
OUT=json.load(open('outcomes.json'))
r=json.load(open('bosona_recon.json'))['res']
def sub(a,b):
    A=int(dt.datetime.fromisoformat(a).timestamp());B=int(dt.datetime.fromisoformat(b).timestamp())
    g=[x for x in r if A<=x['T']<B]; return len(g),sum(x['cost'] for x in g),sum(x['merged']+x['redeemed'] for x in g),sum(x['net'] for x in g),sum(x['net']>0 for x in g),[x['net'] for x in g]
for lab,a,b in [('Oct30-Nov10 ET','2026-10-30T04:00+00:00','2026-11-11T05:00+00:00'),('Oct30-Nov10 UTC','2026-10-30T00:00+00:00','2026-11-11T00:00+00:00'),('Oct30-Nov3 ET','2026-10-30T04:00+00:00','2026-11-04T05:00+00:00'),('Nov1-7 ET','2026-11-01T04:00+00:00','2026-11-08T05:00+00:00')]:
    n,c,p,net,w,nets=sub(a,b); L=[v for v in nets if v<=0]; W=[v for v in nets if v>0]
    print(lab,'windows',n,'cost',round(c),'merged+redeemed',round(p),'net',round(net,2),'winners',w,round(sum(W)/len(W),2),'losers',n-w,round(sum(L)/len(L),2),'per window',round(net/n,2))
x=[x for x in r if x['s']=='btc-updown-5m-1794242100'][0]
print({k:x[k] for k in ('win','n','qU','qD','cost','merged','redeemed','net','matched','resid','M','R','H')})
rows=[json.loads(l) for l in open('bosona.jsonl') if 'btc-updown-5m-1794242100' in l]
c=collections.defaultdict(lambda:[0,0])
for y in rows:
    if y['type']=='TRADE': c[y['outcome']][0]+=y['size']; c[y['outcome']][1]+=y['usdc_size']
print(dict(c),[ (y['type'],y['size'],y['usdc_size'],y['timestamp']-1794242100) for y in rows if y['type']!='TRADE'])
# window-clustered SE of total net per window and late-cheap incremental
nets=[x['net'] for x in r]; n=len(nets); m=sum(nets)/n; sd=math.sqrt(sum((v-m)**2 for v in nets)/(n-1)); print('net/window mean',round(m,2),'SE',round(sd/math.sqrt(n),2),'t',round(m/(sd/math.sqrt(n)),2))
lw=[x['late_pay']-x['late_cost'] for x in r if x['late_n']]; n=len(lw); m=sum(lw)/n; sd=math.sqrt(sum((v-m)**2 for v in lw)/(n-1)); print('late cheap incr per window',n,round(m,2),'SE',round(sd/math.sqrt(n),2),'sum',round(sum(lw)))
