"""BTC5m execution-cadence LATENCY AUDIT from existing live lane logs (read-only, offline; no venue call).

Per order, from L5_BTC5M_STEP (decision clock, placed / cancelled / fills ids, book age) joined by venue id to
L5_BTC5M_SESSION_REPORT.orders[] (venue createTime / insertTime / lastTransactTime, cancel_sent_at, state, filled):

  t_dec         window start + STEP t_in_window_s  (runner clock, read BEFORE gates(), poll and decide())
  step_dur      STEP payload utc - t_dec            (whole step: gates, poll reads, decide, cancels, places)
  submit_lat    venue createTime - t_dec            (decision -> order reaches the venue; includes the poll reads,
                                                     the 2 account reads per placement and the shared limiter)
  venue_ack     insertTime - createTime             (venue internal; our local ack receipt is NOT logged)
  cancel_pre    cancel_sent_at - t_dec              (executor `now` is taken at step start, so cancel_sent_at is the
                                                     step's clock, not the instant the DELETE left: see report)
  cancel_ack    venue lastTransactTime(CANCELED) - cancel_sent_at
  rest_to_fill  venue lastTransactTime(FILLED) - insertTime
  fill_seen     t_dec of the STEP whose `fills` first lists the order - venue fill time (detection lag)
  race          cancel requested AND filled_qty > 0; split by venue fill time vs cancel_sent_at
Also: STEP cadence (dt between consecutive STEPs of a window), auth-book stream age at decision, reject share by
order position in step, and signed-request load per step / window (estimated from logged actions; the limiter's
own counters are not logged).

usage: python3 -I latency_audit.py --json OUT.json [--sources LIST] [FILE ...]
"""
import argparse
import collections
import datetime as dt
import glob
import gzip
import hashlib
import json
import math
import os
import statistics as st
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
sys.path.insert(0, os.path.join(HERE, '..', 'live'))
import campaign_monitor as CM  # noqa: E402

EV = os.path.join(ROOT, 'reports', 'evidence')
COMMITTED = [os.path.join(EV, 'lockgrow_20261205', 'ab_campaign_lane_logs_1459z-1714z.jsonl.gz'),
             os.path.join(EV, 'navd_ab_20261205', 'frozen_eval', 'session_reports_2200_2355.jsonl.gz'),
             os.path.join(EV, 'navd_ab_20261205', 'navd_campaign_merged.jsonl.gz'),
             os.path.join(EV, 'r1_20261205', 'l5_btc5m_live_r1_logs.jsonl.gz')]
#: the 131-window study's raw log list (paths relative to the session scratch / tool-results directories)
SRC_LIST = os.path.join(EV, 'next_improvement_20261205', 'log_sources.txt')
#: ':'-separated base directories that hold the relative paths in SRC_LIST (session scratch / tool-results dirs)
LOG_BASES = [b for b in os.environ.get('L5_LOG_BASES', '').split(':') if b]


