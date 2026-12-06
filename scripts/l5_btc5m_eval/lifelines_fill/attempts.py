"""Canonical BTC5m ORDER-ATTEMPT table: every order the lane placed in every logged live window (read-only).

Population: all 155 windows with STEP rows in the evidence (131-window study + the 24 NAVD guard A/B windows);
`current_build` marks the 121 current-build windows (2026-12-04 1405z .. 2026-12-05 2355z) that every BTC5m
net-per-dollar figure uses. Sources (reused, not re-parsed):
  * STEP rows  reports/evidence/residual_paths_20261205/steps_131.csv.gz, navd_ab_20261205/frozen_eval/steps.csv.gz
               (built by scripts/l5_btc5m_opening_dataset.py; `placed` [side, px, qty, oid], `fills`
               [side, qty, px, oid], `cancelled` [oid], book at decision). SYNTHETIC_VENUE_FINAL rows carry the
               venue fills no STEP reported (oid + venue fill time).
  * per-order venue states (L5_BTC5M_SESSION_REPORT: REJECTED / CANCELED / FILLED, createTime, lastTransactTime,
               filled_qty, sent_post_only) from the three lane-log dumps that contain them (72 windows:
               12-05 0220z-0425z, 1455z-1655z, 2200z-2355z), loaded with live/campaign_monitor.load.
  * per-window venue counts (windows csv `post_ord_rejected_up/down`, from the same SESSION_REPORTs at dataset
               build time) for the 83 windows whose per-order report is not in the repo.
Outcome per attempt:
  FILL_FULL                 venue filled qty == order qty (a fill that raced a cancel request is a fill)
  FILL_PARTIAL_THEN_CANCEL  0 < filled < qty, policy-cancelled      (0 observed: no partial fill in the data)
  FILL_PARTIAL_AT_EXPIRY    0 < filled < qty, resting at the cutoff (0 observed)
  CANCEL_POLICY             cancelled by the controller (STEP `cancelled`) with no fill
  REJECT                    venue post-only rejection (never rested)
  EXPIRY_UNFILLED           still resting at the lane's end-of-window cancel-all (t = 270 s) with no fill
Unlabelled windows: an order with no fill and no STEP cancel is a REJECT or an EXPIRY; per side the venue's own
rejected count fixes how many are rejects, and the excess are the side's LATEST such orders (only a resting order
can reach the cutoff). `outcome_src` = VENUE | INFERRED; `validate_inference()` replays the rule on the labelled
windows against venue truth.
Times (decision clock, seconds after the placing STEP's t): fill = STEP that reported it (interval
(prev STEP, report STEP]); exact venue fill time where the per-order report exists (and for late fills);
cancel = the cancelling STEP's t; reject = venue lastTransactTime (else the median labelled latency); expiry =
270 s (venue cancel time where known). Covariates at placement: role (OPEN while flat / EXTEND / COMPLETE /
TAKER), side, price, distance to own touch in ticks (d>0 behind, 0 joins, <0 improves), crosses own ask,
queue ahead (own-touch displayed size when d == 0, 0 when d < 0, unknown when d > 0: only the top level is
logged), spread, time remaining, inventory imbalance (signed for the order's side), pair cost if this order
completes, number of inventory-growing fills so far (first leg included).
usage: python3 -I attempts.py [--out DIR]     (writes attempts.csv.gz, attempt_steps.csv.gz, reconciliation.json)
"""
import argparse, collections, csv, datetime as dt, gzip, json, os, pickle, sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
EV = os.path.join(ROOT, 'reports', 'evidence')
E131 = os.path.join(EV, 'residual_paths_20261205')
ENAV = os.path.join(EV, 'navd_ab_20261205', 'frozen_eval')
OUT = os.path.join(EV, 'btc5m_lifelines_20261206')
VENUE_LOGS = [os.path.join(EV, 'lockgrow_20261205', 'ab_campaign_lane_logs_1459z-1714z.jsonl.gz'),
              os.path.join(ENAV, 'session_reports_2200_2355.jsonl.gz'),
              os.path.join(EV, 'r1_20261205', 'l5_btc5m_live_r1_logs.jsonl.gz')]
