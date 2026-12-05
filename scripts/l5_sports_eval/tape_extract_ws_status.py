#!/usr/bin/env python3
"""Append compact touch rows {t, slug, bid, bq, ask, aq} from PMUS_WS_STATUS Railway log dumps.

    python3 -I tape_extract_ws_status.py OUT_JSONL LOG_DUMP_JSON...
"""
import json,sys
out=open(sys.argv[1],'a'); n=0
for fn in sys.argv[2:]:
    for x in json.load(open(fn))['deploy']:
        m=x['message']
        if not m.startswith('PMUS_WS_STATUS'): continue
        try: j=json.loads(m.split(' ',1)[1])
        except Exception: continue
        seen=set()
        for k in ('top_markets','eligible_markets','spring_watch'):
            for r in j.get(k) or []:
                s=r.get('slug')
                if not s or s in seen or r.get('bid_qty') is None: continue
                seen.add(s)
                out.write(json.dumps({'t':j['t'],'slug':s,'bid':r.get('bid'),'bq':r.get('bid_qty'),'ask':r.get('ask'),'aq':r.get('ask_qty')})+'\n'); n+=1
print(n)
