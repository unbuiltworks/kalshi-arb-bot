import json,time,urllib.request,sys
UA={"User-Agent":"research-sampler/1.0"}
S=sys.argv[1]; N=int(sys.argv[2])
def g(u):
    t=time.time(); b=json.loads(urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=8).read()); return b,time.time()-t
out=[]
for i in range(N):
    t=time.time()
    try:
        bk,_=g(f"https://gateway.polymarket.us/v1/markets/{S}/book"); bb,_=g(f"https://gateway.polymarket.us/v1/markets/{S}/bbo")
    except Exception as e: print('err',e); continue
    md=bk.get('marketData') or {}
    b=max((float(x['px']['value']) for x in md.get('bids') or []),default=None); a=min((float(x['px']['value']) for x in md.get('offers') or []),default=None)
    out.append({'t':t,'book':[b,a],'book_ts':md.get('transactTime') or bk.get('transactTime'),'bbo':bb})
    time.sleep(max(0,0.7-(time.time()-t)))
json.dump(out,open(f'bookvbbo_{S[-20:]}.json','w'))
print(json.dumps(out[0])[:1500])
