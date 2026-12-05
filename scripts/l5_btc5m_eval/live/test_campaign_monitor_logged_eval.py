"""LOGGED vs REPLAYED evaluator check for campaign_monitor.py on a synthetic fixture (offline, read-only).

A release with `L5_BTC5M_STEP_LOG_EVAL=YES` (l5-btc5m-next 68d9da418 + 6cb21dc63) logs the evaluator's verdict on
every STEP line. The monitor must then use that CONTEMPORANEOUS verdict (LOGGED) and replay only where it is
absent (REPLAYED). This builds two scripted windows whose STEP lines carry an `action_eval` computed from the
TRUE state the generator tracks itself (inventory from fills, working orders, the controller's own
`trajectory_floor`, the lock-and-grow arm), in the compact logged form the runner writes (and, on one step, the
executor's full form), and checks:

  1. every logged step is used as LOGGED, and the monitor's replay of the same step agrees with it on the
     best action, the best guarantee and the hard-blocked guarantee counts (logged-vs-replayed 100%);
  2. with `action_eval` stripped from the lines, the REPLAYED run gives the same per-window agreement figures;
  3. a null block (switch on, evaluator off) and an errored block fall back to REPLAYED and are counted;
  4. a perturbed logged verdict is reported as a logged-vs-replayed difference, naming the field;
  5. the logged arm is used, and a logged arm that contradicts the slug is reported;
  6. `--no-eval` still uses the LOGGED verdicts.

The working-order set at a decision follows the monitor's documented reconstruction (orders live after this
STEP's cancels, plus its placements, at most 8). On live data the evaluator sees the executor's own `rest`, so
live logged-vs-replayed differences measure the reconstruction's approximations; that is the point of logging.

usage: python3 -I test_campaign_monitor_logged_eval.py [--worktree PATH]   (or under pytest; worktree from
       $L5_BTC5M_EVAL_WORKTREE, default /home/user/wt-next). The worktree must have src/l5_action_value.py;
       the compact form is taken from its src/l5_btc5m_runner.compact_action_eval when present.
"""
from __future__ import annotations

import copy
import gzip
import importlib.util
import json
import os
import sys
import tempfile
from decimal import Decimal as D
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
WT = os.environ.get('L5_BTC5M_EVAL_WORKTREE', '/home/user/wt-next')
UP, DOWN = 'UP', 'DOWN'
LIM = {'side_cap_usd': D('0.30'), 'unmatched_cap_usd': D('0.10'), 'window_loss_usd': D('0.20')}


