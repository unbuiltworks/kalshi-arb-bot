"""Why are BTC5m post-only orders REJECTED, and what does it cost? (read-only, offline)

Input: lane logs (any mix of get-logs dumps / JSONL / JSONL.gz; same loader as campaign_monitor.py),
which must include L5_BTC5M_STEP and L5_BTC5M_SESSION_REPORT (the SESSION_REPORT carries every
order's venue state and createTime / insertTime / lastTransactTime). Optional: windows CSV with
id_slug,out_up_won for settled outcomes (else the outcome is inferred from settled P&L).

For every post-only order the venue saw, joined to the STEP that placed it:
  decision time      window start + STEP t_in_window_s (the executor's `now` for the step)
  latency            venue createTime - decision time
  book age           STEP pricing.stream_age_s (the authenticated book the step was priced on)
  margin_dec         ticks between our price and our side's offer at decision
                     (UP: auth ask; DOWN: 1 - auth bid; the venue quotes YES, a DOWN buy is a YES sell)
  margin_after       the same against STEP `depth`, re-read after placement and the fill poll
  margin_public      the same against the public book recorded at decision
  self_cross         an own opposite-side order live at our insert time with price_ours + price_theirs >= 1
                     (a DOWN buy at p is a YES sell at 1 - p, which crosses our own YES bid >= 1 - p)

Causes, first match wins (each rejected order gets exactly one):
  SELF_CROSS             crosses our own live opposite-side order
  AT_OR_THROUGH_AT_DECISION  margin_dec <= 0 (the auth guard did not judge it: non-AUTH step or no book)
  BOOK_MOVED_SEEN        margin_dec >= 1, margin_after <= 0 (the book moved onto our price before insert)
  AUTH_BOOK_STALE        margin_dec >= 1, margin_public <= 0 (public book already crossed: auth book behind)
  UNOBSERVED_MOVE        none of the above visible in the logged snapshots

Economic cost (MODELED, labelled): one tick back from the rejected price (the smallest correction), the
order is assumed to rest until the next STEP that places on that side, or 30 s; it "fills" if that
side's offer reaches the one-tick-back price at a later STEP (a trade-through proxy; queue ignored).
Fill value is settled (won - price) per contract and the +30/+60 s side-mid markout. What the controller
actually did next on that side: re-placed (and the re-placed order's fate), or nothing (missed).

usage: python3 -I postonly_rejections.py [--windows windows.csv[.gz]] [--from YYYY-MM-DD-HHMM] FILE...
"""
from __future__ import annotations

import argparse
import bisect
import collections
import csv
import datetime as dt
import gzip
import json
import math
import os
import statistics as stt
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import campaign_monitor as CM  # noqa: E402

TICK = 0.01
HOLD_S = 30.0


