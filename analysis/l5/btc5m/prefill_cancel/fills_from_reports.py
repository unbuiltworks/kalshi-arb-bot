"""Extract LIVE venue-confirmed orders from L5_BTC5M_SESSION_REPORT log exports (read-only)."""
import json,sys
out=[]
for f in sys.argv[1:]:
  for d in json.load(open(f))['deploy']:
    m=d['message']; j=json.loads(m[m.index('{'):])
    sr=j.get('settle_recon') or {}
    for o in j['orders']:
      v=o.get('venue') or {}
      out.append(dict(dep=f.split('/')[-1][:4],market=j['market'],side=o['side'],px=float(o['price']),qty=float(o['qty']),
        filled=float(o.get('filled_qty') or 0),state=o['state'],create=v.get('createTime'),ltt=v.get('lastTransactTime'),
        cancel_sent=o.get('cancel_sent_at'),outcome=sr.get('outcome_own'),role=o.get('role') or o.get('intent') or o.get('kind'),keys=list(o)))
json.dump(out,open('live_orders.json','w'),indent=0)
import collections
print(len(out),collections.Counter(o['state'] for o in out)); print(out[0]['keys'])
