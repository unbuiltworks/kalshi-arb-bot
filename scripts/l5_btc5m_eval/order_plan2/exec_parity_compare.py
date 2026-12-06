"""Compare order_plan2/exec_parity_case.py outputs (one JSON line per executor step).

Byte parity with L5_BTC5M_ACTION_EVAL unset: base 8f2cbe6f6 vs base rerun (determinism), tip unset, tip 'shadow'
(wrong spelling -> OFF): `hf` (everything, action_eval included) must be identical. With SHADOW on both trees:
venue submissions, cancels and the step report minus action_eval (`h`) must be identical; action_eval itself
(`ha`) may differ (the evaluator changed) and the differing steps are counted.
usage: python3 -I exec_parity_compare.py DIR
"""
import collections, json, sys

DIR = sys.argv[1]


def load(name):
    with open('%s/ep_%s.jsonl' % (DIR, name)) as fh:
        return [json.loads(l) for l in fh]


base = load('base_unset')
ok = True
print('== EXECUTOR BYTE PARITY, evaluator off (%d steps; submissions, cancels, full step report)' % len(base))
for name in ('base_unset2', 'tip_unset', 'tip_bad'):
    o = load(name)
    d = sum(a['hf'] != b['hf'] for a, b in zip(base, o)) + abs(len(o) - len(base))
    ae = sum(1 for x in o if x['ha'] is not None)
    ok &= d == 0 and ae == 0
    print('  base_unset vs %-11s n=%d differing=%d action_eval-steps=%d %s' % (
        name, len(o), d, ae, 'IDENTICAL' if d == 0 else 'DIFFER'))
bs, ts = load('base_shadow'), load('tip_shadow')
print('== SHADOW on both trees (%d steps)' % len(bs))
d_orders = sum(a['h'] != b['h'] for a, b in zip(bs, ts)) + abs(len(bs) - len(ts))
d_off = sum(a['h'] != b['h'] for a, b in zip(base, bs))
ok &= d_orders == 0 and d_off == 0
print('  orders+cancels+report(minus action_eval): base_shadow vs tip_shadow differing=%d; base_unset vs base_shadow '
      'differing=%d %s' % (d_orders, d_off, 'IDENTICAL' if d_orders == 0 and d_off == 0 else 'DIFFER'))
c = collections.Counter()
for a, b in zip(bs, ts):
    c['steps'] += 1
    c['ae_present'] += b['ha'] is not None
    c['ae_differs'] += a['ha'] != b['ha']
    c['best_differs'] += a['ae_best'] != b['ae_best']
    c['lock_growing_base_nonnull'] += a['ae_lock'] not in (None, 'null')
    c['lock_growing_tip_nonnull'] += b['ae_lock'] not in (None, 'null')
    c['why_' + str(b['ae_why'])] += 1
print('  action_eval content: %s' % dict(c))
print('VERDICT: %s' % ('PARITY HOLDS' if ok else 'PARITY BROKEN'))