def _monitor():
    spec = importlib.util.spec_from_file_location('campaign_monitor_under_test', os.path.join(HERE, 'campaign_monitor.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _src(wt):
    sys.dont_write_bytecode = True
    if wt not in sys.path:
        sys.path.insert(0, wt)
    from src import l5_action_value as AV  # noqa: N812
    from src import l5_btc5m_controller as C  # noqa: N812
    try:
        from src.l5_btc5m_runner import compact_action_eval
    except Exception:                                   # noqa: BLE001
        compact_action_eval = None
    return AV, C, compact_action_eval


def _summary(a):
    """the executor's STEP-report summary of evaluate() (l5_btc5m_execution)"""
    r = {k: a.get(k) for k in ('fair', 'worst_before', 'best', 'best_guarantee', 'lock_growing',
                               'hard_blocked_guarantee', 'n_candidates', 'n_positive', 'blocked_positive',
                               'why', 'error') if k in a}
    r['top'] = list(a.get('top') or [])[:3]
    return r


#: two scripted windows: per STEP the book, fills found (oid, qty), cancels, placements (side, price, qty)
SCRIPT = {
    '1500z': [
        dict(t=2, bid='0.55', ask='0.57', place=[(UP, '0.55', '0.05'), (DOWN, '0.43', '0.05')], clip='0.05'),
        dict(t=7, bid='0.54', ask='0.56', fills=[('o1', '0.05')], clip='0.05'),
        dict(t=12, bid='0.52', ask='0.54', cancel=['o2'], place=[(DOWN, '0.46', '0.05')], clip='0.05'),
        dict(t=17, bid='0.50', ask='0.52', fills=[('o3', '0.05')], place=[(UP, '0.50', '0.05')], clip='0.05'),
        dict(t=22, bid='0.48', ask='0.50', fills=[('o4', '0.03')], clip='0.05'),
        dict(t=27, bid='0.47', ask='0.49', place=[(DOWN, '0.51', '0.02')], clip='0.05'),
        dict(t=32, bid='0.45', ask='0.47', fills=[('o5', '0.02'), ('o4', '0.02')], clip='0.05'),
        dict(t=37, bid='0.60', ask='0.62', clip=None),
        dict(t=42, bid='0.62', ask='0.64', place=[(DOWN, '0.36', '0.05')], clip='0.05'),
        dict(t=47, bid='0.63', ask='0.66', fills=[('o6', '0.05')], clip='0.05'),
    ],
    '1505z': [
        dict(t=2, bid='0.30', ask='0.33', place=[(DOWN, '0.67', '0.05')], clip='0.05'),
        dict(t=7, bid='0.31', ask='0.33', fills=[('o7', '0.05')], place=[(UP, '0.31', '0.05')], clip='0.05'),
        dict(t=12, bid='0.29', ask='0.31', fills=[('o8', '0.05')], clip='0.05'),
        dict(t=17, bid='0.20', ask='0.22', place=[(UP, '0.20', '0.10')], clip='0.10'),
        dict(t=22, bid='0.18', ask='0.20', fills=[('o9', '0.10')], clip='0.10'),
        dict(t=27, bid='0.25', ask='0.27', place=[(DOWN, '0.73', '0.05'), (UP, '0.25', '0.05')], clip='0.05'),
        dict(t=32, bid='0.26', ask='0.28', fills=[('o10', '0.05')], cancel=['o11'], clip='0.05'),
        dict(t=37, bid='0.27', ask='0.29', clip='0.05'),
        #: a heavy UP excess with a large DOWN order working: guarantee-raising DOWN buys hit the side cap
        dict(t=42, bid='0.27', ask='0.29', place=[(UP, '0.27', '0.45')], clip='0.05'),
        dict(t=47, bid='0.26', ask='0.28', fills=[('o12', '0.45')], place=[(DOWN, '0.72', '0.35')], clip='0.05'),
        dict(t=52, bid='0.25', ask='0.27', clip='0.05'),
    ],
}
NULL_AT = ('1505z', 37)          # switch on, evaluator off: action_eval null
ERROR_AT = ('1505z', 12)         # the runner's containment: {"error": ...}
FULLFORM_AT = ('1500z', 22)      # the executor's full summary form (68d9da418)


def build(wt=WT, form='compact'):
    """the synthetic Railway-style log rows ({"timestamp","message"})"""
    AV, C, compact = _src(wt)
    rows, n = [], 0
    for hhmm, steps in SCRIPT.items():
        mk = 'cpc-btc-updown-5m-2026-12-05-' + hhmm
        idx = (int(hhmm[:2]) * 60 + int(hhmm[2:4])) // 5
        arm = 'B' if idx % 2 == 1 else 'A'
        lg = {'mode': 'ALTERNATE', 'arm': arm, 'on': arm == 'B', 'window_index': idx, 'min_usd': '0.01',
              'dip_usd': '0.02'}
        params = SimpleNamespace(straddle_trajectory_dip_usd=D('0.02'), straddle_trajectory_lock_min_usd=D('0.01'),
                                 straddle_trajectory_lock_preserve=lg['on'])
        inv = {UP: [D(0), D(0)], DOWN: [D(0), D(0)]}
        orders = {}
        base_s = int(hhmm[:2]) * 3600 + int(hhmm[2:4]) * 60
        for st in steps:
            fills = []
            for oid, q in st.get('fills', ()):
                o = orders[oid]
                q = D(q)
                inv[o['side']][0] += q
                inv[o['side']][1] += q * o['price']
                o['rem'] -= q
                if o['rem'] <= 0:
                    o['live'] = False
                fills.append([o['side'], str(q), str(o['price']), oid])
            for oid in st.get('cancel', ()):
                orders[oid]['live'] = False
            placed = []
            for side, px, q in st.get('place', ()):
                n += 1
                oid = 'o%d' % n
                orders[oid] = dict(side=side, price=D(px), qty=D(q), rem=D(q), live=True)
                placed.append([side, px, q, oid])
            work = [{'side': o['side'], 'price': o['price'], 'qty': o['qty']} for o in orders.values() if o['live']][-8:]
            tinv = {s: (inv[s][0], inv[s][1]) for s in (UP, DOWN)}
            full = _summary(AV.evaluate(
                inv=tinv, book={'bid': st['bid'], 'ask': st['ask'], 'bid_shares': '100', 'ask_shares': '100'},
                working=work, t=float(st['t']), limits=LIM,
                static={'pair_cap': D('0.96'), 'floor': C.trajectory_floor(tinv, [], params), 'anchors': None,
                        'cutoff_s': None, 'clip': D(st['clip']) if st['clip'] else None}))
            full = json.loads(json.dumps(full, default=str))
            if (hhmm, st['t']) == NULL_AT:
                ae = None
            elif (hhmm, st['t']) == ERROR_AT:
                ae = {'error': 'ZeroDivisionError'}
            elif form == 'compact' and compact is not None and (hhmm, st['t']) != FULLFORM_AT:
                ae = compact(full)
            else:
                ae = full
            s_ = base_s + st['t']
            utc = '2026-12-05T%02d:%02d:%02d' % (s_ // 3600, s_ % 3600 // 60, s_ % 60)
            doc = {'market': mk, 't_in_window_s': float(st['t']), 'bid': st['bid'], 'ask': st['ask'],
                   'depth_at_decision': {'bid_shares': '100', 'ask_shares': '100'}, 'action': 'X', 'why': 'X',
                   'placed': placed, 'cancelled': list(st.get('cancel', ())), 'fills': fills,
                   'entry': {'qty': st['clip']}, 'sizing': {}, 'halted_reason': None, 'p_up': None,
                   'action_eval': ae, 'no_avg_down_arm': None, 'lock_grow': lg, 'utc': utc + '+00:00'}
            rows.append({'timestamp': utc + '.000000000Z',
                         'message': 'L5_BTC5M_STEP ' + json.dumps(doc, sort_keys=True)})
        rows.append({'timestamp': '2026-12-05T%02d:%02d:31.000000000Z' % ((base_s + 270) // 3600, (base_s + 270) % 3600 // 60),
                     'message': 'L5_BTC5M_CLOSE ' + json.dumps({'market': mk, 'cancelled': [o for o, v in orders.items() if v['live']],
                                                                'filled_while_cancelling': []})})
    return rows


def _write(rows, d, name):
    fn = os.path.join(d, name)
    with gzip.open(fn, 'wt') as f:
        for r in rows:
            f.write(json.dumps(r) + '\n')
    return fn


def _strip(rows):
    out = []
    for r in rows:
        m = r['message']
        if m.startswith('L5_BTC5M_STEP '):
            j = json.loads(m[len('L5_BTC5M_STEP '):])
            for k in ('action_eval', 'no_avg_down_arm', 'lock_grow'):
                j.pop(k, None)
            m = 'L5_BTC5M_STEP ' + json.dumps(j, sort_keys=True)
        out.append(dict(r, message=m))
    return out


def _run(fn, wt, *extra):
    M = _monitor()
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = M.main(['--arms', 'lockgrow', '--lock-grow', 'ALTERNATE', '--date', '2026-12-05', '--worktree', wt,
                      *extra, fn])
    return out, buf.getvalue()


KEYS = ('steps', 'agree', 'differ', 'rec_buy', 'rec_hold', 'rec_guarantee_buy', 'guarantee_buy_agree',
        'missed_guarantee_buy', 'missed_best_buy')


def check(wt=WT):
    res = []
    n_logged = sum(len(v) for v in SCRIPT.values()) - 2
    with tempfile.TemporaryDirectory() as d:
        rows = build(wt)
        logged, txt = _run(_write(rows, d, 'logged.jsonl.gz'), wt)
        e = {}
        for r in logged.values():
            for k, v in r['eval'].items():
                e[k] = e.get(k, 0) + v
        res.append(('1. every logged step used as LOGGED (%d)' % n_logged, e.get('logged') == n_logged, e.get('logged')))
        res.append(('1. logged vs replayed agree on every logged step', e.get('logged_vs_replayed_agree') == n_logged
                    and not e.get('logged_vs_replayed_differ'), (e.get('logged_vs_replayed_agree'),
                                                                 e.get('logged_vs_replayed_differ'))))
        res.append(('1. report prints the logged-vs-replayed line', 'logged vs replayed evaluator (same STEP): agree' in txt, ''))
        replayed, _ = _run(_write(_strip(rows), d, 'stripped.jsonl.gz'), wt)
        same = all({k: logged[m]['eval'].get(k, 0) for k in KEYS} == {k: replayed[m]['eval'].get(k, 0) for k in KEYS}
                   and abs(logged[m]['eval_missed_guarantee_MODELED'] - replayed[m]['eval_missed_guarantee_MODELED'])
                   <= D('0.000001') for m in logged)
        res.append(('2. stripped (REPLAYED-only) run gives the same agreement figures', same,
                    [(logged[m]['eval_source'], replayed[m]['eval_source']) for m in logged]))
        res.append(('3. null and errored blocks fall back to REPLAYED', e.get('replayed') == 2
                    and e.get('logged_error:ZeroDivisionError') == 1, (e.get('replayed'), e.get('logged_error:ZeroDivisionError'))))
        bad = copy.deepcopy(rows)
        for r in bad:
            j = json.loads(r['message'][len('L5_BTC5M_STEP '):]) if r['message'].startswith('L5_BTC5M_STEP ') else None
            bg = (j or {}).get('action_eval') and j['action_eval'].get('best_guarantee')
            pk = 'px' if isinstance(bg, dict) and 'px' in bg else 'price'
            if isinstance(bg, dict) and bg.get(pk):
                bg[pk] = '0.01'
                r['message'] = 'L5_BTC5M_STEP ' + json.dumps(j, sort_keys=True)
                break
        else:
            j = None
        pert, _ = _run(_write(bad, d, 'perturbed.jsonl.gz'), wt)
        df = {}
        for r in pert.values():
            for k, v in r['logged_vs_replayed_diff_fields'].items():
                df[k] = df.get(k, 0) + v
        res.append(('4. a perturbed logged verdict is reported (best_guarantee.px)', j is not None
                    and df == {'best_guarantee.px': 1}, df))
        res.append(('5. logged arm used', all(r['arm_src'] == 'LOGGED' and r['arm'] == r['arm_slug'] for r in logged.values()),
                    [(r['arm_src'], r['arm']) for r in logged.values()]))
        flip = copy.deepcopy(rows)
        for r in flip:
            if r['message'].startswith('L5_BTC5M_STEP ') and '1505z' in r['message']:
                j = json.loads(r['message'][len('L5_BTC5M_STEP '):])
                j['lock_grow'] = dict(j['lock_grow'], arm='A', on=False)
                r['message'] = 'L5_BTC5M_STEP ' + json.dumps(j, sort_keys=True)
        fl, ftxt = _run(_write(flip, d, 'flip.jsonl.gz'), wt)
        res.append(('5. a logged arm contradicting the slug is reported', 'logged arm differs from slug' in ftxt
                    and fl['cpc-btc-updown-5m-2026-12-05-1505z']['arm'] == 'A', ''))
        ne, _ = _run(_write(rows, d, 'logged2.jsonl.gz'), wt, '--no-eval')
        ce = sum(r['eval'].get('logged', 0) for r in ne.values())
        res.append(('6. --no-eval still uses LOGGED verdicts', ce == n_logged and
                    not any(r['eval'].get('replayed') for r in ne.values()), ce))
    return res


def test_logged_vs_replayed_on_synthetic_fixture():
    bad = [r for r in check(WT) if not r[1]]
    assert not bad, bad


if __name__ == '__main__':
    wt = WT
    if '--worktree' in sys.argv:
        wt = sys.argv[sys.argv.index('--worktree') + 1]
    ok = True
    for name, passed, detail in check(wt):
        ok &= bool(passed)
        print('%-4s %s %s' % ('PASS' if passed else 'FAIL', name, detail if detail != '' else ''))
    print('ALL PASS' if ok else 'FAILURES')
    sys.exit(0 if ok else 1)
