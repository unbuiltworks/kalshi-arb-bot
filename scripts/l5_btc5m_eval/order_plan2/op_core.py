"""BTC5m whole-order-plan selector in the replay loop: execution model EXM1, the conservative execution layer, the
plan selector PS1, the same-volume random control and the metrics. Research only: every P&L here is SIMULATED
(replay on PMData books that contain none of our orders); nothing is shadow, live, filled, settled or realized.

EXM1 (decision-time execution model). For a post-only BUY of `side` at all-in price px, decided at STEP time t:
  cell  = (age NEW|AGED, role OPEN|EXTEND|COMPLETE, depth bucket, time-remaining bucket, own-price bucket)
  P1    = P(the order fills before the next STEP, 5.5 s) -- rejects and cancels count as no fill
  a     = E[y - pi | fill]: adverse selection, pi = own mid at the decision, y = own mid 60 s after the fill
          (martingale proxy of the settlement value) or the settlement when that is past t = 290 s
Joint structure: fills are conditionally independent GIVEN the settlement outcome, with prior P(own wins) = pi:
  P(fill | own wins) = P1 (pi + a) / pi,  P(fill | own loses) = P1 (1 - pi - a) / (1 - pi)
so a UP buy and a DOWN buy are negatively dependent through the outcome and each fill moves P(UP) (Bayes). Every
feature is known at the decision instant (STEP book, inventory, t, the order's own price/age); y and the outcome are
labels only. Cells are Beta/mean-shrunk to their parents (role x depth -> role -> age).

The selector PS1 sits on the controller's OUTPUT (where a default-off flag would sit) and can only
  * keep a controller post-only BUY as is, re-price it 1-3 ticks deeper, or drop it (open one side / both sides,
    extend, complete, replenish and recovery buys are all controller PLACEs: each is kept, re-priced or dropped);
  * cancel a resting maker buy whose one-STEP EV is negative (cancel / stop adding);
so every plan it can send lies inside the controller's own risk envelope (same side, same quantity, price <= the
controller's, or nothing). The completion taker and every controller CANCEL pass through unchanged. The chosen plan
is scored with src/l5_order_plan_value.evaluate_plan (pending = kept resting orders, additions = chosen PLACEs,
scenarios = EXM1) and its blocks are logged; risk reduction is never counted as profit.
"""
import collections
import importlib.util
import json
import math
import os
import sys
import zlib
from decimal import Decimal as D

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'pricethrough'))
sys.path.insert(0, os.path.join(HERE, '..', 'opening_plan'))
import pt_core as P  # noqa: E402
import hbt_benchmark as B  # noqa: E402

TICK = 0.01
NS = P.NS
STEP = B.STEP_S
VERSION = 'EXM1'
DEPTH_BK = ((0, 0, 'd0'), (1, 1, 'd1'), (2, 2, 'd2'), (3, 4, 'd3_4'), (5, 999, 'd5p'))
TREM_BK = ((200, 999, 't200p'), (120, 200, 't120'), (60, 120, 't60'), (-999, 60, 't0'))
PX_BK = ((0, .25, 'p00'), (.25, .45, 'p25'), (.45, .55, 'p45'), (.55, .75, 'p55'), (.75, 1.01, 'p75'))
M_P, M_A = 20.0, 30.0
SHIFTS = (0, 1, 2, 3)


def bk(v, table):
    for lo, hi, name in table:
        if lo <= v < hi or (lo == hi and v == lo):
            return name
    return table[-1][2] if v >= table[-1][0] else table[0][2]


def depth_bk(d):
    d = max(0, int(d))
    for lo, hi, name in DEPTH_BK:
        if lo <= d <= hi:
            return name
    return 'd5p'


def feats(book, side, px, inv, t, age):
    """-> decision-time features of a BUY at px on side, or None (unusable book)."""
    ob = P.own_book(book, side)
    if ob is None:
        return None
    bid, ask = ob[0], ob[1]
    pi = (bid + ask) / 2
    d = int(round((bid - px) / TICK))
    role = P.role_of(side, inv)
    return dict(age='NEW' if age <= 1e-9 else 'AGED', role=role, depth=d, dbk=depth_bk(d), trem=300.0 - t,
                tbk=bk(300.0 - t, TREM_BK), pbk=bk(px, PX_BK), pi=pi, px=px, spread=int(round((ask - bid) / TICK)))


def cell_keys(f):
    return [(f['age'], f['role'], f['dbk'], f['tbk'], f['pbk']), (f['age'], f['role'], f['dbk']), (f['age'], f['role']),
            (f['age'],)]


