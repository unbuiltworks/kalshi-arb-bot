"""Price-through avoidance rules for BTC5m maker OPEN/EXTEND legs: decide() wrapper (the gate), STEP-observable
features, the hftbacktest RiskAverse/OBS runner (primary) and CLS CAL/HAZARD (secondary), per-window metrics and
window-cluster bootstrap. Research only: every P&L here is SIMULATED (replay on PMData books that contain none of
our orders); nothing is shadow, live, filled, settled or realized.

The gate sits on the controller's OUTPUT, exactly where a default-off executor/controller flag would sit:
  * eligible event = a post-only BUY that is an OPEN (flat inventory) or EXTEND (side qty >= other side qty), either
    a new PLACE emitted by decide() at this STEP or a resting order of that role at this STEP. COMPLETE legs (the
    deficit side) and the completion taker are NEVER touched.
  * when the rule fires on an event: a new PLACE is dropped (skip, the controller re-decides next STEP); with
    pull=True (train exploration only) a resting order of that role gets a CANCEL. The pre-registered rules are
    skip-only (pull=False): on train, pulling changed no outcome.
  * every input is available at the decision instant: the STEP book (own bid/ask, own/opposite touch size), the
    previous STEP's book seen by this gate in this window, t, inventory, the order's price. No trades, no future
    book, no fills after the decision, no settlement.
"""
import collections
import math
import os
import sys
import zlib

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'event_data'))
import hbt_adapter as A  # noqa: E402
import hbt_benchmark as B  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
NS = A.NS
TICK = 0.01


def own_book(book, side):
    """-> (own bid, own ask, own-touch size, opposite-touch size) from a STEP book dict, or None."""
    try:
        bid, ask = float(book['bid']), float(book['ask'])
        bq, aq = float(book.get('bid_shares') or 'nan'), float(book.get('ask_shares') or 'nan')
    except (TypeError, ValueError, KeyError):
        return None
    if not (0 < bid < ask < 1):
        return None
    if side == 'UP':
        return bid, ask, bq, aq
    return round(1 - ask, 4), round(1 - bid, 4), aq, bq


def role_of(side, inventory):
    q = {s: float(inventory[s]['qty']) for s in inventory}
    o = 'DOWN' if side == 'UP' else 'UP'
    if q[side] <= 1e-9 and q[o] <= 1e-9:
        return 'OPEN'
    if q[side] < q[o] - 1e-9:
        return 'COMPLETE'
    return 'EXTEND'


def features(book, prev_book, side, px):
    """Decision-time features for a buy at px on side (own view). Missing inputs -> None values."""
    cur = own_book(book, side)
    if cur is None:
        return None
    ob, oa, qb, qa = cur
    f = dict(ob=ob, oa=oa, qb=qb, qa=qa, px=px, gap=int(round((ob - px) / TICK)),
             spread=int(round((oa - ob) / TICK)),
             imb=(qb / (qb + qa)) if (np.isfinite(qb) and np.isfinite(qa) and qb + qa > 0) else None,
             dob=None, qb_ratio=None)
    prv = own_book(prev_book, side) if prev_book is not None else None
    if prv is not None:
        f['dob'] = int(round((ob - prv[0]) / TICK))
        if abs(ob - prv[0]) < 1e-9 and np.isfinite(prv[2]) and prv[2] > 0 and np.isfinite(qb):
            f['qb_ratio'] = qb / prv[2]
    return f