TICK = 0.01
T_CUTOFF = 270.0          # the lane cancels every resting order at t >= 270 s
CURRENT_FROM = '2026-12-04-1405z'
SPLIT = '2026-12-05-1200z'    # out-of-time split: train < 12:00Z on 2026-12-05 <= test
REJECT_LATENCY_DEFAULT = 0.61  # median arrival latency on labelled orders (overwritten when venue data load)
OUTCOMES = ('FILL_FULL', 'FILL_PARTIAL_THEN_CANCEL', 'FILL_PARTIAL_AT_EXPIRY', 'CANCEL_POLICY', 'REJECT',
            'EXPIRY_UNFILLED')
f = lambda v: float(v) if v not in ('', None, 'None') else None


def wstart(slug):
    d, hm = slug[-16:-6], slug[-5:-1]
    return dt.datetime.fromisoformat(d + 'T' + hm[:2] + ':' + hm[2:] + ':00+00:00').timestamp()


def ts(x):
    if not x:
        return None
    x = str(x).rstrip('Z').replace('+00:00', '')
    if '.' in x:
        a, b = x.split('.', 1)
        x = a + '.' + b[:6]
    return dt.datetime.fromisoformat(x).replace(tzinfo=dt.timezone.utc).timestamp()


def own_book(bid, ask, side):
    if bid is None or ask is None:
        return None, None
    return (bid, ask) if side == 'UP' else (round(1 - ask, 4), round(1 - bid, 4))


def own_touch_size(r, side):
    """displayed size at the order side's own best bid (UP bid, or DOWN's bid = complement of the UP ask)."""
    return f(r['bid_shares']) if side == 'UP' else f(r['ask_shares'])


def book_state(r, side, px):
    """CLEARED / TOUCH / B1 / B2_4 / B5 / NOBOOK of our price against the STEP's own-side book (fillcal.py)."""
    b, a = own_book(f(r['bid']), f(r['ask']), side)
    if b is None:
        return 'NOBOOK'
    if b < px - 1e-9 or a <= px + 1e-9:
        return 'CLEARED'
    g = round((b - px) / TICK)
    return 'TOUCH' if g <= 0 else ('B1' if g == 1 else ('B2_4' if g <= 4 else 'B5'))


# ------------------------------------------------------------------ inputs
def load_steps():
    S = collections.defaultdict(list)
    for fn in (os.path.join(E131, 'steps_131.csv.gz'), os.path.join(ENAV, 'steps.csv.gz')):
        for r in csv.DictReader(gzip.open(fn, 'rt')):
            if f(r['t']) is None and r['why'] != 'SYNTHETIC_VENUE_FINAL':
                continue
            S[r['slug']].append(r)
    for k in S:
        S[k].sort(key=lambda r: (r['why'] == 'SYNTHETIC_VENUE_FINAL', f(r['step']) or 0))
    return S


def load_windows():
    W = {}
    for w in csv.DictReader(gzip.open(os.path.join(E131, 'windows_131.csv.gz'), 'rt')):
        W[w['id_slug']] = dict(w, src='S131')
    for w in csv.DictReader(open(os.path.join(ENAV, 'windows.csv'))):
        W[w['id_slug']] = dict(w, src='NAVD24')
    return W


def load_venue(files=None):
    sys.path.insert(0, os.path.join(HERE, '..', 'live'))
    import campaign_monitor as CM  # noqa: E402
    V = {}
    for _t, lab, j, _e in CM.load(files or VENUE_LOGS):
        if lab == 'L5_BTC5M_SESSION_REPORT':
            for o in j.get('orders') or []:
                V[o.get('venue_order_id')] = dict(o, market=j.get('market'))
    return V


