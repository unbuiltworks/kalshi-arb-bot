import json,sys,urllib.request,urllib.parse,os,time
OUT=sys.argv[1]
def get(url):
    for i in range(5):
        try:
            import subprocess; return json.loads(subprocess.run(["curl","-sf","-m","30",url],capture_output=True,check=True).stdout)
        except Exception as e:
            time.sleep(2*(i+1))
    raise RuntimeError(url)
def fetch(slug,cid):
    fn=f"{OUT}/{slug}.json"
    if os.path.exists(fn): return 0
    rows=[];cur=None;n=0
    while True:
        q={'condition':cid,'limit':1000}
        if cur:q['cursor']=cur
        d=get("https://data-api.polymarket.com/v2/trades?"+urllib.parse.urlencode(q))
        for x in d['data']:
            rows.append([x['timestamp'],x['outcome_index'],x['side'],round(x['price'],4),round(x['size'],2),x['proxy_wallet'][:10]])
        n+=1
        p=d['pagination']
        if not p.get('has_more') or n>60: break
        cur=p['next_cursor']
    json.dump(rows,open(fn+'.tmp'+str(os.getpid()),'w'));os.rename(fn+'.tmp'+str(os.getpid()),fn);return n
if __name__=='__main__':
    from concurrent.futures import ThreadPoolExecutor
    jobs=[l.split() for l in open(sys.argv[2])]
    with ThreadPoolExecutor(int(sys.argv[3]) if len(sys.argv)>3 else 8) as ex:
        for i,r in enumerate(ex.map(lambda j:fetch(*j),jobs)):
            if i%100==0: print(i,r,flush=True)
