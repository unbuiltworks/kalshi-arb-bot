import json,subprocess,concurrent.futures as cf,sys
f=json.load(open(sys.argv[1]))
slugs=sorted({x['slug'] for x in f})
def get(s):
    try:
        o=subprocess.run(['curl','-s','-m','20','https://gateway.polymarket.us/v1/market/slug/'+s],capture_output=True,text=True).stdout
        m=json.loads(o)['market']
        longs=[x for x in m.get('marketSides',[]) if x.get('long')]
        return s,{'closed':m.get('closed'),'yes_px':longs[0].get('price') if longs else None,'type':m.get('sportsMarketType') or m.get('marketType'),'start':m.get('gameStartTime'),'end':m.get('endDate')}
    except Exception as e: return s,{'err':str(e)[:80]}
with cf.ThreadPoolExecutor(12) as ex: out=dict(ex.map(get,slugs))
json.dump(out,open(sys.argv[2],'w'),indent=0)
