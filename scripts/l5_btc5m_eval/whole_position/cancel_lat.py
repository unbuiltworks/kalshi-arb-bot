"""Live cancel->ack latency from L5_BTC5M_SESSION_REPORT order records (read-only).
usage: python3 -I cancel_lat.py <lane log jsonl[.gz] ...>"""
import json,gzip,sys,datetime as dt,statistics as st
def ts(s):
    s=s.replace('Z','+00:00')
    if '.' in s:
        a,b=s.split('.');frac,tz=b[:b.index('+')],b[b.index('+'):]
        s=a+'.'+frac[:6]+tz
    return dt.datetime.fromisoformat(s)
seen=set();lat=[];race=0;n=0
for fn in sys.argv[1:]:
    op=gzip.open if fn.endswith('.gz') else open
    for l in op(fn,'rt'):
        try: d=json.loads(l)
        except Exception: continue
        m=d.get('message','')
        if not m.startswith('L5_BTC5M_SESSION_REPORT'): continue
        j=json.loads(m[m.index('{'):])
        for o in j.get('orders',[]):
            if not o.get('cancel_sent_at'): continue
            k=o.get('venue_order_id')
            if k in seen: continue
            seen.add(k);n+=1
            v=o.get('venue') or {}
            if o.get('state')=='CANCELLED' and v.get('lastTransactTime'):
                lat.append((ts(v['lastTransactTime'])-ts(o['cancel_sent_at'])).total_seconds())
            if float(o.get('filled_qty') or 0)>0: race+=1
lat.sort()
q=lambda p: lat[min(len(lat)-1,int(p*len(lat)))]
print('cancel requests %d | cancelled with ack time %d | median %.3fs p90 %.3fs p99 %.3fs max %.3fs | cancel-requested orders with any fill %d'%(n,len(lat),st.median(lat),q(.9),q(.99),lat[-1],race))