def ts(x):
    if not x:
        return None
    x = x.rstrip('Z')
    if '.' in x:
        a, b = x.split('.', 1)
        x = a + '.' + b[:6]
    try:
        return dt.datetime.fromisoformat(x).replace(tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return None


def wstart(slug):
    d, hm = slug[-16:-6], slug[-5:-1]
    return dt.datetime.fromisoformat(d + 'T' + hm[:2] + ':' + hm[2:] + ':00').replace(
        tzinfo=dt.timezone.utc).timestamp()


def f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def side_limit(side, bid, ask):
    """our side's offer from the UP (YES) book"""
    if side == 'UP':
        return ask
    return None if bid is None else 1.0 - bid


def side_bid(side, bid, ask):
    if side == 'UP':
        return bid
    return None if ask is None else 1.0 - ask


def ci(xs):
    if len(xs) < 2:
        return None
    m = stt.mean(xs)
    se = stt.stdev(xs) / math.sqrt(len(xs))
    return m - 1.96 * se, m + 1.96 * se


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='+')
    ap.add_argument('--windows')
    ap.add_argument('--from', dest='frm')
    ap.add_argument('--to', dest='to')
    ap.add_argument('--tsv')
    a = ap.parse_args(argv)
    rows = CM.load(a.files)
    won = {}
    if a.windows:
        op = gzip.open if a.windows.endswith('.gz') else open
        for r in csv.DictReader(op(a.windows, 'rt')):
            if r.get('out_up_won') in ('True', 'False'):
                won[r['id_slug']] = r['out_up_won'] == 'True'

    def keep(mk):
        k = mk[-16:]
        return (not a.frm or k >= a.frm[-16:]) and (not a.to or k <= a.to[-16:])

    steps = collections.defaultdict(list)       # market -> STEP dicts (in order)
    placed_at = {}                               # order id -> (market, step index)
    orders = {}                                  # order id -> SESSION_REPORT order (+ market)
    settled = {}
    inv = collections.defaultdict(lambda: {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]})
    for t_, lab, j, _ in rows:
        mk = j.get('market') or ''
        if lab == 'L5_BTC5M_STEP' and mk and keep(mk):
            st = dict(j)
            st['_ts'] = t_
            for fl in j.get('fills') or []:
                inv[mk][fl[0]][0] += float(fl[1])
                inv[mk][fl[0]][1] += float(fl[1]) * float(fl[2])
            steps[mk].append(st)
            for p in j.get('placed') or []:
                placed_at[p[3]] = (mk, len(steps[mk]) - 1)
        elif lab == 'L5_BTC5M_SESSION_REPORT' and mk and keep(mk):
            for o in j.get('orders') or []:
                orders[o.get('venue_order_id')] = dict(o, market=mk)
        elif lab in ('L5_BTC5M_MIDWINDOW_SETTLEMENT', 'L5_BTC5M_PERSISTENT_WINDOW'):
            for s_ in (j.get('settlement') or {}).get('settled') or []:
                settled.setdefault(s_.get('market'), f(s_.get('settlement_pnl')))
        elif lab == 'L5_BTC5M_SETTLEMENT_RECOVERY':
            for s_ in j.get('recovered') or []:
                settled.setdefault(s_.get('market'), f(s_.get('settlement_pnl')))
                if s_.get('up_won') is not None:
                    won.setdefault(s_.get('market'), bool(s_.get('up_won')))
    # outcome inference from settled P&L where no windows file gave it
    for mk, p in settled.items():
        if mk in won or p is None or mk not in inv:
            continue
        iv = inv[mk]
        c = iv['UP'][1] + iv['DOWN'][1]
        pu, pd = iv['UP'][0] - c, iv['DOWN'][0] - c
        if abs(pu - pd) > 1e-5:
            if abs(p - pu) < 2e-5:
                won[mk] = True
            elif abs(p - pd) < 2e-5:
                won[mk] = False

    by_mk_orders = collections.defaultdict(list)
    for oid, o in orders.items():
        by_mk_orders[o['market']].append(o)

    recs = []
    for oid, o in orders.items():
        if o.get('sent_post_only') is not True or oid not in placed_at:
            continue
        mk, si = placed_at[oid]
        st = steps[mk][si]
        v = o.get('venue') or {}
        side, px = o.get('side'), f(o.get('price'))
        rej = o.get('venue_state') == 'ORDER_STATE_REJECTED'
        t_dec = wstart(mk) + float(st.get('t_in_window_s') or 0)
        t_cr, t_in, t_last = ts(v.get('createTime')), ts(v.get('insertTime')), ts(v.get('lastTransactTime'))
        pr = st.get('pricing') or {}
        dad = st.get('depth_at_decision') or {}
        dep = st.get('depth') or {}
        pub = pr.get('public') or {}
        b_dec, a_dec = f(pr.get('bid') if pr.get('bid') is not None else st.get('bid')), \
            f(pr.get('ask') if pr.get('ask') is not None else st.get('ask'))
        lim_dec = side_limit(side, b_dec, a_dec)
        lim_aft = side_limit(side, f(dep.get('bid')), f(dep.get('ask')))
        lim_pub = side_limit(side, f(pub.get('bid')), f(pub.get('ask')))
        mg = lambda L: None if (L is None or px is None) else round((L - px) / TICK)  # noqa: E731
        # self-cross: own opposite-side order live at our insert time
        sc = False
        for o2 in by_mk_orders[mk]:
            if o2 is o or o2.get('side') == side or o2.get('venue_state') == 'ORDER_STATE_REJECTED':
                continue
            v2 = o2.get('venue') or {}
            i2, l2 = ts(v2.get('insertTime')), ts(v2.get('lastTransactTime'))
            if i2 is None or t_in is None:
                continue
            alive = i2 < t_in and (l2 is None or l2 >= t_in or o2.get('venue_state') in (
                'ORDER_STATE_OPEN', 'ORDER_STATE_PARTIALLY_FILLED'))
            if alive and px is not None and f(o2.get('price')) is not None and px + f(o2['price']) >= 1.0 - 1e-9:
                sc = True
        same_step = [p for p in st.get('placed') or [] if p[3] != oid]
        cause = None
        if rej:
            if sc:
                cause = 'SELF_CROSS'
            elif mg(lim_dec) is None or mg(lim_dec) <= 0:
                cause = 'AT_OR_THROUGH_AT_DECISION'
            elif mg(lim_aft) is not None and mg(lim_aft) <= 0:
                cause = 'BOOK_MOVED_SEEN'
            elif mg(lim_pub) is not None and mg(lim_pub) <= 0:
                cause = 'AUTH_BOOK_STALE'
            else:
                cause = 'UNOBSERVED_MOVE'
        # what the controller did next on this side, and the one-tick-back counterfactual
        nxt = None
        cf_fill = None
        cf_px = None if px is None else round(px - TICK, 2)
        t0 = float(st.get('t_in_window_s') or 0)
        for k in range(si + 1, len(steps[mk])):
            s2 = steps[mk][k]
            t2 = float(s2.get('t_in_window_s') or 0)
            pl = [p for p in s2.get('placed') or [] if p[0] == side]
            lim2 = side_limit(side, f(s2.get('bid')), f(s2.get('ask')))
            if cf_fill is None and cf_px is not None and lim2 is not None and lim2 <= cf_px + 1e-9 \
                    and t2 - t0 <= HOLD_S:
                cf_fill = (k, t2)
            if pl and nxt is None:
                nxt = (k, t2, pl[0])
            if (nxt is not None and cf_fill is not None) or t2 - t0 > HOLD_S + 60:
                break
        w = won.get(mk)
        sval = None if (w is None or cf_px is None) else ((1.0 if (side == 'UP') == w else 0.0) - cf_px)
        # +30/+60 s side-mid markout of the counterfactual fill
        mko = {}
        if cf_fill is not None:
            tf = cf_fill[1]
            for hz in (30, 60):
                mid = None
                for s2 in steps[mk]:
                    tt = float(s2.get('t_in_window_s') or 0)
                    if tt <= tf + hz and f(s2.get('bid')) is not None and f(s2.get('ask')) is not None:
                        um = (f(s2['bid']) + f(s2['ask'])) / 2
                        mid = um if side == 'UP' else 1 - um
                mko[hz] = None if mid is None else mid - cf_px
        cf0 = {}
        if px is not None:
            for hz in (30, 60):
                mid = None
                for s2 in steps[mk]:
                    tt = float(s2.get('t_in_window_s') or 0)
                    if tt <= t0 + hz and f(s2.get('bid')) is not None and f(s2.get('ask')) is not None:
                        um = (f(s2['bid']) + f(s2['ask'])) / 2
                        mid = um if side == 'UP' else 1 - um
                cf0[hz] = None if mid is None else mid - px
        nxt_fate = None
        if nxt is not None:
            o3 = orders.get(nxt[2][3])
            cf0 = {}
        if px is not None:
            for hz in (30, 60):
                mid = None
                for s2 in steps[mk]:
                    tt = float(s2.get('t_in_window_s') or 0)
                    if tt <= t0 + hz and f(s2.get('bid')) is not None and f(s2.get('ask')) is not None:
                        um = (f(s2['bid']) + f(s2['ask'])) / 2
                        mid = um if side == 'UP' else 1 - um
                cf0[hz] = None if mid is None else mid - px
        nxt_fate = None if o3 is None else (o3.get('venue_state'), f(o3.get('filled_qty')), f(o3.get('price')))
        imb = None
        recs.append(dict(
            market=mk, oid=oid, side=side, price=px, qty=f(o.get('qty')), rejected=rej, cause=cause,
            why=st.get('why'), action=st.get('action'), t=t0,
            latency_create=None if t_cr is None else t_cr - t_dec,
            insert_minus_create=None if (t_cr is None or t_in is None) else t_in - t_cr,
            book_age=f(pr.get('stream_age_s')), public_agrees=pr.get('public_agrees'),
            margin_dec=mg(lim_dec), margin_after=mg(lim_aft), margin_public=mg(lim_pub),
            after_age=f(dep.get('stream_age_s')), self_cross=sc, n_same_step=len(same_step),
            spread_ticks=None if (b_dec is None or a_dec is None) else round((a_dec - b_dec) / TICK),
            at_side_bid=None if px is None or side_bid(side, b_dec, a_dec) is None
            else round((px - side_bid(side, b_dec, a_dec)) / TICK),
            next=None if nxt is None else dict(dt=nxt[1] - t0, price=f(nxt[2][1]), fate=nxt_fate),
            cf_fill=cf_fill is not None, cf_dt=None if cf_fill is None else cf_fill[1] - t0,
            cf_settled=sval if cf_fill is not None else None, cf_m30=mko.get(30), cf_m60=mko.get(60),
            won_known=w is not None, imb=imb,
            pos_in_step=[pp[3] for pp in st.get('placed') or []].index(oid),
            n_cancel_in_step=len(st.get('cancelled') or []),
            cf_placed_ts=t_dec,
            filled=(f(o.get('filled_qty')) or 0) > 0,
            cf0_settled=None if (w is None or px is None) else ((1.0 if (side == 'UP') == w else 0.0) - px),
            cf0_m30=cf0.get(30), cf0_m60=cf0.get(60)))
    report(recs)
    if a.tsv:
        with open(a.tsv, 'w') as fh:
            ks = [k for k in recs[0] if k not in ('next',)] + ['next_dt', 'next_price', 'next_fate']
            fh.write('\t'.join(ks) + '\n')
            for r in recs:
                n = r.get('next') or {}
                fh.write('\t'.join(str(r.get(k)) for k in ks[:-3]) + '\t%s\t%s\t%s\n'
                         % (n.get('dt'), n.get('price'), n.get('fate')))
    return recs


