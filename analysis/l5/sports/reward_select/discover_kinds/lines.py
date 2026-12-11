import json,subprocess,urllib.parse,sys,time,collections
G="https://gateway.polymarket.us"
def get(p):
    for i in range(3):
        o=subprocess.run(['curl','-s','-m','30',G+p],capture_output=True,text=True).stdout
        try: return json.loads(o)
        except Exception: time.sleep(1)
    return {}
d=json.load(open('slate.json'));mk=d['markets']
evs=sorted({m['event'] for m in mk.values()})
# sample: all events whose series is a major league (nba,nhl,nfl,cfb,cbb,wcbb, soccer leagues) + 10 per other
pick=[]; per=collections.Counter()
for e in evs:
    k=e.split('-')[0]
    pref=e.split('-')[1] if '-' in e else e
    pick.append(e)
print('events',len(pick),file=sys.stderr)
allm={}
for i,e in enumerate(pick):
    r=get("/v1/events?slug="+urllib.parse.quote(e))
    for ev in r.get('events') or []:
        for m in ev.get('markets') or []:
            if m.get('closed'): continue
            allm[m['slug']]={'type':m.get('sportsMarketType'),'event':e,'start':m.get('gameStartTime'),'q':m.get('question'),'line':m.get('line')}
    time.sleep(0.25)
print('markets',len(allm),file=sys.stderr)
progs={};sl=sorted(s for s in allm if s not in d['programs'])
for i in range(0,len(sl),40):
    ch=sl[i:i+40]
    r=get("/v1/incentives?"+"&".join("symbols="+urllib.parse.quote(s,safe='') for s in ch))
    for p in r.get('programs') or []:
        if p.get('marketSlug') in allm: progs[p['marketSlug']]=p
    time.sleep(0.25)
progs.update({s:p for s,p in d['programs'].items()})
print('with programs',len(progs),file=sys.stderr)
json.dump({'markets':allm,'programs':progs},open('lines.json','w'))
