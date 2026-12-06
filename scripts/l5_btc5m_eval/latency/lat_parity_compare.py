"""Compare lat_parity_case.py outputs. Byte parity of (submissions, cancels, full step report) for base (dd840d06c)
vs base rerun, tip flags off, tip with instrumentation on. For reuse / conc / reuse+conc: the same submissions
(as a per-step multiset), cancels and refusal reasons as tip-off, and the account reads saved.
usage: python3 -I lat_parity_compare.py DIR"""
import collections
import json
import sys

DIR = sys.argv[1]


def load(name):
    with open('%s/lp_%s.jsonl' % (DIR, name)) as fh:
        return [json.loads(l) for l in fh]


base = load('base_off')
res = {'steps': len(base), 'orders_sent_base': sum(len(d['sent']) for d in base)}
print('== EXECUTOR BYTE PARITY (%d steps, %d submissions)' % (len(base), res['orders_sent_base']))
for name in ('base_off2', 'tip_off', 'tip_hooks'):
    o = load(name)
    diff = sum(a['h'] != b['h'] for a, b in zip(base, o)) + abs(len(o) - len(base))
    res[name] = {'differing_steps': diff}
    print('  base_off vs %-10s n=%d differing=%d %s' % (name, len(o), diff, 'IDENTICAL' if diff == 0 else 'DIFFER'))
tip = load('tip_off')
for name in ('tip_reuse', 'tip_conc', 'tip_reuse_conc'):
    o = load(name)
    key = lambda d: (sorted(map(tuple, d['sent'])), sorted(d['cancelled']), d['refused'])  # noqa: E731
    diff = sum(key(a) != key(b) for a, b in zip(tip, o)) + abs(len(o) - len(tip))
    ra, rb = sum(d['acct_reads'] for d in tip), sum(d['acct_reads'] for d in o)
    multi = sum(1 for d in o if len(d['sent']) >= 2)
    tog = sum(1 for d in o if d.get('sent_together'))
    res[name] = {'differing_steps': diff, 'acct_reads_off': ra, 'acct_reads': rb, 'steps_with_2plus_orders': multi,
                 'steps_sent_together': tog}
    print('  tip_off vs %-14s same orders/cancels/refusals: differing=%d; account reads %d -> %d; steps with >=2 '
          'orders %d, sent together %d' % (name, diff, ra, rb, multi, tog))
json.dump(res, open('%s/lat_parity_summary.json' % DIR, 'w'), indent=1)
