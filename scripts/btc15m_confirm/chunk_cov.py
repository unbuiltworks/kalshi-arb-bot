"""Coverage of saved Railway get-logs result files: entries, tag, first/last timestamp, BTC15m rows.
usage: python3 chunk_cov.py FILE [FILE ...]   (never prints a log message)"""
import json, sys, collections
dec = json.JSONDecoder()
for p in sys.argv[1:]:
    d = json.load(open(p)); dep = d.get('deploy') or []
    tags = collections.Counter(e.get('message', '').split(' ', 1)[0] for e in dep)
    ts = sorted(e.get('timestamp', '') for e in dep)
    n15 = capped = 0
    for e in dep:
        m = e.get('message', ''); tag = m.split(' ', 1)[0]
        if tag not in ('PMUS_TRADE_ROWS', 'PMUS_LADDER_ROWS'): continue
        o, _ = dec.raw_decode(m[len(tag):].lstrip())
        for s, l in (o.get('markets') or {}).items():
            if s.startswith('cpc-btc-updown-15m-'):
                n15 += len(l); capped += len(l) >= (o.get('cap_per_market') or 1e9)
    print(p.rsplit('/', 1)[-1][-30:], len(dep), dict(tags), ts[0][:19] if ts else '', ts[-1][:19] if ts else '', 'btc15_rows', n15, 'capped_msgs', capped)
