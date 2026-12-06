"""Summarise lat_harness JSONL: p50/p90/p99 per metric per config (SIMULATED), requests per window vs the limiter
budget (1.5 rps x ~300 s + burst 4 = ~454 tokens per window), post-only rejects by decision->venue bucket."""
import json
import sys
from collections import defaultdict

import numpy as np

sys.path.insert(0, __import__('os').path.dirname(__file__))
from lat_harness import LIVE_BEFORE  # noqa: E402

MET = [('step_cadence', 'cadence'), ('dec_to_venue_first', 'first'), ('dec_to_venue_later', 'later'),
       ('cancel_to_venue', 'cancel'), ('fill_detect', 'fill_detect')]


def q(xs):
    return tuple(round(float(np.percentile(xs, p)), 3) for p in (50, 90, 99)) if xs else (None,) * 3


def summarise(path):
    by = defaultdict(lambda: defaultdict(list))
    for line in open(path):
        r = json.loads(line)
        c = by[r['cfg']]
        for name, key in MET:
            c[name] += r[key]
        c['requests'].append(r['requests'])
        c['limiter_wait_s'].append(r['limiter_wait_s'])
        c['sent'].append(r['n_sent'])
        c['rej'].append(r['n_rejected'])
        c['filled'].append(r['n_filled'])
        c['steps'].append(r['steps'])
        c['rbd'] += r['reject_by_dec_to_venue']
        for k, v in r['req'].items():
            c['req_' + k].append(v[0])
    out = {}
    for cfg, c in by.items():
        o = {name: dict(zip(('p50', 'p90', 'p99'), q(c[name])), n=len(c[name])) for name, _ in MET}
        n = len(c['requests'])
        o['windows'] = n
        o['requests_per_window'] = dict(zip(('p50', 'p90', 'p99'), q(c['requests'])), max=max(c['requests']))
        o['limiter_wait_s_per_window_mean'] = round(float(np.mean(c['limiter_wait_s'])), 3)
        o['steps_per_window_mean'] = round(float(np.mean(c['steps'])), 2)
        o['orders_sent'] = int(sum(c['sent']))
        o['post_only_rejects'] = int(sum(c['rej']))
        o['reject_share'] = round(sum(c['rej']) / max(1, sum(c['sent'])), 4)
        o['fills'] = int(sum(c['filled']))
        fast = [rj for lat, rj in c['rbd'] if lat < 0.5]
        slow = [rj for lat, rj in c['rbd'] if lat >= 0.5]
        o['reject_share_dec_to_venue_lt_0p5s'] = round(float(np.mean(fast)), 4) if fast else None
        o['reject_share_dec_to_venue_ge_0p5s'] = round(float(np.mean(slow)), 4) if slow else None
        o['requests_by_class_mean'] = {k[4:]: round(sum(v) / n, 2) for k, v in c.items() if k.startswith('req_')}
        out[cfg] = o
    out['LIVE_BEFORE_REFERENCE'] = {k: dict(zip(('p50', 'p90', 'p99'), v)) for k, v in LIVE_BEFORE.items()}
    out['limiter_budget_tokens_per_window'] = round(1.5 * 300 + 4, 1)
    return out


if __name__ == '__main__':
    print(json.dumps(summarise(sys.argv[1]), indent=1))
