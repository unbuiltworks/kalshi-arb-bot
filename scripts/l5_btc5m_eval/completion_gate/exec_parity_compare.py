"""Compare exec_parity_case.py outputs (one JSON line per executor step).

Byte parity (the `gate` field removed): base(dd840d06c, unset) vs base rerun (determinism), RC unset, RC 'on'
(wrong spelling -> OFF), RC SHADOW, RC ON+ALTERNATE in a C window. Arm T (RC ON) invariants per step: every
venue submission of the step is an unchanged op of that step's baseline decision (side, price, qty, reason as
logged in `baseline_ops`), every blocked candidate is an EXTEND candidate with would=BLOCK, no completion /
taker / recovery / light-side op is ever blocked, no step sends more orders than its decision holds.
usage: python3 -I exec_parity_compare.py DIR
"""
import collections, json, sys

DIR = sys.argv[1]


def load(name):
    with open('%s/ep_%s.jsonl' % (DIR, name)) as fh:
        return [json.loads(l) for l in fh]


def strip(d):
    return d['h']


base = load('base_unset')
print('== EXECUTOR BYTE PARITY (%d steps; submissions, cancels and the full step report, gate key removed)' % len(base))
for name in ('base_unset2', 'rc_unset', 'rc_bad', 'rc_shadow', 'rc_altC'):
    other = load(name)
    diff = sum(strip(a) != strip(b) for a, b in zip(base, other))
    gate_keys = sum(1 for d in other if d['gate'] is not None)
    print('  base_unset vs %-11s n=%d differing=%d gate-key-steps=%d %s' % (
        name, len(other), diff, gate_keys, 'IDENTICAL' if diff == 0 and len(other) == len(base) else 'DIFFER'))

sh = load('rc_shadow')
c = collections.Counter()
for d in sh:
    for x in d['gate']['candidates']:
        c['cand'] += 1
        c[x['would']] += 1
        c['kind_%s' % (x.get('kind') or 'EXTEND')] += 1
        if x.get('v') is not None:
            c['v_neg'] += x['v'] < 0
            c['v_n'] += 1
print('== SHADOW: candidates %d (OPEN %d, EXTEND %d), would BLOCK %d (%.1f%%), ALLOW %d, UNAVAILABLE %d%s' % (
    c['cand'], c['kind_OPEN'], c['kind_EXTEND'], c['BLOCK'], 100.0 * c['BLOCK'] / max(1, c['cand']), c['ALLOW'],
    c['UNAVAILABLE'], ('; V < 0 on %d of %d valued' % (c['v_neg'], c['v_n'])) if c['v_n'] else ''))

on = load('rc_on')
v = collections.Counter()
for d in on:
    g = d['gate']
    v['steps'] += 1
    base_ops = [tuple(x) for x in g['baseline_ops']]
    bo = collections.Counter((s, p, q) for s, p, q, _r in base_ops)
    for s in d['sent']:
        key = tuple(s)
        if bo[key] <= 0:
            v['VIOLATION_sent_not_in_baseline'] += 1
        bo[key] -= 1
        v['sent'] += 1
    if len(d['sent']) > g['places_baseline']:
        v['VIOLATION_more_sent_than_decided'] += 1
    for x in g['candidates']:
        v['cand'] += 1
        if x['blocked']:
            v['blocked'] += 1
            if x['would'] != 'BLOCK' or x['reason'] in ('STRADDLE_COMPLETION', 'STRADDLE_RECOVERY'):
                v['VIOLATION_bad_block'] += 1
            if (x.get('kind') or 'EXTEND') != 'EXTEND' or (x.get('v') is not None and not x['v'] < 0):
                v['VIOLATION_v2_block_not_negative_extend'] += 1
    v['blocked_count_field'] += g['blocked']
    v['steps_with_block'] += g['blocked'] > 0
    v['unavailable'] += g['unavailable']
print('== ARM T (ON) invariants: %s' % dict(sorted(v.items())))
viol = sum(n for k, n in v.items() if k.startswith('VIOLATION'))
print('  violations: %d %s' % (viol, 'CLEAN' if viol == 0 else 'FAIL'))
sent_off = sum(len(d['sent']) for d in base)
print('  submissions per window: OFF %.2f, ON(T) %.2f (simulated venue, seeded fills; descriptive only)' % (
    sent_off / 200.0, v['sent'] / 200.0))