def load_fills():
    F = pickle.load(gzip.open(os.path.join(E131, 'fills131.pkl.gz'), 'rb'))
    F += pickle.load(open(os.path.join(ENAV, 'fills.pkl'), 'rb'))
    return F


# ------------------------------------------------------------------ per window
def build_window(slug, rows, V, wmeta=None, reject_latency=REJECT_LATENCY_DEFAULT):
    """-> (attempts, at_risk_steps). rows: STEP dicts of one window (synthetic final row allowed)."""
    w0 = wstart(slug)
    real = [r for r in rows if r['why'] != 'SYNTHETIC_VENUE_FINAL']
    T = [f(r['t']) for r in real]
    placed, fills, canc = {}, collections.defaultdict(list), {}
    for k, r in enumerate(real):
        for x in json.loads(r['placed'] or '[]'):
            if len(x) >= 4:
                placed[x[3]] = (k, x, r)
        for s, q, p, oid in json.loads(r['fills'] or '[]'):
            fills[oid].append(dict(k=k, t=T[k], q=float(q), p=float(p), late=False))
        for c in json.loads(r['cancelled'] or '[]'):
            canc.setdefault(c[-1] if isinstance(c, list) else c, k)
    for r in rows:
        if r['why'] == 'SYNTHETIC_VENUE_FINAL':
            for s, q, p, oid in json.loads(r['fills'] or '[]'):
                fills[oid].append(dict(k=len(real), t=f(r['t']) or T_CUTOFF, q=float(q), p=float(p), late=True))
    labelled = any(o in V for o in placed)
    # extension fills so far (fill-level, as residual_paths: |imbalance| grew)
    ev = sorted(((fl['k'], fl['t'], oid, fl['q']) for oid, L in fills.items() for fl in L if oid in placed),
                key=lambda e: (e[0], e[1]))
    out = []
    for oid, (k, x, r) in sorted(placed.items(), key=lambda kv: (kv[1][0], kv[0])):
        side, px, qty = x[0], float(x[1]), float(x[2])
        t0 = T[k]
        bid, ask = f(r['bid']), f(r['ask'])
        ob, oa = own_book(bid, ask, side)
        qu, qd = f(r['q_up']) or 0.0, f(r['q_down']) or 0.0
        cu, cd = f(r['cost_up']) or 0.0, f(r['cost_down']) or 0.0
        q_own, q_oth = (qu, qd) if side == 'UP' else (qd, qu)
        c_oth = cd if side == 'UP' else cu
        flat = qu <= 1e-9 and qd <= 1e-9
        imb = q_own - q_oth                         # >0: this order adds to the heavy side
        cross = oa is not None and px >= oa - 1e-9
        taker = r['why'] == 'STRADDLE_COMPLETING_CROSS' and cross
        role = 'TAKER' if taker else ('OPEN' if flat else ('COMPLETE' if imb < -1e-9 else 'EXTEND'))
        d = None if ob is None else round((ob - px) / TICK)
        qa = None
        if d is not None:
            qa = 0.0 if d < 0 else (own_touch_size(r, side) if d == 0 else None)
        n_ext = 0
        inv = {'UP': 0.0, 'DOWN': 0.0}
        for kk, tt, o2, q2 in ev:
            if kk > k:
                break
            s2 = placed[o2][1][0]
            b = inv['UP'] - inv['DOWN']
            inv[s2] += q2
            n_ext += abs(inv['UP'] - inv['DOWN']) > abs(b) + 1e-9
        v = V.get(oid)
        FL = fills.get(oid, [])
        fq = round(sum(x_['q'] for x_ in FL), 6)
        rec = dict(slug=slug, oid=oid, k=k, t_place=t0, side=side, price=px, qty=qty, step_why=r['why'],
                   action=r['action'], role=role, taker=taker, flat=flat, crosses_own_ask=cross,
                   own_bid=ob, own_ask=oa, d_ticks=d, spread_ticks=None if ob is None else round((oa - ob) / TICK),
                   queue_ahead=qa, own_touch_size=own_touch_size(r, side), t_remaining=T_CUTOFF - t0,
                   imb_qty=imb, imb_usd=None, q_own=q_own, q_oth=q_oth,
                   pair_cost_if_filled=(c_oth / q_oth + px) if q_oth > 1e-9 else None,
                   avg_own=((cu if side == 'UP' else cd) / q_own) if q_own > 1e-9 else None,
                   n_ext_fills_before=n_ext, filled_qty=fq, fill_px=(sum(x_['q'] * x_['p'] for x_ in FL) / fq) if fq else None,
                   late_fill=any(x_['late'] for x_ in FL), labelled=labelled,
                   venue_state=(v or {}).get('venue_state'), cancel_step=canc.get(oid))
        rec['imb_usd'] = imb * px
        cancelled = oid in canc
        # ---- outcome + times
        vv = (v or {}).get('venue') or {}
        t_vlast = ts(vv.get('lastTransactTime'))
        t_vlast = None if t_vlast is None else t_vlast - w0 - t0
        t_vcreate = ts(vv.get('createTime'))
        rec['arrival_latency'] = None if t_vcreate is None else t_vcreate - w0 - t0
        if fq > 1e-9:
            if fq >= qty - 1e-9:
                o = 'FILL_FULL'
            else:
                o = 'FILL_PARTIAL_THEN_CANCEL' if cancelled else 'FILL_PARTIAL_AT_EXPIRY'
            first = min(FL, key=lambda x_: x_['t'])
            rep = first['t'] - t0
            prev = (T[first['k'] - 1] - t0) if (not first['late'] and first['k'] - 1 >= k) else (
                rep if first['late'] else 0.0)
            rec.update(outcome=o, outcome_src='VENUE' if v else 'STEP', t_event=rep, t_event_lo=max(0.0, prev),
                       t_event_venue=(t_vlast if (v and o == 'FILL_FULL' and v.get('venue_state') == 'ORDER_STATE_FILLED'
                                                   and len(FL) == 1) else (rep if first['late'] else None)),
                       fill_report_lag_steps=first['k'] - k)
        elif cancelled:
            tc = T[canc[oid]] - t0
            rec.update(outcome='CANCEL_POLICY', outcome_src='VENUE' if v else 'STEP', t_event=tc, t_event_lo=tc,
                       t_event_venue=t_vlast)
        elif v is not None:
            st = v.get('venue_state')
            if st == 'ORDER_STATE_REJECTED':
                tr = t_vlast if t_vlast is not None else reject_latency
                rec.update(outcome='REJECT', outcome_src='VENUE', t_event=tr, t_event_lo=tr, t_event_venue=t_vlast)
            else:   # CANCELED by the end-of-window cancel-all (no STEP cancel) -> resting at the cutoff
                te = t_vlast if t_vlast is not None else T_CUTOFF - t0
                rec.update(outcome='EXPIRY_UNFILLED', outcome_src='VENUE', t_event=te, t_event_lo=te,
                           t_event_venue=t_vlast)
        else:
            rec.update(outcome=None, outcome_src='INFERRED', t_event=None, t_event_lo=None, t_event_venue=None)
        out.append(rec)
    if not labelled or any(a['outcome'] is None for a in out):
        rej = None
        if wmeta is not None:
            rej = {s: int(wmeta.get('post_ord_rejected_' + s.lower()) or 0) for s in ('UP', 'DOWN')}
        infer_unlabelled(out, rej, reject_latency)
    return out, at_risk_steps(out, real)