class Gate:
    """decide()-compatible wrapper. rule: callable(features, role, t) -> bool (fire) or None (never fire).
    rr_p: random-removal control: fire on each eligible event with probability rr_p[window key] (seeded)."""

    def __init__(self, C, rule=None, rr_p=None, seed=0, log=None, name='C', pull=False):
        self.C, self.rule, self.rr_p, self.seed, self.log, self.name = C, rule, rr_p, seed, log, name
        #: pull=False (the pre-registered rules): only NEW OPEN/EXTEND post-only PLACE orders are eligible; resting
        #: orders are never evaluated, counted or cancelled
        self.pull = pull
        self.key = None
        self.reset('w')

    def reset(self, key):
        self.key = key
        self.prev_book = None
        self.last_t = -1.0
        self.n_elig = 0
        self.n_fire = 0
        self.rng = np.random.default_rng(zlib.crc32(('%s|%s|%d' % (self.name, key, self.seed)).encode()))

    def _fire(self, f, role, t):
        if self.rr_p is not None:
            p = self.rr_p.get(self.key, 0.0)
            return bool(self.rng.random() < p)
        if self.rule is None or f is None:
            return False
        return bool(self.rule(f, role, t))

    def decide(self, **kw):
        t = float(kw['t_in_window_s'])
        if t < self.last_t:
            self.prev_book = None
        self.last_t = t
        out = self.C.decide(**kw)
        book, inv = kw['book'], kw['inventory']
        orders = list(out.get('orders') or [])
        cancelled = {o.get('id') for o in orders if o.get('op') == 'CANCEL'}
        keep, extra = [], []
        for o in orders:
            if o.get('op', 'PLACE') == 'PLACE' and o.get('intent', 'BUY') == 'BUY' and o.get('post_only', True):
                role = role_of(o['side'], inv)
                if role in ('OPEN', 'EXTEND'):
                    f = features(book, self.prev_book, o['side'], float(o['price']))
                    if f is not None:
                        f['kind'] = 'PLACE'
                    self.n_elig += 1
                    fire = self._fire(f, role, t)
                    self.n_fire += fire
                    if self.log is not None:
                        self.log.append(dict(f or {}, key=self.key, t=t, kind='PLACE', side=o['side'], role=role,
                                             fire=fire))
                    if fire:
                        continue
            keep.append(o)
        for r in (kw.get('resting') or []) if self.pull else []:
            if r.get('cancel_pending') or r.get('id') in cancelled:
                continue
            role = role_of(r['side'], inv)
            if role not in ('OPEN', 'EXTEND'):
                continue
            f = features(book, self.prev_book, r['side'], float(r['price']))
            if f is not None:
                f['kind'] = 'REST'
            self.n_elig += 1
            fire = self._fire(f, role, t)
            self.n_fire += fire
            if self.log is not None:
                self.log.append(dict(f or {}, key=self.key, t=t, kind='REST', side=r['side'], role=role,
                                     fire=fire))
            if fire:
                extra.append({'op': 'CANCEL', 'id': r['id']})
        self.prev_book = dict(book)
        out = dict(out)
        out['orders'] = keep + extra
        return out


# ------------------------------------------------------------------------------------------- windows
def slug_start_ns(slug):
    return int(np.datetime64('%sT%s:%s:00' % (slug[-16:-6], slug[-5:-3], slug[-3:-1]), 'ns').astype(np.int64))


def list_windows(dates, slugs=None, data_dir=None):
    import glob
    data_dir = data_dir or os.path.join(ROOT, 'data', 'pmdata')
    out = []
    for p in sorted(glob.glob(os.path.join(data_dir, 'l2', '*', '*.parquet'))):
        date, slug = p.split(os.sep)[-2], os.path.basename(p)[:-8]
        if date not in dates or (slugs is not None and slug not in slugs):
            continue
        tp = os.path.join(data_dir, 'trades', date, slug + '.parquet')
        if os.path.exists(tp):
            out.append((slug, date, p, tp))
    return out


def prepare(win):
    """-> prepared window dict (events, path, settlement INFERRED by hbt_benchmark.infer_settlement)."""
    import pandas as pd
    slug, date, l2p, trp = win
    l2, tr = pd.read_parquet(l2p), pd.read_parquet(trp)
    start = slug_start_ns(slug)
    ev, rep, applied = A.build_events(l2, tr, 'UP', t_from_ns=start - 120 * NS, t_to_ns=start + 330 * NS)
    path = B.Path(applied)
    ltp = float(tr.sort_values('timestamp', kind='stable').price.iloc[-1]) if len(tr) else None
    up, lab = B.infer_settlement(path, start, ltp)
    return dict(slug=slug, date=date, ev=ev, path=path, start=start, up=up, lab=lab,
                steps=B.step_rows(path, start))


