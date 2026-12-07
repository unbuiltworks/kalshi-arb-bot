"""Offline: run src/l5_winwin_decide.decide over RECORDED sports decision states and compare with the
recorded baseline targets. Research only; replay has NOT shown parity with live; no profit claims.

Inputs (in repo): analysis/l5/sports/counterfactual_20261202/indcle_events_20261202.jsonl.gz (BEST_BID_QUOTE
with want + LIVE_FAIR lo/hi) and analysis/l5/sports/throughput/brain_counterfactual_20261130_tape.jsonl.gz
(BEST_BID_QUOTE with new levels; no fair band recorded). Usage: python -m analysis.l5.winwin.sports_replay
"""
import collections
import gzip
import json
import sys
from decimal import Decimal as D

from src import l5_winwin_decide as W

FILES = ['analysis/l5/sports/counterfactual_20261202/indcle_events_20261202.jsonl.gz',
         'analysis/l5/sports/throughput/brain_counterfactual_20261130_tape.jsonl.gz']


def cands_of(d):
    y, n = D(d['pos']['YES']), D(d['pos']['NO'])
    out = []
    for sd, tg in (d.get('want') or {}).items():
        if tg:
            out.append(dict(side=sd, px=D(tg['px']), qty=D(tg['qty']), role=tg.get('role') or 'open'))
    for l_ in d.get('new') or []:
        heavy_other = (n > y) if l_['side'] == 'YES' else (y > n)
        out.append(dict(side=l_['side'], px=D(l_['px']), qty=D(l_['qty']),
                        role='complete' if heavy_other else ('open' if (y == n == 0) else 'extend')))
    return out


def outstanding_of(d):
    rest = []
    for sd, lst in (d.get('kept') or {}).items():
        for o in lst or []:
            if isinstance(o, dict) and o.get('px') is not None:
                rest.append(dict(side=sd, px=o['px'], qty=o.get('qty', '1')))
    return rest


def main(selective=False):
    res = {}
    for f in FILES:
        fair = {}
        stats = collections.Counter()
        whys = collections.Counter()
        examples = []
        for line in gzip.open(f, 'rt'):
            d = json.loads(line)
            if d.get('kind') == 'LIVE_FAIR' and d.get('ok') and d.get('lo') is not None:
                fair[d['slug']] = (d['lo'], d['hi'])
                continue
            if d.get('kind') != 'BEST_BID_QUOTE' or d.get('block'):
                continue
            cands = cands_of(d)
            if not cands:
                continue
            lo, hi = fair.get(d['slug'], (None, None))
            r = W.decide(semantics='binary',
                         inventory={s: (D(d['pos'][s]), D(d['cost'][s])) for s in ('YES', 'NO')},
                         outstanding=outstanding_of(d), candidates=cands, fair_yes_lo=lo, fair_yes_hi=hi,
                         tick='0.01', min_qty='1', px_min='0.20',
                         cfg={'selective_completion': selective})
            props = W.propose(semantics='binary', inventory={s_: (D(d['pos'][s_]), D(d['cost'][s_]))
                                                               for s_ in ('YES', 'NO')},
                              outstanding=[], admitted=r['kept'],
                              touch={'YES': D(d['bid']), 'NO': 1 - D(d['ask'])}, fair_yes_lo=lo,
                              fair_yes_hi=hi, tick='0.01', min_qty='1', px_min='0.20')
            for x in props:
                if 'proposed_from' in x and x['px'] != x['proposed_from']:
                    stats['proposer_raised' if x['px'] > x['proposed_from'] else 'proposer_lowered'] += 1
            stats['states'] += 1
            stats['baseline_orders'] += len(cands)
            stats['winwin_orders'] += len(r['kept'])
            for x in r['decisions']:
                stats['action:' + x['action']] += 1
                whys[x.get('why')] += 1
            if len(examples) < 5 and any(x['action'] != 'keep' for x in r['decisions']):
                examples.append(dict(t=d['t'], slug=d['slug'], pos=d['pos'], fair=[lo, hi],
                                     decisions=r['decisions']))
        res[f] = dict(stats=dict(stats), why=dict(whys), examples=examples)
    return res


if __name__ == '__main__':
    out = dict(default=main(False), selective_completion_on=main(True),
               limitations=['replay has NOT shown parity with live execution',
                            'outstanding orders only where the record lists them; reservations not recorded',
                            'brain tape carries no fair band -> every add fails closed (no_conservative_fair)',
                            'role of ladder levels inferred from inventory',
                            'decision differences only: no fill model, no P&L, no profit claim'])
    json.dump(out, sys.stdout, indent=1, default=str)