def infer_unlabelled(att, rejected_by_side, reject_latency=REJECT_LATENCY_DEFAULT):
    """Orders with no fill and no STEP cancel: REJECT or EXPIRY. Per side, the venue's rejected count says how
    many rejects; the excess are the latest-placed such orders (still resting at the cutoff)."""
    for side in ('UP', 'DOWN'):
        U = sorted([a for a in att if a['side'] == side and a['outcome'] is None], key=lambda a: (a['k'], a['oid']))
        n_rej = len(U) if rejected_by_side is None else min(len(U), rejected_by_side.get(side, len(U)))
        for i, a in enumerate(U):
            if i < n_rej:
                a.update(outcome='REJECT', t_event=reject_latency, t_event_lo=reject_latency)
            else:
                te = T_CUTOFF - a['t_place']
                a.update(outcome='EXPIRY_UNFILLED', t_event=te, t_event_lo=te)
            a['outcome_src'] = 'INFERRED'


def at_risk_steps(att, real):
    """One row per (live maker attempt, later STEP while it can fill): the STEP's book state at our price and
    whether that STEP reported the fill. An attempt is at risk from the STEP after placement until its fill
    report, one STEP after its cancel (cancel/fill race), or the last STEP. Rejected and taker attempts excluded."""
    out = []
    for a in att:
        if a['outcome'] == 'REJECT' or a['taker']:
            continue
        k = a['k']
        if a['outcome'].startswith('FILL'):
            end = k + (a.get('fill_report_lag_steps') or 0)
            if a['late_fill']:
                end = len(real) - 1
        elif a['outcome'] == 'CANCEL_POLICY':
            end = min(a['cancel_step'] + 1, len(real) - 1)
        else:
            end = len(real) - 1
        for j in range(k + 1, end + 1):
            ev = int(a['outcome'].startswith('FILL') and not a['late_fill'] and j == end)
            out.append(dict(slug=a['slug'], oid=a['oid'], j=j, age=f(real[j]['t']) - a['t_place'],
                            t=f(real[j]['t']), state=book_state(real[j], a['side'], a['price']),
                            first=int(j == k + 1), role=a['role'], flat=int(a['flat']), event=ev))
    return out


