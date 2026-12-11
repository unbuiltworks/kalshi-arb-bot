import json,subprocess,urllib.parse,sys,time,collections
from datetime import datetime,timezone,timedelta
G="https://gateway.polymarket.us"
def get(p):
    for i in range(3):
        o=subprocess.run(['curl','-s','-m','30',G+p],capture_output=True,text=True).stdout
        try: return json.loads(o)
        except Exception: time.sleep(1)
    return {}
now=datetime.now(timezone.utc)
lo=(now-timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%SZ"); hi=(now+timedelta(hours=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
evs={};off=0
while off<5000:
    d=get(f"/v1/events?active=true&closed=false&categories=sports&limit=500&offset={off}&startDateMin={lo}&startDateMax={hi}")
    e=d.get('events') or []
    new=0
    for x in e:
        if x['slug'] not in evs: evs[x['slug']]=x; new+=1
    if len(e)<500 or new==0: break
    off+=500; time.sleep(0.3)
mk={}
for e in evs.values():
    for m in e.get('markets') or []:
        if m.get('closed'): continue
        mk[m['slug']]={'type':m.get('sportsMarketType'),'event':e['slug'],'series':e.get('seriesSlug'),'start':m.get('gameStartTime') or e.get('startTime'),'live':e.get('live'),'q':m.get('question')}
print('events',len(evs),'markets',len(mk),file=sys.stderr)
progs={};sl=sorted(mk)
for i in range(0,len(sl),40):
    ch=sl[i:i+40]
    d=get("/v1/incentives?"+"&".join("symbols="+urllib.parse.quote(s,safe='') for s in ch))
    for p in d.get('programs') or []:
        if p.get('marketSlug') in mk: progs[p['marketSlug']]=p
    time.sleep(0.25)
print('with programs',len(progs),file=sys.stderr)
json.dump({'fetched_at':now.isoformat(),'markets':mk,'programs':progs},open('slate.json','w'))
