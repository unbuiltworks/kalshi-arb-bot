"""Pre-registered measurement for the BTC5m opening-offset MEASUREMENT PROBE
(reports/l5_btc5m_open_offset_measurement_probe_20261206.md, section 5). Read-only and offline: it reads lane log
dumps (any mix of get-logs dumps / JSONL / JSONL.gz, the loader of live/campaign_monitor.py) and touches nothing.
Needs L5_BTC5M_STEP for every probe window, L5_BTC5M_SESSION_REPORT for every probe window (per-order venue
states), and the settlement lines (MIDWINDOW_SETTLEMENT / PERSISTENT_WINDOW / SETTLEMENT_RECOVERY).

PER ORDER (every order the lane placed in a probe window; opening = placed on a STEP whose open_offset_arm.flat is
true): arm, side, price, depth below own bid at decision, qty; SUBMIT (window start + STEP t); ARRIVAL (venue
createTime / insertTime, latency from submit); REJECT (venue state REJECTED, post-only); FILL / PARTIAL (venue
filled qty vs qty; first STEP that reported a fill on the order); CANCEL (venue CANCELED, lastTransactTime).
PER WINDOW (every window of the block, no-fill windows included): time to the first opening fill and to both
sides held, opening outcome NONE / ONE / BOTH, matched and residual qty at the end, settlement P&L as the lane
reported it (label SETTLED; REALIZED only after the close reconciliation confirms cash, --cash-confirmed).
PER ARM: M1 opening fill rate per opening order that ARRIVED (and per order submitted), Wilson 95% CI; reject
rate; M2 completion | an opening fill; M3 net per window and per $ (labelled); M4 opening depth histogram, fills,
windows held, one- vs both-sided. F1 fidelity and F2 fill-model falsification as in the package. EV is NOT
assessed: 12 windows are mechanical and fill calibration only.
usage: python3 -I measure.py FILES... [--first 2026-12-06-2200] [--last 2026-12-06-2255] [--ticks 2]
       [--cash-confirmed] [--orders-csv out.csv] [--json out.json]
"""
import argparse, collections, csv, datetime as dt, json, math, os, sys
sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'live'))
import campaign_monitor as CM  # noqa: E402

TICK = 0.01


def f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def ts(x):
    if not x:
        return None
    x = str(x).rstrip('Z')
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


def slug_arm(slug):
    return 'T' if CM.win_index(slug[-5:]) % 2 == 1 else 'C'


def wilson(x, n, z=1.96):
    if not n:
        return (None, None)
    p = x / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (round(c - h, 4), round(c + h, 4))