# ------------------------------------------------------------------ all
def window_meta(slug, W):
    w = W.get(slug) or {}
    return dict(campaign=w.get('id_campaign'), src=('NAVD24' if w.get('src') == 'NAVD24' else
                                                    ('S97' if slug[-16:] >= CURRENT_FROM else 'OLD')),
                current_build=slug[-16:] >= CURRENT_FROM, split='test' if slug[-16:] >= SPLIT else 'train',
                up_won=None if w.get('out_up_won') not in ('True', 'False') else w.get('out_up_won') == 'True')


def build_all():
    S, W, V = load_steps(), load_windows(), load_venue()
    lat = sorted(x for x in (
        (ts((o.get('venue') or {}).get('lastTransactTime')) or 0) - (ts((o.get('venue') or {}).get('createTime')) or 0)
        for o in V.values() if o.get('venue_state') == 'ORDER_STATE_REJECTED') if x >= 0)
    A, R = [], []
    for slug in sorted(S):
        m = window_meta(slug, W)
        a, r = build_window(slug, S[slug], V, W.get(slug))
        for x in a:
            x.update(m)
            x['won'] = None if m['up_won'] is None else (x['side'] == 'UP') == m['up_won']
        for x in r:
            x.update(split=m['split'], current_build=m['current_build'])
        A += a
        R += r
    return A, R, V, W, S


def reconcile(A, F=None):
    """filled qty per window (attempts) == fills table (fills131 + NAVD fills.pkl, LATE rows included)."""
    F = load_fills() if F is None else F
    fa, ff = collections.Counter(), collections.Counter()
    for a in A:
        fa[a['slug']] += a['filled_qty']
    for x in F:
        ff[x['slug']] += x['q']
    bad = {s: (round(fa[s], 6), round(ff[s], 6)) for s in set(fa) | set(ff) if abs(fa[s] - ff[s]) > 1e-6}
    return dict(windows=len(set(fa) | set(ff)), mismatched=bad, ok=not bad,
                filled_qty_attempts=round(sum(fa.values()), 6), filled_qty_fills=round(sum(ff.values()), 6))


