"""SEPARATELY LABELLED sensitivity (not the frozen evaluator): H3 recomputed two ways.
(a) same formula as navd_ab_eval.py H3 but the anchor includes fills reported in the SAME STEP
    that placed the order (fill t <= t_place), which is what the lane's guard saw;
(b) the anchor the lane itself logged at placement (STEP sizing.no_avg_down.anchor[side]).
usage: python3 h3_sensitivity.py <fills.pkl> <merged STEP jsonl(.gz)>"""
import sys, pickle, json, gzip
TICK = 0.005
F = pickle.load(open(sys.argv[1], 'rb'))
arm = lambda s: 'G' if ((int(s[-5:-3]) * 60 + int(s[-3:-1])) // 5) % 2 == 1 else 'C'
op = gzip.open if sys.argv[2].endswith('.gz') else open
anchor_logged = {}
for l in op(sys.argv[2], 'rt'):
    m = json.loads(l)['message']
    if not m.startswith('L5_BTC5M_STEP '):
        continue
    b = json.loads(m[14:])
    a = ((b.get('sizing') or {}).get('no_avg_down') or {}).get('anchor') or {}
    for pl in b.get('placed') or []:
        if len(pl) >= 4:
            v = a.get(pl[0])
            anchor_logged[pl[3]] = None if v in (None, '') else float(v)
by = {}
for x in F:
    by.setdefault(x['slug'], []).append(x)
res = {'a_inclusive': [0.0, []], 'b_logged': [0.0, []]}
ext_g = 0.0; n_ext_logged_missing = 0
for slug, fl in by.items():
    if arm(slug) != 'G':
        continue
    for x in fl:
        s = x['side']
        d0 = max(0.0, -x['imb_before'] if s == 'UP' else x['imb_before'])
        extq = 0.0 if x['cmp'] else max(0.0, x['q'] - d0)
        if extq <= 1e-9 or x.get('step_why') == 'RECOVERY_MAKER':
            ext_g += extq; continue
        ext_g += extq
        tp = x['t_place'] if x['t_place'] is not None else x['t']
        prior = [y for y in fl if y['side'] == s and y['t'] <= tp + 1e-9 and y['i'] < x['i']]
        lp = prior[-1]['p'] if prior else None
        if lp is not None and x['p'] < lp - TICK:
            res['a_inclusive'][0] += extq; res['a_inclusive'][1].append((slug, s, x['p'], lp, round(extq, 4)))
        if x['oid'] not in anchor_logged:
            n_ext_logged_missing += 1
        la = anchor_logged.get(x['oid'])
        if la is not None and x['p'] < la - TICK:
            res['b_logged'][0] += extq; res['b_logged'][1].append((slug, s, x['p'], la, round(extq, 4)))
print('G-arm extending contracts (non-recovery + recovery): %.4f' % ext_g)
for k, (q, v) in res.items():
    print('H3 sensitivity %-12s violating extending contracts %.4f in %d fills %s' % (k, q, len(v), v))
print('extending G fills whose placing STEP had no logged anchor entry:', n_ext_logged_missing)
