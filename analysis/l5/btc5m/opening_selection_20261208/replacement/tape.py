"""Compact recorder PMUS_TRADE_ROWS into per-5m-window tapes. usage: tape.py out.json files..."""
import json,sys,datetime as dt
def ts(s):
    s=s.replace('Z','').replace('+00:00','')
    if '.' in s: a,b=s.split('.'); s=a+'.'+b[:6]
    return dt.datetime.fromisoformat(s+'+00:00').timestamp()
tape={}
for f in sys.argv[2:]:
    for e in json.load(open(f))['deploy']:
        m=e['message']
        if not m.startswith('PMUS_TRADE_ROWS'): continue
        try: j=json.loads(m[m.index('{'):])
        except Exception: continue
        for k,v in j['markets'].items():
            if 'btc-updown-5m-2026-12-08' not in k: continue
            for r in v:
                try: tape.setdefault(k[-5:],set()).add((ts(r['trade_time']),float(r['px']),float(r['qty']),r.get('dir'),float(r['bid_at_trade'] or 'nan'),float(r['ask_at_trade'] or 'nan')))
                except Exception: pass
json.dump({k:sorted(v) for k,v in tape.items()},open(sys.argv[1],'w'))
for k in sorted(tape): print(k,len(tape[k]),end='; ')