def validate_inference(A, W):
    """Re-run the unlabelled rule on the labelled windows (venue truth hidden) -> confusion counts."""
    by = collections.defaultdict(list)
    for a in A:
        if a['labelled']:
            by[a['slug']].append(a)
    conf = collections.Counter()
    for slug, att in by.items():
        cp = [dict(a) for a in att]
        for a in cp:
            if a['outcome'] in ('REJECT', 'EXPIRY_UNFILLED'):
                a['outcome'] = None
        w = W.get(slug) or {}
        infer_unlabelled(cp, {s: int(w.get('post_ord_rejected_' + s.lower()) or 0) for s in ('UP', 'DOWN')})
        for a, b in zip(att, cp):
            if a['outcome'] in ('REJECT', 'EXPIRY_UNFILLED'):
                conf[(a['outcome'], b['outcome'])] += 1
    return {'%s->%s' % k: v for k, v in sorted(conf.items())}


COLS = ['slug', 'campaign', 'src', 'current_build', 'split', 'oid', 'k', 't_place', 'side', 'price', 'qty',
        'step_why', 'action', 'role', 'taker', 'flat', 'crosses_own_ask', 'own_bid', 'own_ask', 'd_ticks',
        'spread_ticks', 'queue_ahead', 'own_touch_size', 't_remaining', 'imb_qty', 'imb_usd', 'q_own', 'q_oth',
        'avg_own', 'pair_cost_if_filled', 'n_ext_fills_before', 'outcome', 'outcome_src', 'labelled',
        'venue_state', 't_event', 't_event_lo', 't_event_venue', 'arrival_latency', 'filled_qty', 'fill_frac',
        'fill_px', 'late_fill', 'fill_report_lag_steps', 'won']


def write(A, R, outdir):
    os.makedirs(outdir, exist_ok=True)
    for a in A:
        a['fill_frac'] = round(a['filled_qty'] / a['qty'], 6) if a['qty'] else None
    with gzip.open(os.path.join(outdir, 'attempts.csv.gz'), 'wt', newline='') as fh:
        w = csv.DictWriter(fh, COLS, extrasaction='ignore')
        w.writeheader()
        for a in A:
            w.writerow({k: ('' if a.get(k) is None else a.get(k)) for k in COLS})
    rc = ['slug', 'oid', 'j', 't', 'age', 'state', 'first', 'role', 'flat', 'event', 'split', 'current_build']
    with gzip.open(os.path.join(outdir, 'attempt_steps.csv.gz'), 'wt', newline='') as fh:
        w = csv.DictWriter(fh, rc, extrasaction='ignore')
        w.writeheader()
        w.writerows(R)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=OUT)
    a = ap.parse_args()
    A, R, V, W, S = build_all()
    write(A, R, a.out)
    rc = reconcile(A)
    vi = validate_inference(A, W)
    cov = collections.Counter((x['src'], x['outcome'], x['outcome_src'] == 'INFERRED') for x in A)
    summ = dict(attempts=len(A), windows=len(set(x['slug'] for x in A)),
                windows_with_attempts_current=len(set(x['slug'] for x in A if x['current_build'])),
                labelled_windows=len(set(x['slug'] for x in A if x['labelled'])),
                outcomes={o: sum(1 for x in A if x['outcome'] == o) for o in OUTCOMES},
                outcomes_current={o: sum(1 for x in A if x['outcome'] == o and x['current_build']) for o in OUTCOMES},
                roles_current=dict(collections.Counter(x['role'] for x in A if x['current_build'])),
                by_src_outcome_inferred={'%s|%s|%s' % k: v for k, v in sorted(cov.items())},
                at_risk_steps=len(R), reconciliation=rc, inference_check_on_labelled=vi)
    json.dump(summ, open(os.path.join(a.out, 'reconciliation.json'), 'w'), indent=1, default=str)
    print(json.dumps(summ, indent=1, default=str))


if __name__ == '__main__':
    main()
