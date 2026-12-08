import sys;sys.path.insert(0,'.');from base import *
import json,csv,pickle
D=SP+'opening2/'
T={**json.load(open(D+'tape_train.json')),**json.load(open(D+'tape_hold.json'))}
rows=[]  # grid rows: src,ws,t,mid,bid,ask,y,pe,pc
for w,Tw in T.items():
    ws=wsof('2026-12-08',w)
    if ws not in M: continue
    for t in range(5,295,5):
        b=sim.book(Tw,ws+t)
        if not b or not(0<b[0]<b[1]<1): continue
        rows.append(dict(src='tape',ws=ws,t=t,bid=b[0],ask=b[1],mid=(b[0]+b[1])/2,y=M[ws]['y'],pe=existing(ws,ws+t)))
for r in csv.DictReader(open(SP+'friday/steps.csv')):
    ws=wsof('2026-12-04',r['window'])
    if ws not in M or not r['yes_bid'] or not r['yes_ask']: continue
    bi,a=float(r['yes_bid']),float(r['yes_ask'])
    if not(0<bi<a<1): continue
    now=dt.datetime.fromisoformat(r['utc']).timestamp()
    rows.append(dict(src='fri_step',ws=ws,t=now-ws,bid=bi,ask=a,mid=(bi+a)/2,y=M[ws]['y'],pe=existing(ws,now),plog=float(r['p_up']) if r['p_up'] else None))
for f in glob.glob(SP+'campaign_1*/w1*.json') if (glob:=__import__('glob')) else []:
    for x in json.load(open(f))['deploy']:
        m=x['message']
        if not m.startswith('L5_BTC5M_STEP'): continue
        s=json.loads(m[14:])
        if not s.get('bid') or not s.get('ask'): continue
        ws=wsof('2026-12-08',s['market'][-5:]); bi,a=float(s['bid']),float(s['ask'])
        if ws not in M or not(0<bi<a<1): continue
        rows.append(dict(src='dec_step',ws=ws,t=s['t_in_window_s'],bid=bi,ask=a,mid=(bi+a)/2,y=M[ws]['y'],pe=existing(ws,ws+s['t_in_window_s']),plog=None if s.get('p_up') is None else float(s['p_up'])))
# dedupe step rows per (ws,round t)
seen=set();R=[]
for r in rows:
    k=(r['src'],r['ws'],round(r['t']))
    if k in seen: continue
    seen.add(k);R.append(r)
pickle.dump(R,open('rows.pkl','wb'))
import collections;print(collections.Counter(r['src'] for r in R),collections.Counter((r['src'],r['pe'] is None) for r in R))
