import json, glob, os, pickle, sys, collections
A = sys.argv[1]; OUT = sys.argv[2]
pages = collections.defaultdict(list)
for f in glob.glob(os.path.join(A, 'tape_btc-updown-5m-*_p*.json')):
    b = os.path.basename(f)[5:]
    slug, p = b.rsplit('_p', 1)
    pages[slug].append((int(p.split('.')[0]), f))
W = {}
stats = collections.Counter()
for slug, ps in pages.items():
    ps.sort()
    rows = []; last_more = None
    for _, f in ps:
        d = json.load(open(f)); rows += d.get('data') or []
        last_more = (d.get('pagination') or {}).get('has_more')
    g = os.path.join(A, 'gamma_%s.json' % slug)
    if not os.path.exists(g):
        stats['no_gamma'] += 1; continue
    gd = json.load(open(g)); gd = gd[0] if isinstance(gd, list) and gd else gd
    try:
        op = json.loads(gd['outcomePrices']); outs = json.loads(gd['outcomes'])
    except Exception:
        stats['bad_gamma'] += 1; continue
    win = None
    for o, p in zip(outs, op):
        if float(p) >= 0.99: win = o
    if win not in ('Up', 'Down'):
        stats['unresolved'] += 1; continue
    t0 = int(slug.rsplit('-', 1)[1])
    seen = set(); tr = []
    for r in rows:
        k = (r.get('transaction_hash'), r.get('token_id'), r.get('size'), r.get('price'), r.get('side'), r.get('proxy_wallet'))
        if k in seen: continue
        seen.add(k)
        ts = int(r['timestamp'])
        if ts < t0 or ts >= t0 + 300: continue
        tr.append((ts - t0, 'U' if r['outcome'] == 'Up' else 'D', float(r['price']), float(r['size']), r['side']))
    tr.sort()
    if last_more: stats['truncated'] += 1
    W[t0] = {'slug': slug, 'win': 'U' if win == 'Up' else 'D', 'trades': tr, 'truncated': bool(last_more)}
    stats['ok'] += 1
pickle.dump(W, open(OUT, 'wb'))
print(dict(stats), len(W))