def ks(k):
    return '|'.join(k)


# ------------------------------------------------------------------------------------------- EXM1 fit / apply
def fit(snaps, m_p=M_P, m_a=M_A):
    """snaps: dicts with age, role, dbk, tbk, pbk, fill (0/1), y_minus_pi (fills only). -> model dict."""
    acc = collections.defaultdict(lambda: [0, 0, 0.0])          # n, fills, sum(y - pi)
    for s in snaps:
        f = dict(s)
        for k in cell_keys(f):
            a = acc[ks(k)]
            a[0] += 1
            a[1] += s['fill']
            if s['fill']:
                a[2] += s['y_minus_pi']
    cells = {}
    # resolve top-down: (age) unshrunk, then children shrunk to parent
    for depth in (1, 2, 3, 5):
        for k, (n, nf, sy) in acc.items():
            parts = k.split('|')
            if len(parts) != depth:
                continue
            if depth == 1:
                p1 = nf / n if n else 0.0
                a = sy / nf if nf else 0.0
            else:
                par = cells['|'.join(parts[:-1] if depth != 5 else parts[:3])]
                p1 = (nf + m_p * par['p1']) / (n + m_p)
                a = (sy + m_a * par['a']) / (nf + m_a)
            cells[k] = dict(p1=p1, a=a, n=n, fills=nf)
    return dict(version=VERSION, m_p=m_p, m_a=m_a, cells=cells, kappa={}, horizon_s=STEP,
                doc='P1 = P(fill before next STEP); a = E[own mid 60 s after fill (or settlement) - pi | fill]')


def lookup(model, f):
    for k in cell_keys(f):
        c = model['cells'].get(ks(k))
        if c is not None:
            return c['p1'], c['a']
    return 0.0, 0.0


def order_ev(model, f, qty):
    """one-STEP expected settlement value of the order ($): q * P1 * (pi + a - px). Maker fee 0 (venue-confirmed)."""
    p1, a = lookup(model, f)
    return qty * p1 * (f['pi'] + a - f['px']), p1, a


def cond_fill(model, f):
    """-> (P(fill | own side wins), P(fill | own side loses)), clipped to [0, 1]."""
    p1, a = lookup(model, f)
    pi = min(max(f['pi'], 0.005), 0.995)
    pw = min(max(p1 * (pi + a) / pi, 0.0), 1.0)
    pl = min(max(p1 * (1 - pi - a) / (1 - pi), 0.0), 1.0)
    return pw, pl


def scenarios(model, orders, pi_up):
    """orders: list of (side, feats). -> evaluate_plan scenario rows (exact Decimal weights summing to 1)."""
    n = len(orders)
    cf = [cond_fill(model, f) for _, f in orders]
    rows = []
    for m in range(1 << n):
        fs = [(m >> j) & 1 for j in range(n)]
        pu = pi_up
        pd_ = 1 - pi_up
        for (s, _), (pw, pl), x in zip(orders, cf, fs):
            pf_up = pw if s == 'UP' else pl          # P(fill | UP wins)
            pf_dn = pl if s == 'UP' else pw          # P(fill | DOWN wins)
            pu *= pf_up if x else (1 - pf_up)
            pd_ *= pf_dn if x else (1 - pf_dn)
        w = pu + pd_
        if w <= 0:
            continue
        rows.append([w, pu / w, fs])
    tot = sum(r[0] for r in rows)
    out, acc = [], D(0)
    q = D('0.000000000001')
    for i, (w, pu, fs) in enumerate(rows):
        wd = (D(repr(w / tot))).quantize(q) if i < len(rows) - 1 else D(1) - acc
        if i < len(rows) - 1:
            acc += wd
        out.append(dict(weight=max(wd, D(0)), p_up=min(max(D(repr(pu)).quantize(q), D(0)), D(1)), fills=fs))
    s = sum(r['weight'] for r in out)
    if s != 1:                                       # clip residue (only when the last weight went negative)
        out[-1]['weight'] += D(1) - s
    return out


