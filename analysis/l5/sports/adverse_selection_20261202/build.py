"""Unified per-fill adverse-selection table (read-only). Usage: python3 -I build.py"""
import csv, glob, gzip, json, os, datetime, collections, bisect
S = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EV = os.path.join(S, 'evid/data/sports_evidence')
def ts(x):
    x = x.replace('Z', '+00:00')
    if '.' in x:
        a, b = x.split('.', 1); frac = ''.join(ch for ch in b if ch.isdigit())[:6]
        tz = b[len(''.join(ch for ch in b if ch.isdigit())):]
        x = a + '.' + frac + tz
    return datetime.datetime.fromisoformat(x).timestamp()
def f(x):
    try: return None if x in (None, '') else float(x)
    except Exception: return None
fills = []; settle = {}; pauses = collections.defaultdict(list); fairs = collections.defaultdict(list)
for d in sorted(glob.glob(EV + '/campaigns/*')):
    camp = os.path.basename(d)[:3]
    for r in csv.DictReader(open(d + '/markets.csv')):
        if r['settle_px_yes'] not in ('', None): settle[r['slug']] = float(r['settle_px_yes'])
    for r in csv.DictReader(open(d + '/fills.csv')):
        fills.append(dict(camp=camp, t=ts(r['t']), slug=r['slug'], sport=r['sport'], side=r['side'],
            px=float(r['px']), qty=float(r['qty']), mk5=f(r['markout_5s']), mk30=f(r['markout_30s']),
            mk120=f(r['markout_120s']), mk300=f(r['markout_300s']), bbid=f(r['book_bid_before']),
            bask=f(r['book_ask_before']), bage=f(r['book_age_s']), evm=f(r['entry_vs_mid']),
            fair_before=f(r['fair_before']), seen_late=f(r['seen_late_s']), maker=r['maker_taker'],
            stage=r['stage']))
    p = d + '/events.jsonl.gz'
    if os.path.exists(p):
        for l in gzip.open(p, 'rt'):
            e = json.loads(l); k = e.get('kind')
            if k in ('jump_pause', 'VOL_PAUSE', 'reactive_pull') and e.get('slug') and e.get('t'):
                pauses[e['slug']].append(ts(e['t']))
            if k == 'LIVE_FAIR' and e.get('slug') and e.get('t'):
                fairs[e['slug']].append(ts(e['t']))
# 1-2 Dec fills from the bot logs (ind-cle, MIN-POR)
def add_log(lines, camp, sport):
    mk = {}
    rows = []
    for e in lines:
        if e['kind'] == 'FILL_MARKOUT': mk[e['order_id']] = e
        elif e['kind'] == 'FILL': rows.append(e)
        elif e['kind'] in ('jump_pause', 'VOL_PAUSE', 'reactive_pull'): pauses[e['slug']].append(ts(e['t']))
        elif e['kind'] == 'LIVE_FAIR': fairs[e['slug']].append(ts(e['t']))
    for e in rows:
        m = mk.get(e['order_id']) or {}; bb = m.get('book_before') or {}; h = m.get('h') or {}
        g = lambda k: (h.get(k) or {}).get('markout')
        fills.append(dict(camp=camp, t=ts(e['t']), slug=e['slug'], sport=sport, side=e['side'],
            px=float(e['px']), qty=float(e['qty']), mk5=g('5'), mk30=g('30'), mk120=g('120'), mk300=g('300'),
            bbid=bb.get('bid'), bask=bb.get('ask'), bage=bb.get('age_s'), evm=bb.get('entry_vs_mid'),
            fair_before=m.get('fair_before'), seen_late=e.get('seen_late_s'), maker='maker_post_only', stage=''))
add_log([json.loads(l) for l in open(os.path.join(S, 'asel/indcle.jsonl'))], 'd01', 'nba')
mp = []
for l in open(os.path.join(S, 'minpor/raw.jsonl')):
    m = json.loads(l)['message']
    if m.startswith('PMUS_TWO_SIDED '):
        e = json.loads(m[15:])
        if e['kind'] in ('FILL', 'FILL_MARKOUT', 'jump_pause', 'VOL_PAUSE', 'reactive_pull', 'LIVE_FAIR'): mp.append(e)
add_log(mp, 'd02', 'nba')
settle['aec-nba-ind-cle-2026-12-01'] = 1.0; settle['aec-nba-min-por-2026-12-01'] = 1.0
# de-duplicate (campaign windows overlap a little)
seen = set(); U = []
for r in sorted(fills, key=lambda r: r['t']):
    k = (r['slug'], r['side'], r['px'], r['qty'], round(r['t'], 0))
    if k in seen: continue
    seen.add(k); U.append(r)
# roles from the per-market fill sequence
pos = collections.defaultdict(lambda: {'YES': [0.0, 0.0], 'NO': [0.0, 0.0]})
for r in U:
    p = pos[r['slug']]; s = r['side']; o = 'NO' if s == 'YES' else 'YES'
    mine, oth = p[s][0], p[o][0]
    avg = p[s][1] / mine if mine > 1e-9 else None
    if mine < 1e-9 and oth < 1e-9: role = 'opening'
    elif mine < oth - 1e-9: role = 'hedge'
    elif abs(mine - oth) < 1e-9: role = 'reopen'
    elif avg is not None and r['px'] < avg - 1e-9: role = 'avg_down'
    else: role = 'add_at_or_above_avg'
    r['role'] = role; r['fav'] = r['px'] >= 0.5
    p[s][0] += r['qty']; p[s][1] += r['qty'] * r['px']
    sp = settle.get(r['slug'])
    r['settled_pnl'] = None if sp is None else r['qty'] * ((sp if s == 'YES' else 1 - sp) - r['px'])
    tl = sorted(pauses.get(r['slug'], []))
    r['pause_ctx'] = None if r['slug'] not in pauses and r['camp'] in ('c07', 'c08', 'c13') else \
        any(r['t'] - 30 <= x <= r['t'] + 2 for x in tl)
    # book move around the fill: side mid before -> side mid 5 s after (positive = moved against us)
    r['move'] = None if r['evm'] is None or r['mk5'] is None else round(r['evm'] - r['mk5'], 4)
# end-of-market residual side
for slug, p in pos.items():
    y, n = p['YES'][0], p['NO'][0]
    res = 'YES' if y > n + 1e-9 else 'NO' if n > y + 1e-9 else None
    for r in U:
        if r['slug'] == slug: r['residual_side_fill'] = (r['side'] == res)
json.dump(U, open(os.path.join(S, 'asel/fills_unified.json'), 'w'), indent=0)
print(len(U), collections.Counter(r['camp'] for r in U))
