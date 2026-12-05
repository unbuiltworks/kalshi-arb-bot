"""Settlement for every BTC15m window on the tape, from two independent sources:
 (1) `l5-btc15m-straddle-shadow` BTC5M_STRADDLE_SHADOW rows ("won": the venue's resolved side, per window);
 (2) the recorder ladder's last book in the window (final UP mid >= 0.90 -> UP, <= 0.10 -> DOWN, else None).
usage: python3 settle.py TAPE_DIR SHADOW_LOG_FILE OUT_JSON"""
import json, sys, gzip, collections
tape, shadow, out = sys.argv[1:4]
dec = json.JSONDecoder()
won = {}; shadow_rows = []
for e in json.load(open(shadow))['deploy']:
    m = e['message']
    if m.startswith('BTC5M_STRADDLE_SHADOW '):
        o, _ = dec.raw_decode(m[len('BTC5M_STRADDLE_SHADOW '):])
        shadow_rows.append(o)
        if o.get('won') in ('UP', 'DOWN'): won[o['market']] = o['won']
last = {}
for line in gzip.open(tape + '/ladder.jsonl.gz', 'rt'):
    r = json.loads(line)
    if r['bid'] is not None and r['ask'] is not None: last[r['slug']] = (r['t'], float(r['bid']), float(r['ask']))
res = {}; agree = collections.Counter()
for s in sorted(set(last) | set(won)):
    t, b, a = last.get(s, (None, None, None))
    mid = None if b is None else (b + a) / 2
    lad = None if mid is None else ('UP' if mid >= 0.9 else 'DOWN' if mid <= 0.1 else None)
    sh = won.get(s)
    agree[(sh is not None, lad is not None, sh == lad if sh and lad else None)] += 1
    res[s] = {'up_won': (sh or lad) == 'UP' if (sh or lad) else None, 'shadow_won': sh, 'ladder_final_mid': mid,
              'ladder_side': lad, 'source': 'SHADOW_VENUE_RESOLUTION' if sh else ('LADDER_FINAL_MID' if lad else None)}
json.dump(res, open(out, 'w'), indent=0, sort_keys=True)
print('windows', len(res), 'shadow', len(won), 'agreement (shadow?, ladder?, equal)', dict(agree))
print('disagree', [s for s, v in res.items() if v['shadow_won'] and v['ladder_side'] and v['shadow_won'] != v['ladder_side']])
