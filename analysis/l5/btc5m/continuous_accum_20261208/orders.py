import json,glob,datetime as dt,os
SP=os.environ.get('L5_ACCUM_DATA',__import__('os').environ['L5_ACCUM_DATA'])+'/'
def ts(u): return dt.datetime.fromisoformat(u.replace('Z','+00:00')[:26]+'+00:00' if 'Z' in u else u).timestamp()
def tsz(u):
    u=u.rstrip('Z'); h,f=(u.split('.')+['0'])[:2]; return dt.datetime.fromisoformat(h+'+00:00').timestamp()+float('0.'+f)
O={};DEP={}
for f in sorted(glob.glob(SP+'campaign_1630/w1*.json')+glob.glob(SP+'campaign_1845/w1*.json')):
  for x in json.load(open(f))['deploy']:
    m=x['message']
    if m.startswith('L5_BTC5M_STEP'):
      s=json.loads(m[14:]); d=s.get('depth') or {}
      for p in s.get('placed') or []: DEP[p[3]]=(s['market'][-5:],d.get('bid'),d.get('bid_shares'),d.get('ask'),d.get('ask_shares'))
    elif m.startswith('L5_BTC5M_SESSION_REPORT'):
      s=json.loads(m[len('L5_BTC5M_SESSION_REPORT '):])
      for o in s.get('orders') or []:
        v=o.get('venue') or {}; i=o.get('venue_order_id')
        if i and v.get('createTime'): O[i]=dict(id=i,w=s['market'][-5:],side=o['side'],px=float(o['price']),state=v.get('state','')[12:],
             t0=tsz(v['createTime']),t1=tsz(v.get('lastTransactTime') or v['createTime']),filled=float(o.get('filled_qty') or 0))
for i,o in O.items():
  d=DEP.get(i)
  if d and d[1]:
    bu,bs,au,as_=float(d[1]),float(d[2]),float(d[3]),float(d[4])
    if o['side']=='UP': o['best'],o['qd']=bu,bs
    else: o['best'],o['qd']=round(1-au,2),as_
ORD=sorted(O.values(),key=lambda o:o['t0'])
if __name__=='__main__':
  import collections; print(len(ORD),collections.Counter(o['state'] for o in ORD))
  for o in ORD[:8]: print(o)