def load_opv(root):
    path = os.path.join(os.path.abspath(root), 'src', 'l5_order_plan_value.py')
    spec = importlib.util.spec_from_file_location('_opv_%d' % zlib.crc32(path.encode()), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ------------------------------------------------------------------------------------------- policy layers
def _is_maker_buy(o):
    return o.get('op', 'PLACE') == 'PLACE' and o.get('intent', 'BUY') == 'BUY' and o.get('post_only', True)


class Shift:
    """training only: every controller post-only BUY PLACE re-priced k ticks deeper (>= 0.01)."""

    def __init__(self, C, k):
        self.C, self.k = C, k

    def reset(self, key):
        pass

    def decide(self, **kw):
        out = dict(self.C.decide(**kw))
        if self.k:
            os_ = []
            for o in out.get('orders') or []:
                if _is_maker_buy(o):
                    o = dict(o, price=D('%.2f' % max(0.01, float(o['price']) - self.k * TICK)))
                os_.append(o)
            out['orders'] = os_
        return out


class Outer:
    """the conservative execution layer + recorder. Drops each post-only BUY PLACE with probability reject_p (a
    post-only reject the simulator does not produce), keyed on (window, t, side, price, qty) so every arm that sends
    the same order at the same STEP gets the same draw. Records NEW/AGED snapshots when rec is a list."""

    def __init__(self, inner, reject_p=0.0, rec=None):
        self.inner, self.reject_p, self.rec = inner, reject_p, rec
        self.key = 'w'
        self.n_sent = self.n_rej = 0

    def reset(self, key):
        self.key = key
        self.n_sent = self.n_rej = 0
        if hasattr(self.inner, 'reset'):
            self.inner.reset(key)

    def _rej(self, t, o):
        if self.reject_p <= 0:
            return False
        h = zlib.crc32(('%s|%.2f|%s|%s|%s' % (self.key, t, o['side'], o['price'], o['qty'])).encode())
        return (h % 1000003) / 1000003.0 < self.reject_p

    def decide(self, **kw):
        t = float(kw['t_in_window_s'])
        out = dict(self.inner.decide(**kw))
        keep = []
        for o in out.get('orders') or []:
            if _is_maker_buy(o):
                self.n_sent += 1
                r = self._rej(t, o)
                self.n_rej += r
                if self.rec is not None:
                    f = feats(kw['book'], o['side'], float(o['price']), kw['inventory'], t, 0.0)
                    if f is not None:
                        self.rec.append(dict(f, key=self.key, t=t, side=o['side'], t0=t, rejected=r,
                                             qty=float(o['qty'])))
                if r:
                    continue
            keep.append(o)
        if self.rec is not None:
            cancelled = {o.get('id') for o in keep if o.get('op') == 'CANCEL'}
            for r in kw.get('resting') or []:
                if r.get('cancel_pending') or r.get('id') in cancelled:
                    continue
                age = float(r.get('age_s') or 0.0)
                f = feats(kw['book'], r['side'], float(r['price']), kw['inventory'], t, max(age, 1e-6))
                if f is not None:
                    self.rec.append(dict(f, key=self.key, t=t, side=r['side'], t0=round(t - age, 2), rejected=False,
                                         qty=float(r['qty'])))
        out['orders'] = keep
        return out


class Selector:
    """PS1: per controller post-only BUY PLACE choose KEEP / DEEPER_1..3 / DROP by EXM1 one-STEP EV; cancel a resting
    maker buy whose EV < 0; score the chosen plan with evaluate_plan. stats: per-window event counts."""

    MENU = ('KEEP', 'DEEPER_1', 'DEEPER_2', 'DEEPER_3', 'DROP')

    def __init__(self, C, model, opv, limits, cancel=True, log=None):
        self.C, self.model, self.opv, self.limits, self.cancel, self.log = C, model, opv, limits, cancel, log
        self.key = 'w'
        self.stats = {}

    def reset(self, key):
        self.key = key
        self.stats[key] = collections.Counter()

    def _plan_check(self, kw, t, pending, adds):
        inv = kw['inventory']
        book = kw['book']
        ob = P.own_book(book, 'UP')
        pi_up = (ob[0] + ob[1]) / 2
        items = [(s, f) for s, _, _, f in pending] + [(s, f) for s, _, _, f in adds]
        if len(items) > 8:
            return None
        rows = scenarios(self.model, items, pi_up)
        invd = {s: (D(str(inv[s]['qty'])), D(str(inv[s]['cost']))) for s in ('UP', 'DOWN')}
        q = {s: float(inv[s]['qty']) for s in inv}
        c = sum(float(inv[s]['cost']) for s in inv)
        lim = dict(self.limits)
        lock = min(q['UP'] - c, q['DOWN'] - c)
        if lock >= 0.01:
            lim['floor'] = '0.01'
        return self.opv.evaluate_plan(
            inventory=invd, pending=[(s, D('%.2f' % px), D(str(qq))) for s, px, qq, _ in pending],
            additions=[(s, D('%.2f' % px), D(str(qq))) for s, px, qq, _ in adds], scenarios=rows, limits=lim)

    def decide(self, **kw):
        t = float(kw['t_in_window_s'])
        st = self.stats.setdefault(self.key, collections.Counter())
        out = dict(self.C.decide(**kw))
        book, inv = kw['book'], kw['inventory']
        orders = list(out.get('orders') or [])
        c_cancel = {o.get('id') for o in orders if o.get('op') == 'CANCEL'}
        keep, adds, ctrl_adds = [], [], []
        for o in orders:
            if not _is_maker_buy(o):
                keep.append(o)
                continue
            st['places'] += 1
            px0, qty = float(o['price']), float(o['qty'])
            best = ('DROP', 0.0, None, None)
            ev0 = None
            for j, name in enumerate(self.MENU[:4]):
                px = round(px0 - j * TICK, 2)
                if px < 0.01:
                    continue
                f = feats(book, o['side'], px, inv, t, 0.0)
                if f is None:
                    continue
                ev, _, _ = order_ev(self.model, f, qty)
                if j == 0:
                    ev0 = ev
                    ctrl_adds.append((o['side'], px, qty, f))
                if ev > best[1] + 1e-12:
                    best = (name, ev, px, f)
            st['choice_' + best[0]] += 1
            st['ev_ctrl'] += ev0 or 0.0
            st['ev_chosen'] += best[1]
            if best[0] != 'DROP':
                adds.append((o, best[2], best[3]))
        pending, cancels = [], []
        for r in kw.get('resting') or []:
            if r.get('cancel_pending') or r.get('id') in c_cancel:
                continue
            f = feats(book, r['side'], float(r['price']), inv, t, max(float(r.get('age_s') or 0.0), 1e-6))
            if f is None:
                pending.append((r['side'], float(r['price']), float(r['qty']), None))
                continue
            st['resting'] += 1
            ev, _, _ = order_ev(self.model, f, float(r['qty']))
            if self.cancel and ev < 0:
                cancels.append({'op': 'CANCEL', 'id': r['id']})
                st['cancel_neg_ev'] += 1
                st['ev_cancelled'] += ev
            else:
                pending.append((r['side'], float(r['price']), float(r['qty']), f))
        pend_ok = [x for x in pending if x[3] is not None]
        adds_l = [(o['side'], px, float(o['qty']), f) for o, px, f in adds]
        if adds_l:
            try:
                r = self._plan_check(kw, t, pend_ok, adds_l)
                rc = self._plan_check(kw, t, pend_ok, ctrl_adds) if ctrl_adds else None
            except Exception as exc:                    # noqa: BLE001
                st['plan_error_' + type(exc).__name__] += 1
                r = rc = None
            if r is not None:
                st['plans'] += 1
                st['plan_ev'] += float(r['incremental_ev'])
                st['plan_winwin'] += float(r['winwin_probability'])
                for b in r['blocks']:
                    st['block_' + b] += 1
                new_blocks = set(r['blocks']) - set((rc or {}).get('blocks') or [])
                while new_blocks and adds:
                    # fall back: drop the lowest-EV addition (never adds risk beyond the controller's plan)
                    evs = [order_ev(self.model, f, float(o['qty']))[0] for o, _, f in adds]
                    i = int(np.argmin(evs))
                    adds.pop(i)
                    adds_l.pop(i)
                    st['block_fallback_drop'] += 1
                    r = self._plan_check(kw, t, pend_ok, adds_l) if adds_l else None
                    new_blocks = set((r or {}).get('blocks') or []) - set((rc or {}).get('blocks') or [])
        for o, px, _ in adds:
            keep.append(dict(o, price=D('%.2f' % px)))
        out['orders'] = keep + cancels
        return out


class Rand:
    """same-volume random control for PS1: per window, drop each controller post-only BUY PLACE with PS1's drop rate,
    re-price kept ones deeper with PS1's empirical shift distribution, cancel each eligible resting maker buy with
    PS1's cancel rate. Seeded per (window, seed)."""

    def __init__(self, C, rates, seed):
        self.C, self.rates, self.seed = C, rates, seed
        self.key = 'w'
        self.rng = None

    def reset(self, key):
        self.key = key
        self.rng = np.random.default_rng(zlib.crc32(('RAND|%s|%d' % (key, self.seed)).encode()))

    def decide(self, **kw):
        r = self.rates.get(self.key) or dict(drop=0.0, shift=[1.0, 0, 0, 0], cancel=0.0)
        out = dict(self.C.decide(**kw))
        orders = list(out.get('orders') or [])
        c_cancel = {o.get('id') for o in orders if o.get('op') == 'CANCEL'}
        keep = []
        for o in orders:
            if not _is_maker_buy(o):
                keep.append(o)
                continue
            if self.rng.random() < r['drop']:
                continue
            j = int(self.rng.choice(4, p=r['shift']))
            px = max(0.01, float(o['price']) - j * TICK)
            keep.append(dict(o, price=D('%.2f' % px)))
        for x in kw.get('resting') or []:
            if x.get('cancel_pending') or x.get('id') in c_cancel:
                continue
            if self.rng.random() < r['cancel']:
                keep.append({'op': 'CANCEL', 'id': x['id']})
        out['orders'] = keep
        return out


def rand_rates(stats):
    """PS1 per-window stats -> Rand rates."""
    out = {}
    for k, s in stats.items():
        n = s.get('places', 0)
        kept = [s.get('choice_' + m, 0) for m in ('KEEP', 'DEEPER_1', 'DEEPER_2', 'DEEPER_3')]
        tk = sum(kept)
        out[k] = dict(drop=(s.get('choice_DROP', 0) / n) if n else 0.0,
                      shift=[x / tk for x in kept] if tk else [1.0, 0.0, 0.0, 0.0],
                      cancel=(s.get('cancel_neg_ev', 0) / s['resting']) if s.get('resting') else 0.0)
    return out


# ------------------------------------------------------------------------------------------- labels / metrics
def label_snaps(snaps, fill_log, p):
    """attach fill (before the next STEP) and y - pi to recorded snapshots of one window (SIMULATED tape run)."""
    fl = collections.defaultdict(list)
    for f in fill_log:
        if f.get('taker'):
            continue
        fl[(f['side'], round(f['p'], 2), round(f['t_place'], 2))].append(f)
    for s in snaps:
        hits = [f for f in fl.get((s['side'], round(s['px'], 2), round(s['t0'], 2)), [])
                if s['t'] < f['t_fill'] <= s['t'] + STEP + 1e-9]
        s['fill'] = int(bool(hits) and not s['rejected'])
        if s['fill']:
            tf = hits[0]['t_fill']
            if tf + 60 <= 290:
                y = p['path'].own_mid(p['start'] + int((tf + 60) * NS), s['side'])
            else:
                y = np.nan
            if not np.isfinite(y):
                y = float((s['side'] == 'UP') == bool(p['up']))
            s['y_minus_pi'] = float(y) - s['pi']
            s['settle_minus_pi'] = float((s['side'] == 'UP') == bool(p['up'])) - s['pi']
            i = p['path'].at(p['start'] + int((tf + 0.5) * NS))
            ob = np.nan
            if i is not None:
                ob = p['path'].bb[i] if s['side'] == 'UP' else 1 - p['path'].ba[i]
            s['through'] = int(bool(np.isfinite(ob) and ob < s['px'] - 1e-9))
        else:
            s['y_minus_pi'] = 0.0
    return snaps


def lock_floor(fill_log, fees_by_fill=True):
    """-> (reached a confirmed floor >= +0.01, ended with floor >= +0.01) from the window's fill log."""
    q = {'UP': 0.0, 'DOWN': 0.0}
    c = 0.0
    reached = False
    for f in sorted(fill_log, key=lambda x: x['t_fill']):
        q[f['side']] += f['q']
        c += f['q'] * f['p'] + (f.get('fee') or 0.0)
        if min(q['UP'] - c, q['DOWN'] - c) >= 0.01 - 1e-12:
            reached = True
    end = min(q['UP'] - c, q['DOWN'] - c) >= 0.01 - 1e-12
    return reached, (end if reached else None)


def run_window(p, policy, params, queue='RA', latency='SLOW'):
    raw = B.run_hbt(p['ev'], p['start'], policy, params, p['up'], p['path'], queue=queue, latency=latency)
    r = P.decompose(raw['pos'], raw['cost'], raw['fees'], p['up'])
    fl = raw['fill_log']
    r.update(fills=len(fl), maker_fills=sum(not f['taker'] for f in fl), taker_fills=sum(f['taker'] for f in fl),
             fill_log=fl, subs=raw['subs'], rejected=raw['rejected'], cancels=raw['cancels'])
    lr, le = lock_floor(r['fill_log'])
    r['lock_reached'] = float(lr)
    r['lock_kept'] = float(bool(le)) if lr else 0.0
    return r