# ------------------------------------------------------------------------------------------- metrics
def decompose(pos, cost, fees, up_won):
    """-> net, matched-pair P&L, residual P&L, matched contracts, capital (all SIMULATED)."""
    qu, qd = pos['UP'], pos['DOWN']
    m = min(qu, qd)
    au = cost['UP'] / qu if qu > 1e-12 else 0.0
    ad = cost['DOWN'] / qd if qd > 1e-12 else 0.0
    matched = m * (1.0 - au - ad)
    net = (qu if up_won else qd) - cost['UP'] - cost['DOWN'] - fees
    return dict(net=net, matched_pnl=matched, residual_pnl=net - matched + fees, fees=fees, matched_ct=m,
                capital=cost['UP'] + cost['DOWN'] + fees, contracts=qu + qd)


def run_hbt_window(p, policy, params, queue='RA', latency='OBS'):
    r = B.run_hbt(p['ev'], p['start'], policy, params, p['up'], p['path'], queue=queue, latency=latency)
    d = decompose(r['pos'], r['cost'], r['fees'], p['up'])
    fl = r['fill_log']
    d.update(fills=len(fl), maker_fills=sum(not f['taker'] for f in fl), taker_fills=sum(f['taker'] for f in fl),
             fill_log=fl)
    return d


def run_cls_window(p, policy, params, model, seeds=5):
    """CLS secondary: mean over seeds of the decomposed metrics (paired seeds per window across arms)."""
    import cls
    import fill_diag
    if model == 'HAZARD':
        fill_diag.set_model(fill_diag.NAMED['LOW'])
        cls.set_fill_model(B.HAZARD_MODEL)
    else:
        fill_diag.set_model(fill_diag.NAMED[model])
        cls.set_fill_model(None)
    acc = collections.defaultdict(float)
    for i in range(seeds):
        if hasattr(policy, 'reset'):
            policy.reset(p['slug'])
        r = cls.simulate(policy, params, params, p['steps'], bool(p['up']),
                         seed=zlib.crc32(('%s|%d' % (p['slug'], i)).encode()))
        for k_out, k_in in (('net', 'net'), ('capital', 'capital'), ('fills', 'fills'), ('matched_pnl', 'matched'),
                            ('residual_pnl', 'residual'), ('fees', 'fees'), ('matched_ct', 'mq')):
            acc[k_out] += float(r[k_in]) / seeds
    return dict(acc)


# ------------------------------------------------------------------------------------------- statistics
def cluster_boot(a, b=None, metric='net', nb=4000, seed=7, alpha=0.05, ratio=False):
    """Paired window-cluster bootstrap of the per-window mean difference a - b (or of a alone when b is None).
    ratio=True: difference of sum(net)/sum(capital) (net per $ deployed). -> (point, lo, hi)."""
    keys = sorted(set(a) & set(b)) if b is not None else sorted(a)
    if ratio:
        na = np.array([a[k]['net'] for k in keys]); ca = np.array([a[k]['capital'] for k in keys])
        nb_ = np.array([b[k]['net'] for k in keys]) if b is not None else None
        cb = np.array([b[k]['capital'] for k in keys]) if b is not None else None

        def stat(i):
            v = na[i].sum() / ca[i].sum() if ca[i].sum() > 0 else 0.0
            if b is not None:
                v -= nb_[i].sum() / cb[i].sum() if cb[i].sum() > 0 else 0.0
            return v
    else:
        x = np.array([a[k][metric] - (b[k][metric] if b is not None else 0.0) for k in keys])

        def stat(i):
            return x[i].mean()
    n = len(keys)
    rng = np.random.default_rng(seed)
    pt = stat(np.arange(n))
    bs = np.array([stat(rng.integers(0, n, n)) for _ in range(nb)])
    return float(pt), float(np.percentile(bs, 100 * alpha / 2)), float(np.percentile(bs, 100 * (1 - alpha / 2)))


def agg(per):
    ks = sorted(per)
    n = len(ks)
    s = lambda m: sum(per[k].get(m, 0.0) for k in ks)
    cap = s('capital')
    return dict(windows=n, net=s('net'), matched_pnl=s('matched_pnl'), residual_pnl=s('residual_pnl'),
                fees=s('fees'), matched_ct=s('matched_ct'), contracts=s('contracts'), capital=cap,
                net_per_usd=s('net') / cap if cap else None, fills_w=s('fills') / n if n else None,
                net_w=s('net') / n if n else None)