def q(xs, p):
    xs = sorted(x for x in xs if x is not None)
    return None if not xs else xs[min(len(xs) - 1, int(p * len(xs)))]


def report(recs):
    po = [r for r in recs]
    rj = [r for r in po if r['rejected']]
    ok = [r for r in po if not r['rejected']]
    mks = {r['market'] for r in po}
    print('post-only orders joined to their STEP: %d in %d windows | REJECTED %d (%.1f%%)'
          % (len(po), len(mks), len(rj), 100.0 * len(rj) / max(1, len(po))))
    print()
    print('CAUSES (each rejected order once, first match wins)')
    c = collections.Counter(r['cause'] for r in rj)
    for k, v in c.most_common():
        print('  %-28s %4d  %5.1f%%' % (k, v, 100.0 * v / len(rj)))
    print()
    print('TIMING AND BOOK, rejected vs accepted (median / p90)')
    for k, lab in (('latency_create', 'decision -> venue createTime, s'),
                   ('insert_minus_create', 'createTime -> insertTime, s'),
                   ('book_age', 'auth book age at decision, s'),
                   ('after_age', 'post-step book age, s'),
                   ('margin_dec', 'ticks below our offer at decision'),
                   ('margin_after', 'ticks below our offer after the step'),
                   ('margin_public', 'ticks below our offer, public book'),
                   ('spread_ticks', 'spread at decision, ticks'),
                   ('at_side_bid', 'price minus our side bid at decision, ticks'),
                   ('t', 't in window, s')):
        print('  %-46s rejected %7s / %7s | accepted %7s / %7s'
              % (lab, fm(q([r[k] for r in rj], .5)), fm(q([r[k] for r in rj], .9)),
                 fm(q([r[k] for r in ok], .5)), fm(q([r[k] for r in ok], .9))))
    print()
    print('REJECTION RATE BY CONDITION')
    for name, fn in (
            ('public book disagrees with auth at decision', lambda r: r['public_agrees'] is False),
            ('public book agrees', lambda r: r['public_agrees'] is True),
            ('margin at decision = 1 tick (joining the bid, 1-tick spread)', lambda r: r['margin_dec'] == 1),
            ('margin at decision >= 2 ticks', lambda r: (r['margin_dec'] or 0) >= 2),
            ('placed at our side bid (join)', lambda r: r['at_side_bid'] == 0),
            ('placed below our side bid', lambda r: (r['at_side_bid'] if r['at_side_bid'] is not None else 0) < 0),
            ('t < 10 s (window open)', lambda r: r['t'] < 10),
            ('t >= 10 s', lambda r: r['t'] >= 10),
            ('book age > 1 s', lambda r: (r['book_age'] or 0) > 1),
            ('book age <= 1 s', lambda r: r['book_age'] is not None and r['book_age'] <= 1),
            ('two+ orders placed in the same step', lambda r: r['n_same_step'] >= 1),
            ('one order in the step', lambda r: r['n_same_step'] == 0)):
        s = [r for r in po if fn(r)]
        k = sum(1 for r in s if r['rejected'])
        print('  %-62s %4d of %4d = %5.1f%%' % (name, k, len(s), 100.0 * k / max(1, len(s))))
    print()
    print('LATENCY SOURCE: decision -> createTime by order position in the step and cancels before it')
    for name, fn in (('first order of the step, no cancel in the step', lambda r: r['pos_in_step'] == 0 and r['n_cancel_in_step'] == 0),
                     ('first order of the step, after >= 1 cancel', lambda r: r['pos_in_step'] == 0 and r['n_cancel_in_step'] > 0),
                     ('second+ order of the step, no cancel', lambda r: r['pos_in_step'] > 0 and r['n_cancel_in_step'] == 0),
                     ('second+ order of the step, after >= 1 cancel', lambda r: r['pos_in_step'] > 0 and r['n_cancel_in_step'] > 0)):
        s_ = [r for r in po if fn(r)]
        k = sum(1 for r in s_ if r['rejected'])
        print('  %-48s n %4d rejected %5.1f%% | latency median %s p90 %s'
              % (name, len(s_), 100.0 * k / max(1, len(s_)), fm(q([r['latency_create'] for r in s_], .5)),
                 fm(q([r['latency_create'] for r in s_], .9))))
    for lo_, hi_ in ((0, .5), (.5, 1), (1, 1.5), (1.5, 2), (2, 3), (3, 99)):
        s_ = [r for r in po if r['latency_create'] is not None and lo_ <= r['latency_create'] < hi_]
        k = sum(1 for r in s_ if r['rejected'])
        print('  latency %.1f-%.1f s: n %4d rejected %5.1f%%' % (lo_, min(hi_, 9.9), len(s_), 100.0 * k / max(1, len(s_))))
    print()
    print('BY STEP REASON (why)')
    w = collections.Counter(r['why'] for r in po)
    for k, n in w.most_common(12):
        kk = sum(1 for r in po if r['why'] == k and r['rejected'])
        print('  %-34s %4d of %4d = %5.1f%%' % (k, kk, n, 100.0 * kk / n))
    print()
    print('WHAT THE CONTROLLER DID NEXT ON THAT SIDE (rejected orders)')
    nx = collections.Counter()
    for r in rj:
        n = r['next']
        if n is None:
            nx['nothing more on that side this window'] += 1
        elif n['dt'] <= 6.5:
            fate = (n['fate'] or (None,))[0]
            nx['re-placed next step -> %s' % fate] += 1
        else:
            nx['re-placed later (> 6.5 s)'] += 1
    for k, v in nx.most_common():
        print('  %-50s %4d' % (k, v))
    rp = [r for r in rj if r['next'] and r['next']['price'] is not None and r['price'] is not None]
    if rp:
        d = [round((r['next']['price'] - r['price']) / TICK) for r in rp]
        print('  re-placed price minus rejected price, ticks: median %s, distribution %s'
              % (q(d, .5), dict(collections.Counter(d).most_common(8))))
    print()
    print('ECONOMICS (MODELED): rejected order re-sent ONE TICK BACK, held until the next same-side placement or 30 s')
    cf = [r for r in rj if r['cf_fill']]
    print('  would have filled (offer reached price-1 tick at a later STEP): %d of %d (%.0f%%)'
          % (len(cf), len(rj), 100.0 * len(cf) / max(1, len(rj))))
    for k, lab in (('cf_settled', 'settled (won - price) per contract'), ('cf_m30', '+30 s side-mid markout'),
                   ('cf_m60', '+60 s side-mid markout')):
        xs = [r[k] for r in cf if r[k] is not None]
        cc = ci(xs)
        print('  %-36s n %3d mean %+.4f  95%% CI %s' % (lab, len(xs), stt.mean(xs) if xs else float('nan'),
                                                        '[%+.4f, %+.4f]' % cc if cc else '-'))
        xq = [r[k] * (r['qty'] or 0) for r in cf if r[k] is not None]
        if k == 'cf_settled':
            print('  %-36s $%+.4f over %d windows (x qty)' % ('settled value, $', sum(xq), len({r['market'] for r in cf})))
    print()
    print('ECONOMICS (MODELED): rejected order ACCEPTED at its own price (lower latency); a join that the offer')
    print('reached is assumed filled at that price')
    for k, lab in (('cf0_settled', 'settled (won - price) per contract'), ('cf0_m30', '+30 s side-mid markout'),
                   ('cf0_m60', '+60 s side-mid markout')):
        xs = [r[k] for r in rj if r[k] is not None]
        cc = ci(xs)
        print('  %-36s n %3d mean %+.4f  95%% CI %s' % (lab, len(xs), stt.mean(xs) if xs else float('nan'),
                                                        '[%+.4f, %+.4f]' % cc if cc else '-'))
    print('  reference, ACCEPTED post-only orders that filled (venue): settled per contract')
    xs = [r['cf0_settled'] for r in ok if r['cf0_settled'] is not None and r.get('filled')]
    cc = ci(xs)
    print('  %-36s n %3d mean %+.4f  95%% CI %s' % ('accepted + filled', len(xs), stt.mean(xs) if xs else float('nan'),
                                                    '[%+.4f, %+.4f]' % cc if cc else '-'))
    print()
    print('TIME SPLIT (by window start, median split) of the two counterfactuals')
    ks = sorted({r['market'][-16:] for r in rj})
    cut = ks[len(ks) // 2] if ks else ''
    for name, fn in (('first half  (< %s)' % cut, lambda r: r['market'][-16:] < cut),
                     ('second half (>= %s)' % cut, lambda r: r['market'][-16:] >= cut)):
        h = [r for r in rj if fn(r)]
        a1 = [r['cf_settled'] for r in h if r['cf_fill'] and r['cf_settled'] is not None]
        a0 = [r['cf0_settled'] for r in h if r['cf0_settled'] is not None]
        m3 = [r['cf_m30'] for r in h if r['cf_fill'] and r['cf_m30'] is not None]
        print('  %-30s rejected %3d (%.1f%% of %d) | one-tick-back settled %+.4f %s n %d | +30s %+.4f | own price settled %+.4f %s'
              % (name, len(h), 100.0 * len(h) / max(1, len([r for r in po if fn(r)])), len([r for r in po if fn(r)]),
                 stt.mean(a1) if a1 else float('nan'), ('[%+.3f, %+.3f]' % ci(a1)) if ci(a1) else '', len(a1),
                 stt.mean(m3) if m3 else float('nan'), stt.mean(a0) if a0 else float('nan'),
                 ('[%+.3f, %+.3f]' % ci(a0)) if ci(a0) else ''))
    print()
    print('NOTE: causes use the logged snapshots only (decision book, post-step book, public book, venue timestamps);')
    print('      the venue does not report a reject reason. Economics assume a fill whenever the offer reaches the')
    print('      price (no queue), so they are an upper bound on fills, labelled MODELED.')


def fm(x):
    return '-' if x is None else ('%.3f' % x if isinstance(x, float) else str(x))


if __name__ == '__main__':
    main()
