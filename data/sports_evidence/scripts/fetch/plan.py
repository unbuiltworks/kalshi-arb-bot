# plan.py init  -> creates chunks from remaining ranges; plan.py next N -> prints next N pending chunks; ingest via ing2.py
import json,sys,os
from datetime import datetime,timedelta,timezone
ST=os.path.dirname(os.path.abspath(__file__))+'/state.json'
def P(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def F(d): return d.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:23]+'Z'
if sys.argv[1]=='init':
    rem={'c04':('2026-11-22T21:05:00Z','2026-11-22T21:41:26.921Z',60),
         'c05':('2026-11-23T16:45:00Z','2026-11-23T19:13:02.389Z',18),
         'c06':('2026-11-24T00:50:00Z','2026-11-24T02:21:51.965Z',22),
         'c09':('2026-11-28T15:45:00Z','2026-11-28T19:30:31.667Z',12),
         'c10':('2026-11-28T21:45:00Z','2026-11-29T03:25:26.534Z',16),
         'c11':('2026-11-29T04:58:00Z','2026-11-29T05:43:37.795Z',60),
         'c12':('2026-11-29T17:15:00Z','2026-11-30T01:09:50.287Z',12),
         'c14':('2026-11-30T16:00:00Z','2026-11-30T20:45:30.654Z',6)}
    ch=[]
    for c,(a,b,m) in rem.items():
        a=P(a);b=P(b)
        while a<b:
            e=min(b,a+timedelta(minutes=m)); ch.append({'c':c,'s':F(a),'e':F(e),'st':'todo'}); a=e
    json.dump(ch,open(ST,'w'),indent=0); print(len(ch))
elif sys.argv[1]=='next':
    ch=json.load(open(ST)); todo=[x for x in ch if x['st']=='todo']
    print(len(todo),'todo'); 
    for x in todo[:int(sys.argv[2])]: print(x['c'],x['s'],x['e'])
