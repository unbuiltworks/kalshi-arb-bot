import json,collections,datetime as dt
T='/tmp/claude-0/s/528723647497/scratchpad/'
R=json.load(open(T+'fcvtape/steps.json')); R.sort(key=lambda r:r['utc'])
ts=lambda s:dt.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp()
F={f['oid']:f['role'] for f in json.load(open(T+'fcvwork/fills.json'))}
# reuse role classification from build.py by exec of its first part
src=open(T+'fcvwork/build.py').read().split('seen=set()')[0]
g={};exec(src,g); role=g['role']
O={};W=collections.defaultdict(list)
for r in R:
  w=r['market'][-5:]; t=ts(r['utc']); W[w].append(r)
  for side,px,qty,oid in r.get('placed') or []:
    O[oid]=dict(oid=oid,w=w,side=side,px=float(px),q=float(qty),t0=t,tin=r.get('t_in_window_s'),pu=r.get('p_up'),bid=r.get('bid'),ask=r.get('ask'),role=role.get(oid,'?'),fills=[],tend=None,
      arm=(r.get('winwin_fcv_arm') or {}).get('arm'))
  for oid in r.get('cancelled') or []:
    if oid in O and O[oid]['tend'] is None: O[oid]['tend']=t
  for side,qty,px,oid in r.get('fills') or []:
    if oid in O: O[oid]['fills'].append((t,float(qty),float(px)))
    else: O.setdefault('_orphan',[]).append((w,side,qty,px,oid))
orph=O.pop('_orphan',[])
json.dump(dict(orders=list(O.values()),orphans=orph),open('orders.json','w'))
print(len(O),'orders',len(orph),'orphan fills',orph[:5])
for w in ['0725z','0740z']:
  print('==',w)
  for o in sorted([o for o in O.values() if o['w']==w],key=lambda o:o['t0']):
    print(round(o['tin']),o['side'],o['px'],o['q'],o['role'],sum(f[1] for f in o['fills']))