def binom_cdf(x, n, p):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(x + 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='+')
    ap.add_argument('--first')
    ap.add_argument('--last')
    ap.add_argument('--ticks', type=int, default=2)
    ap.add_argument('--cash-confirmed', action='store_true')
    ap.add_argument('--orders-csv')
    ap.add_argument('--json')
    A = ap.parse_args()
    rows = CM.load(A.files)

    def keep(mk):
        k = mk[-16:-1]
        return mk.startswith('cpc-btc-updown-5m-') and (not A.first or k >= A.first) and (not A.last or k <= A.last)

    steps = collections.defaultdict(list)
    vorders, settled = {}, {}
    for t_, lab, j, _ in rows:
        mk = j.get('market') or ((j.get('behaviour_probe') or {}).get('market')) or ''
        if lab == 'L5_BTC5M_STEP' and keep(mk):
            steps[mk].append(j)
        elif lab == 'L5_BTC5M_SESSION_REPORT' and keep(mk):
            for o in j.get('orders') or []:
                vorders[o.get('venue_order_id')] = o
        elif lab in ('L5_BTC5M_MIDWINDOW_SETTLEMENT', 'L5_BTC5M_PERSISTENT_WINDOW'):
            for s_ in (j.get('settlement') or {}).get('settled') or []:
                settled.setdefault(s_.get('market'), f(s_.get('settlement_pnl')))
        elif lab == 'L5_BTC5M_SETTLEMENT_RECOVERY':
            for s_ in j.get('recovered') or []:
                settled.setdefault(s_.get('market'), f(s_.get('settlement_pnl')))
    label = 'REALIZED' if A.cash_confirmed else 'SETTLED'
    orders, W, fid = [], {}, collections.Counter()
    for mk in sorted(steps):
        arm_s = slug_arm(mk)
        w0 = wstart(mk)
        inv = {'UP': [0.0, 0.0], 'DOWN': [0.0, 0.0]}
        placed, first_fill_t = {}, {}
        t_first_open_fill = t_both = None
        open_ids = set()
        for st in sorted(steps[mk], key=lambda s: f(s.get('t_in_window_s')) or 0):
            t = f(st.get('t_in_window_s')) or 0.0
            for fl in st.get('fills') or ():
                side, q, px, oid = fl[0], f(fl[1]) or 0.0, f(fl[2]) or 0.0, fl[3]
                inv[side][0] += q
                inv[side][1] += q * px
                first_fill_t.setdefault(oid, t)
                if oid in open_ids and t_first_open_fill is None:
                    t_first_open_fill = t
                if t_both is None and inv['UP'][0] > 1e-9 and inv['DOWN'][0] > 1e-9:
                    t_both = t
            oa = st.get('open_offset_arm')
            if not isinstance(oa, dict):
                fid['step_without_arm_block'] += 1
                flat, arm = None, arm_s
            else:
                flat, arm = oa.get('flat') is True, oa.get('arm')
                if arm != arm_s:
                    fid['arm_differs_from_slug'] += 1
                if (not flat or arm == 'C') and oa.get('ticks_applied') not in (0, None):
                    fid['offset_applied_outside_T_flat'] += 1
            bid, ask = f(st.get('bid')), f(st.get('ask'))
            for p in st.get('placed') or ():
                side, px, q, oid = p[0], f(p[1]), f(p[2]), p[3]
                own = None if bid is None or ask is None else (bid if side == 'UP' else 1 - ask)
                depth = None if own is None or px is None else int(round((own - px) / TICK))
                rec = dict(market=mk, arm=arm_s, opening=bool(flat), side=side, price=px, qty=q, depth=depth,
                           oid=oid, t_submit=t)
                placed[oid] = rec
                if flat:
                    open_ids.add(oid)
                    want = A.ticks if arm_s == 'T' else 0
                    if depth is not None and depth != want:
                        fid['opening_depth_%s_expected_%d_got_%d' % (arm_s, want, depth)] += 1
        for oid, rec in placed.items():
            v = vorders.get(oid) or {}
            vv = v.get('venue') or {}
            st_ = v.get('venue_state')
            fq = f(v.get('filled_qty'))
            if fq is None:
                fq = sum(f(fl[1]) or 0.0 for s in steps[mk] for fl in (s.get('fills') or ()) if fl[3] == oid)
            t_cr, t_in, t_last = ts(vv.get('createTime')), ts(vv.get('insertTime')), ts(vv.get('lastTransactTime'))
            sub = w0 + rec['t_submit']
            rec.update(venue_state=st_, arrived=t_cr is not None or (st_ not in (None, 'ORDER_STATE_REJECTED')),
                       arrival_latency_s=None if t_cr is None else round(t_cr - sub, 3),
                       insert_latency_s=None if t_in is None else round(t_in - sub, 3),
                       rejected=st_ == 'ORDER_STATE_REJECTED', filled_qty=fq, filled=fq > 1e-9,
                       partial=bool(fq > 1e-9 and rec['qty'] and fq < rec['qty'] - 1e-9),
                       cancelled=st_ == 'ORDER_STATE_CANCELED',
                       t_end_s=None if t_last is None else round(t_last - w0, 3),
                       t_first_fill_s=first_fill_t.get(oid),
                       time_to_first_fill_s=(None if oid not in first_fill_t
                                             else round(first_fill_t[oid] - rec['t_submit'], 2)),
                       venue_report=bool(v))
            if not v:
                fid['order_without_session_report'] += 1
            orders.append(rec)
        oo = [placed[o] for o in open_ids]
        osides = {o['side'] for o in oo if o['filled']}
        m = min(inv['UP'][0], inv['DOWN'][0])
        W[mk] = dict(arm=arm_s, opening_orders=len(oo), opening_filled=sum(1 for o in oo if o['filled']),
                     opening='NONE' if not osides else ('BOTH' if len(osides) == 2 else 'ONE'),
                     t_first_opening_fill_s=t_first_open_fill, t_both_sides_s=t_both,
                     matched_qty=round(m, 4), residual_qty=round(abs(inv['UP'][0] - inv['DOWN'][0]), 4),
                     capital=round(inv['UP'][1] + inv['DOWN'][1], 6),
                     pnl=settled.get(mk, 0.0 if not (inv['UP'][0] or inv['DOWN'][0]) else None), label=label)
    out = dict(windows=W, fidelity=dict(fid), arms={}, label=label)
    print('== BTC5m opening-offset probe: %d windows, %d orders (%s P&L)' % (len(W), len(orders), label))
    for arm in ('T', 'C'):
        ws = {k: v for k, v in W.items() if v['arm'] == arm}
        oo = [o for o in orders if o['arm'] == arm and o['opening']]
        arr = [o for o in oo if o['arrived'] and not o['rejected']]
        nf = sum(1 for o in arr if o['filled'])
        held = [w for w in ws.values() if w['opening'] != 'NONE']
        pn = [w['pnl'] for w in ws.values() if w['pnl'] is not None]
        cp = sum(w['capital'] for w in ws.values())
        a = dict(windows=len(ws), opening_submitted=len(oo), opening_rejected=sum(1 for o in oo if o['rejected']),
                 opening_arrived=len(arr), opening_filled=nf, opening_partial=sum(1 for o in arr if o['partial']),
                 opening_cancelled_unfilled=sum(1 for o in arr if o['cancelled'] and not o['filled']),
                 fill_rate_per_arrived=(nf / len(arr)) if arr else None, fill_rate_ci95=wilson(nf, len(arr)),
                 fill_rate_per_submitted=(nf / len(oo)) if oo else None,
                 depth_ticks=dict(collections.Counter(o['depth'] for o in oo)),
                 median_time_to_first_fill_s=sorted(o['time_to_first_fill_s'] for o in arr if o['filled'])[nf // 2]
                 if nf else None,
                 windows_held=len(held), one_sided=sum(1 for w in held if w['opening'] == 'ONE'),
                 both_sided=sum(1 for w in held if w['opening'] == 'BOTH'),
                 cond_completion=(sum(1 for w in held if w['matched_qty'] > 0) / len(held)) if held else None,
                 net=round(sum(pn), 6) if pn else None, net_per_window=round(sum(pn) / len(pn), 6) if pn else None,
                 capital=round(cp, 6), net_per_usd=round(sum(pn) / cp, 6) if pn and cp > 0 else None,
                 windows_missing_pnl=sum(1 for w in ws.values() if w['pnl'] is None))
        out['arms'][arm] = a
        print('  arm %s: %s' % (arm, json.dumps(a, default=str)))
    t = out['arms']['T']
    out['F1'] = 'PASS' if not fid and W else ('FAIL: %s' % dict(fid) if fid else 'NO_WINDOWS')
    if t['opening_arrived']:
        p = binom_cdf(t['opening_filled'], t['opening_arrived'], 0.50)
        out['F2_p'] = p
        out['F2'] = 'DEEP_OPENING_FILL_MODEL_FALSIFIED' if p < 0.05 else 'CONSISTENT_NOT_PROVEN'
    else:
        out['F2'] = 'NO_T_ARM_OPENING_ORDERS'
    print('  F1 fidelity: %s | F2 deep-opening fill model: %s %s' % (out['F1'], out['F2'],
                                                                   '' if 'F2_p' not in out else '(p=%.4f)' % out['F2_p']))
    print('  EV: NOT ASSESSED. Twelve windows are mechanical and fill calibration only, not economic proof.')
    if A.orders_csv:
        with open(A.orders_csv, 'w', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=list(orders[0].keys()) if orders else ['market'])
            w.writeheader()
            for o in orders:
                w.writerow(o)
    if A.json:
        json.dump(dict(out, orders=orders), open(A.json, 'w'), indent=1, default=str)


if __name__ == '__main__':
    main()
