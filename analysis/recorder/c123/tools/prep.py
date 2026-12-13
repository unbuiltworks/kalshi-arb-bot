"""Extract BTC5m books (top 10) + trades from md parts, outcomes from calib settle. Private output."""
import gzip, json, glob, pickle, sys, datetime as dt
root, out = sys.argv[1], sys.argv[2]
per = {}
gaps = []
for f in sorted(glob.glob(root + '/md/*.jsonl.gz')):
    with gzip.open(f, 'rt') as fh:
        for l in fh:
            r = json.loads(l)
            m = r.get('m', '')
            k = r.get('k')
            if k == 'gap' and (m == '*' or 'btc-updown-5m' in m) and r.get('reason') != 'out_of_order':
                gaps.append((m, r['reason'], r['start_rw'] / 1e9, r['end_rw'] / 1e9))
            if 'btc-updown-5m' not in m:
                continue
            t = r['rw'] / 1e9
            d = per.setdefault(m, {'books': [], 'trades': []})
            if k in ('book', 'resnap') and not r.get('ooo') and r.get('b') is not None:
                b = [(float(p), float(q)) for p, q in r['b'][:10]]
                a = [(float(p), float(q)) for p, q in (r.get('a') or [])[:10]]
                d['books'].append((t, b, a))
            elif k == 'trade':
                s = r.get('side') or ''
                agg = 'buy' if 'BUY' in s else 'sell' if 'SELL' in s else None
                d['trades'].append((t, float(r['px']), float(r['qty']), agg))
outc = {}
for f in sorted(glob.glob(root + '/calib/*.jsonl')):
    for l in open(f):
        if '"settle"' not in l:
            continue
        r = json.loads(l)
        if r.get('kind') == 'settle' and 'btc-updown-5m' in r.get('slug', ''):
            sp, pb = float(r['settlement_price']), float(r['price_to_beat'])
            outc[r['slug']] = {'up': sp >= pb, 'sp': sp, 'pb': pb, 'own_matches': r.get('own_matches')}
for m, d in per.items():
    d['books'].sort(key=lambda x: x[0]); d['trades'].sort(key=lambda x: x[0])
    d['t0'] = dt.datetime.strptime(m[-16:], '%Y-%m-%d-%H%Mz').replace(tzinfo=dt.timezone.utc).timestamp()
pickle.dump({'per': per, 'outc': outc, 'gaps': gaps}, open(out, 'wb'))
print(len(per), len(outc), len(gaps), sum(len(d['trades']) for d in per.values()), sum(len(d['books']) for d in per.values()))
