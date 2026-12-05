"""Assemble the BTC15m book + signed-trade tape from saved Railway get-logs result files of the read-only
`pmus-ws-evidence-recorder` (PMUS_LADDER_ROWS = 4-rung authenticated ladder at ~100 ms; PMUS_TRADE_ROWS = signed
trades). Deduplicates rows across overlapping fetches. Never prints a log message.
usage: python3 build_tape.py OUT_DIR FILE [FILE ...]
writes OUT_DIR/ladder.jsonl.gz  {"t","slug","bid","ask","bids","asks","status"} one row per book state
       OUT_DIR/trades.jsonl.gz  {"t","slug","px","qty","dir","bat","aat","tt"}
       OUT_DIR/coverage.json    per-window row counts, max gaps and capped-message counts"""
import json, sys, gzip, os, collections
out = sys.argv[1]; os.makedirs(out, exist_ok=True)
dec = json.JSONDecoder()
L, T = {}, {}
capped = collections.Counter(); msgs = collections.Counter()
for p in sys.argv[2:]:
    try: d = json.load(open(p))
    except Exception: continue
    for e in (d.get('deploy') or []) if isinstance(d, dict) else []:
        m = e.get('message', '')
        if m.startswith('PMUS_LADDER_ROWS '): kind = 'L'
        elif m.startswith('PMUS_TRADE_ROWS '): kind = 'T'
        else: continue
        try: o, _ = dec.raw_decode(m.split(' ', 1)[1].lstrip())
        except ValueError: continue
        cap = o.get('cap_per_market') or 10**9
        for s, lst in (o.get('markets') or {}).items():
            if not s.startswith('cpc-btc-updown-15m-'): continue
            msgs[(kind, s)] += 1
            if len(lst) >= cap: capped[(kind, s)] += 1
            for r in lst:
                if kind == 'L':
                    k = (s, round(float(r['t']), 4))
                    L.setdefault(k, {'t': float(r['t']), 'slug': s, 'bid': r.get('bid'), 'ask': r.get('ask'),
                                     'bids': r.get('bids') or [], 'asks': r.get('asks') or [], 'status': r.get('status')})
                else:
                    k = (s, r.get('trade_time'), r.get('px'), r.get('qty'), r.get('dir'), round(float(r['t']), 4))
                    T.setdefault(k, {'t': float(r['t']), 'slug': s, 'px': r['px'], 'qty': r['qty'], 'dir': r.get('dir'),
                                     'bat': r.get('bid_at_trade'), 'aat': r.get('ask_at_trade'), 'tt': r.get('trade_time')})
for name, rows in (('ladder', L), ('trades', T)):
    with gzip.open(os.path.join(out, name + '.jsonl.gz'), 'wt') as f:
        for r in sorted(rows.values(), key=lambda x: (x['t'], x['slug'])): f.write(json.dumps(r) + '\n')
cov = collections.defaultdict(dict)
for kind, rows in (('L', L), ('T', T)):
    by = collections.defaultdict(list)
    for r in rows.values(): by[r['slug']].append(r['t'])
    for s, v in by.items():
        v.sort(); cov[s][kind + '_rows'] = len(v); cov[s][kind + '_first'] = v[0]; cov[s][kind + '_last'] = v[-1]
        cov[s][kind + '_maxgap_s'] = round(max((b - a for a, b in zip(v, v[1:])), default=0), 1)
        cov[s][kind + '_msgs'] = msgs[(kind, s)]; cov[s][kind + '_capped_msgs'] = capped[(kind, s)]
json.dump(cov, open(os.path.join(out, 'coverage.json'), 'w'), indent=0, sort_keys=True)
print('ladder rows', len(L), 'trade rows', len(T), 'slugs', len(cov))