def ts(x):
    if not x:
        return None
    x = str(x).rstrip('Z').replace('+00:00', '')
    if '.' in x:
        a, b = x.split('.', 1)
        x = a + '.' + b[:6]
    try:
        return dt.datetime.fromisoformat(x).replace(tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return None


def wstart(slug):
    d, hm = slug[-16:-6], slug[-5:-1]
    return dt.datetime.fromisoformat(d + 'T' + hm[:2] + ':' + hm[2:] + ':00+00:00').timestamp()


def fl(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def q(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p
    lo, hi = int(math.floor(k)), int(math.ceil(k))
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 4)


def dist(xs):
    xs = [x for x in xs if x is not None]
    return dict(n=len(xs), p10=q(xs, .1), p50=q(xs, .5), p90=q(xs, .9), p99=q(xs, .99),
                mean=round(st.mean(xs), 4) if xs else None, max=round(max(xs), 4) if xs else None)


def resolve_sources(extra):
    files = list(COMMITTED)
    if LOG_BASES and os.path.exists(SRC_LIST):
        for l in open(SRC_LIST):
            l = l.strip()
            if not l:
                continue
            for base in LOG_BASES:
                p = os.path.join(base, l)
                if os.path.exists(p):
                    files.append(p)
                    break
    files += extra
    return [f for f in files if os.path.exists(f)]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('files', nargs='*')
    ap.add_argument('--json', required=True)
    a = ap.parse_args(argv)
    files = resolve_sources(a.files)
    rows = CM.load(files)
    steps = collections.defaultdict(list)
    orders = {}
    for t_, lab, j, _ in rows:
        mk = j.get('market') or ''
        if not mk.startswith('cpc-btc-updown-5m-'):
            continue
        if lab == 'L5_BTC5M_STEP' and j.get('t_in_window_s') is not None:
            steps[mk].append(j)
        elif lab == 'L5_BTC5M_SESSION_REPORT':
            for o in j.get('orders') or []:
                if o.get('venue_order_id'):
                    orders[o['venue_order_id']] = dict(o, market=mk)
    # dedupe steps per window by t_in_window_s
    for mk in steps:
        u = {}
        for s in steps[mk]:
            u.setdefault(round(float(s['t_in_window_s']), 2), s)
        steps[mk] = [u[k] for k in sorted(u)]

    out = dict(label='LOGGED live lane facts (venue timestamps + runner clock); no P&L', sources=[
        dict(file=os.path.relpath(f, ROOT) if f.startswith(ROOT) else os.path.basename(f),
             sha256=hashlib.sha256(open(f, 'rb').read()).hexdigest()[:16]) for f in files])
    out['windows_with_steps'] = len(steps)
    out['windows_with_order_reports'] = len({o['market'] for o in orders.values()})

    # ---------------------------------------------------------------- STEP cadence, duration, book age
    gaps, durs, age_pr, age_dad, n_steps = [], [], [], [], 0
    first_t = []
    placed_at, cancelled_at, fill_seen_at = {}, {}, {}
    per_step_load = []
    for mk, ss in steps.items():
        ws = wstart(mk)
        prev = None
        open_ids = set()
        if ss:
            first_t.append(float(ss[0]['t_in_window_s']))
        for k, s in enumerate(ss):
            n_steps += 1
            t = float(s['t_in_window_s'])
            if prev is not None and t - prev < 20:
                gaps.append(t - prev)
            prev = t
            u = ts(s.get('utc'))
            if u is not None:
                durs.append(u - (ws + t))
            age_pr.append(fl((s.get('pricing') or {}).get('stream_age_s')))
            age_dad.append(fl((s.get('depth_at_decision') or {}).get('stream_age_s')))
            pl = s.get('placed') or []
            cn = s.get('cancelled') or []
            # signed requests this step (lower bound): one exact read per own open order (poll), DELETE + read per
            # cancel, open_orders + positions + POST per placement (the executor's account_exposure() per place)
            refused_places = sum(1 for r in (s.get('refused') or []) if r not in ('CANCEL_PENDING',))
            per_step_load.append(dict(mk=mk, t=t, poll=len(open_ids), cancels=len(cn), places=len(pl),
                                      req=len(open_ids) + 2 * len(cn) + 3 * len(pl)))
            for p in pl:
                placed_at.setdefault(p[3], (mk, k, len(pl), pl.index(p)))
                open_ids.add(p[3])
            for c in cn:
                cancelled_at.setdefault(c, (mk, k))
            for f_ in s.get('fills') or []:
                fill_seen_at.setdefault(f_[3], (mk, k))
            # orders that became terminal leave the open set when the venue report says so; approximate: a fill or a
            # cancel reported at this step closes it
            for f_ in s.get('fills') or []:
                open_ids.discard(f_[3])
            for c in cn:
                open_ids.discard(c)
            # rejects: known only from the session report; dropped below
            for oid in list(open_ids):
                o = orders.get(oid)
                if o is not None and o.get('venue_state') == 'ORDER_STATE_REJECTED':
                    open_ids.discard(oid)
    out['step_cadence_s'] = dist(gaps)
    out['step_duration_s'] = dist(durs)
    out['first_step_t_s'] = dist(first_t)
    out['auth_book_stream_age_at_decision_s'] = dist(age_pr)
    out['depth_at_decision_stream_age_s'] = dist(age_dad)
    out['n_steps'] = n_steps
    out['signed_requests_per_step_lower_bound'] = dist([x['req'] for x in per_step_load])
    by_w = collections.defaultdict(int)
    for x in per_step_load:
        by_w[x['mk']] += x['req']
    out['signed_requests_per_window_lower_bound'] = dist(list(by_w.values()))
    out['limiter'] = dict(rps=1.5, burst=4, tokens_per_5p5s_step=8.25,
                          note='PMUS_RPS/PMUS_BURST defaults of src/l5_pmus_transport.shared_limiter; the process '
                               'shares it with preflight, settlement, fee and account reads. Venue limit (docs): 25 '
                               'req/s per source IP + Cloudflare location, shared with other services on that IP.')
    busy = [x for x in per_step_load if x['places'] > 0]
    out['signed_requests_per_step_with_placement'] = dist([x['req'] for x in busy])
    out['share_steps_over_burst4'] = round(sum(x['req'] > 4 for x in per_step_load) / max(1, len(per_step_load)), 4)
    out['share_steps_over_8p25'] = round(sum(x['req'] > 8.25 for x in per_step_load) / max(1, len(per_step_load)),
                                         4)

    # ---------------------------------------------------------------- per order
    recs = []
    for oid, o in orders.items():
        if oid not in placed_at:
            continue
        mk, k, n_in, pos = placed_at[oid]
        s = steps[mk][k]
        ws = wstart(mk)
        t_dec = ws + float(s['t_in_window_s'])
        v = o.get('venue') or {}
        cr, ins, last = ts(v.get('createTime')), ts(v.get('insertTime')), ts(v.get('lastTransactTime'))
        vs = o.get('venue_state') or ''
        csa = ts(o.get('cancel_sent_at'))
        filled = fl(o.get('filled_qty')) or 0.0
        r = dict(oid=oid, mk=mk, t=float(s['t_in_window_s']), pos=pos, n_in_step=n_in,
                 post_only=o.get('sent_post_only') is True, side=o.get('side'), state=vs,
                 submit_lat=None if cr is None else cr - t_dec,
                 venue_ack=None if (cr is None or ins is None) else ins - cr,
                 rejected=vs == 'ORDER_STATE_REJECTED', filled=filled > 0,
                 cancel_req=bool(o.get('cancel_requested')) or csa is not None)
        if csa is not None:
            # the step that cancelled it (STEP clock) vs cancel_sent_at
            ck = cancelled_at.get(oid)
            if ck is not None:
                r['cancel_pre'] = csa - (wstart(ck[0]) + float(steps[ck[0]][ck[1]]['t_in_window_s']))
            if vs == 'ORDER_STATE_CANCELED' and last is not None:
                # a re-sent cancel (CANCEL_RESEND_S) overwrites cancel_sent_at after the venue already cancelled:
                # negative values are that artefact, not latency, and are counted separately
                if last - csa >= 0:
                    r['cancel_ack'] = last - csa
                else:
                    r['cancel_resend_artefact'] = True
            if filled > 0 and last is not None:
                r['race_fill_minus_cancel'] = last - csa
        if filled > 0 and last is not None and ins is not None:
            r['rest_to_fill'] = last - ins
            r['fill_t_in_window'] = last - ws
            fs = fill_seen_at.get(oid)
            if fs is not None:
                r['fill_seen_lag'] = (wstart(fs[0]) + float(steps[fs[0]][fs[1]]['t_in_window_s'])) - last
            # position of the fill inside the decision interval: seconds since the last STEP decision before it
            tt = [float(x['t_in_window_s']) for x in steps[mk]]
            prev = [x for x in tt if x <= last - ws]
            nxt = [x for x in tt if x > last - ws]
            if prev:
                r['fill_since_prev_step'] = (last - ws) - prev[-1]
            if nxt:
                r['fill_to_next_step'] = nxt[0] - (last - ws)
        if r['rejected'] and last is not None:
            r['reject_after_dec'] = last - t_dec
        recs.append(r)
    po = [r for r in recs if r['post_only']]
    out['orders_joined'] = len(recs)
    out['post_only_orders'] = len(po)
    out['submit_latency_s'] = dict(
        all=dist([r['submit_lat'] for r in recs]),
        first_in_step=dist([r['submit_lat'] for r in recs if r['pos'] == 0]),
        second_plus=dist([r['submit_lat'] for r in recs if r['pos'] >= 1]),
        accepted=dist([r['submit_lat'] for r in po if not r['rejected']]),
        rejected=dist([r['submit_lat'] for r in po if r['rejected']]))
    out['venue_insert_minus_create_s'] = dist([r['venue_ack'] for r in recs])
    out['reject_share'] = dict(
        all=round(sum(r['rejected'] for r in po) / max(1, len(po)), 4),
        first_in_step=round(sum(r['rejected'] for r in po if r['pos'] == 0) /
                            max(1, sum(1 for r in po if r['pos'] == 0)), 4),
        second_plus=round(sum(r['rejected'] for r in po if r['pos'] >= 1) /
                          max(1, sum(1 for r in po if r['pos'] >= 1)), 4))
    bins = [(0, .5), (.5, 1), (1, 1.5), (1.5, 2), (2, 3), (3, 99)]
    out['reject_share_by_submit_latency'] = {
        '%.1f-%.1f' % b: dict(n=len(x), rej=round(sum(r['rejected'] for r in x) / max(1, len(x)), 4))
        for b in bins for x in [[r for r in po if r['submit_lat'] is not None and b[0] <= r['submit_lat'] < b[1]]]}
    cr_ = [r for r in recs if r['cancel_req']]
    out['cancel'] = dict(
        requested=len(cr_),
        step_clock_to_cancel_sent_at_s=dist([r.get('cancel_pre') for r in cr_]),
        cancel_sent_at_to_venue_cancel_s=dist([r.get('cancel_ack') for r in cr_]),
        resend_artefacts_excluded=sum(1 for r in cr_ if r.get('cancel_resend_artefact')),
        filled_despite_cancel=sum(r['filled'] for r in cr_),
        fill_before_cancel_sent=sum(1 for r in cr_ if r['filled'] and r.get('race_fill_minus_cancel') is not None
                                    and r['race_fill_minus_cancel'] < 0),
        fill_after_cancel_sent=sum(1 for r in cr_ if r['filled'] and r.get('race_fill_minus_cancel') is not None
                                   and r['race_fill_minus_cancel'] >= 0),
        race_fill_minus_cancel_s=dist([r.get('race_fill_minus_cancel') for r in cr_ if r['filled']]))
    fr = [r for r in recs if r['filled'] and r.get('rest_to_fill') is not None]
    out['fill'] = dict(
        filled_orders=len(fr),
        rest_to_fill_s=dist([r['rest_to_fill'] for r in fr]),
        rest_to_fill_le_1s_share=round(sum(r['rest_to_fill'] <= 1.0 for r in fr) / max(1, len(fr)), 4),
        fill_seen_lag_s=dist([r.get('fill_seen_lag') for r in fr]),
        fill_since_prev_step_s=dist([r.get('fill_since_prev_step') for r in fr]),
        fill_to_next_step_s=dist([r.get('fill_to_next_step') for r in fr]))
    out['reject_after_decision_s'] = dist([r.get('reject_after_dec') for r in po if r['rejected']])
    # role / distance at placement from the committed lifelines attempt table (same 2,682 orders)
    att = os.path.join(EV, 'btc5m_lifelines_20261206', 'attempts.csv.gz')
    if os.path.exists(att):
        import csv
        A = {x['oid']: x for x in csv.DictReader(gzip.open(att, 'rt'))}
        by = collections.defaultdict(list)
        for r in fr:
            x = A.get(r['oid'])
            if x is None:
                continue
            d = fl(x.get('d_ticks'))
            pos_ = 'join' if d == 0 else ('improve' if d is not None and d < 0 else 'behind')
            by['%s/%s' % (x.get('role'), pos_)].append(r['rest_to_fill'])
        out['fill']['rest_to_fill_by_role_s'] = {k: dict(dist(v), le_0p25=round(sum(y <= .25 for y in v) / len(v), 3),
                                                         le_1=round(sum(y <= 1 for y in v) / len(v), 3))
                                                 for k, v in sorted(by.items()) if len(v) >= 5}
        out['fill']['rest_to_fill_share_le'] = {str(th): round(sum(r['rest_to_fill'] <= th for r in fr) / len(fr), 4)
                                                for th in (0.1, 0.25, 0.5, 1.0, 2.0, 5.5)}
    json.dump(dict(out, per_order=recs), open(a.json, 'w'), indent=1, default=str)
    txt = {k: v for k, v in out.items() if k != 'sources'}
    print(json.dumps(txt, indent=1, default=str))
    print('sources: %d files' % len(files))


if __name__ == '__main__':
    main()
