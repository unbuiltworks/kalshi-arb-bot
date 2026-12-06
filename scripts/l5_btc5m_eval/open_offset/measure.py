"""Pre-registered measurement for the BTC5m opening-offset MEASUREMENT PROBE
(reports/l5_btc5m_open_offset_measurement_probe_20261206.md, section 5). Read-only and offline: it reads log
dumps (the same merged {"timestamp", "message"} JSONL[.gz] that campaign_monitor.py writes with
--save-merged) and, optionally, campaign_monitor.py's --json output for settled P&L. It touches nothing.

Per arm (T = odd 5-minute window, opening legs 2 ticks below the bid; C = even, at the bid):
  M1 opening-leg fill rate: legs placed on a STEP whose `open_offset_arm.flat` is true, filled if any fill
     carries the leg's venue order id (Wilson 95% CI);
  M2 conditional completion: P(the window ends with matched qty > 0 | an opening leg filled);
  M3 net per $ and net per window, from the monitor's per-window P&L, with ITS label (SETTLED / REALIZED);
  M4 changed acquisition: opening-price depth below the own bid at placement, opening fills, windows held
     (any opening fill), one-sided vs both-sided openings.
Fidelity (F1): every STEP carries open_offset_arm with the slug's arm; every T-arm opening leg is exactly 2
ticks below its own bid (or not placed); every C-arm opening leg is at the bid; ticks_applied is 0 on every
in-position STEP and on every C-arm STEP.
Falsification (F2): the CLS predicts a T-arm opening fill rate of 0.51-0.54 (three fill models). If the T-arm
rate is so low that P(X <= x | n, 0.50) < 0.05, the deep-opening fill model is FALSIFIED.

--dry-run-from-slug infers the arm from slug parity and `flat` from the fills (no fill logged up to and
including the STEP), for logs from builds without the option; F1 is then not applicable.
usage: python3 -I measure.py MERGED.jsonl[.gz] [--monitor-json M.json] [--date 2026-12-06] [--first 2200z]
       [--last 2255z] [--dry-run-from-slug] [--json out.json]
"""
import argparse, collections, datetime as dt, gzip, json, math, sys
from decimal import Decimal as D

TICK = D('0.01')


def read(path):
    op = gzip.open if path.endswith('.gz') else open
    with op(path, 'rt') as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def wilson(x, n, z=1.96):
    if n == 0:
        return (None, None)
    p = x / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (c - h, c + h)


def binom_cdf(x, n, p):
    return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(x + 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('merged')
    ap.add_argument('--monitor-json')
    ap.add_argument('--date')
    ap.add_argument('--first')
    ap.add_argument('--last')
    ap.add_argument('--ticks', type=int, default=2)
    ap.add_argument('--dry-run-from-slug', action='store_true')
    ap.add_argument('--json')
    A = ap.parse_args()
    steps = collections.defaultdict(list)
    for r in read(A.merged):
        msg = r.get('message', '')
        if not msg.startswith('L5_BTC5M_STEP '):
            continue
        ts = dt.datetime.fromisoformat(r['timestamp'][:26].rstrip('Z') + '+00:00')
        body = json.loads(msg.split(' ', 1)[1])
        w0 = ts - dt.timedelta(seconds=float(body.get('t_in_window_s') or 0))
        w0 = w0.replace(second=0, microsecond=0)
        w0 = w0.replace(minute=w0.minute - w0.minute % 5) if (ts - w0).total_seconds() < 300 else w0
        slug = 'cpc-btc-updown-5m-' + w0.strftime('%Y-%m-%d-%H%Mz')
        steps[slug].append((ts, body))
    slugs = sorted(steps)
    if A.date:
        slugs = [s for s in slugs if s[18:28] == A.date]
    if A.first:
        slugs = [s for s in slugs if s[-5:] >= A.first]
    if A.last:
        slugs = [s for s in slugs if s[-5:] <= A.last]
    mon = json.load(open(A.monitor_json)) if A.monitor_json else {}
    W = {}
    fid = collections.Counter()
    for s in slugs:
        rows = sorted(steps[s], key=lambda x: x[0])
        hhmm = int(s[-5:-3]) * 60 + int(s[-3:-1])
        slug_arm = 'T' if (hhmm // 5) % 2 == 1 else 'C'
        filled = collections.defaultdict(D)
        inv = {'UP': D(0), 'DOWN': D(0)}
        legs = []
        seen_fill = False
        for ts, b in rows:
            for f in b.get('fills') or ():
                side, q, px, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
                filled[oid] += q
                inv[side] += q
                seen_fill = True
            oa = b.get('open_offset_arm')
            if A.dry_run_from_slug:
                arm, flat, applied = slug_arm, not seen_fill, None
            else:
                if not isinstance(oa, dict):
                    fid['step_without_arm_block'] += 1
                    continue
                arm, flat, applied = oa.get('arm'), oa.get('flat') is True, oa.get('ticks_applied')
                if arm != slug_arm:
                    fid['arm_differs_from_slug'] += 1
                if (not flat or arm == 'C') and applied not in (0, None):
                    fid['offset_applied_outside_T_flat'] += 1
            if not flat:
                continue
            bid, ask = b.get('bid'), b.get('ask')
            if bid is None or ask is None:
                continue
            bid, ask = D(str(bid)), D(str(ask))
            for p in b.get('placed') or ():
                side, px, q, oid = p[0], D(str(p[1])), D(str(p[2])), p[3]
                own = bid if side == 'UP' else 1 - ask
                depth = int(((own - px) / TICK).to_integral_value())
                legs.append(dict(side=side, px=px, q=q, oid=oid, depth=depth, t=b.get('t_in_window_s')))
                if not A.dry_run_from_slug:
                    want = A.ticks if arm == 'T' else 0
                    if depth != want:
                        fid['opening_leg_depth_%s_expected_%d_got_%d' % (arm, want, depth)] += 1
        for x in legs:
            x['filled_q'] = filled.get(x['oid'], D(0))
        of = [x for x in legs if x['filled_q'] > 0]
        sides = {x['side'] for x in of}
        m = mon.get(s) or {}
        W[s] = dict(arm=slug_arm, legs=len(legs), legs_filled=len(of),
                    depth=collections.Counter(x['depth'] for x in legs),
                    open_px=[str(x['px']) for x in of], held=bool(of),
                    opening='NONE' if not of else ('BOTH' if len(sides) == 2 else 'ONE'),
                    completed=bool(of) and min(inv.values()) > 0,
                    matched_q=str(min(inv.values())), resid_q=str(abs(inv['UP'] - inv['DOWN'])),
                    pnl=m.get('pnl'), capital=m.get('capital'), label=m.get('label'))
    out = dict(windows=W, fidelity=dict(fid), arms={})
    print('== BTC5m opening-offset probe measurement (%s): %d windows %s' % (
        'DRY RUN, arm from slug, flat from fills' if A.dry_run_from_slug else 'from open_offset_arm',
        len(W), (slugs[0][-5:] + '..' + slugs[-1][-5:]) if slugs else ''))
    for arm in ('T', 'C'):
        ws = [w for w in W.values() if w['arm'] == arm]
        n_l = sum(w['legs'] for w in ws)
        n_f = sum(w['legs_filled'] for w in ws)
        held = [w for w in ws if w['held']]
        pn = [D(str(w['pnl'])) for w in ws if w['pnl'] is not None]
        cp = [D(str(w['capital'])) for w in ws if w['capital'] is not None]
        labels = sorted({w['label'] for w in ws if w['label']})
        dep = collections.Counter()
        for w in ws:
            dep.update(w['depth'])
        a = dict(windows=len(ws), opening_legs=n_l, opening_legs_filled=n_f,
                 fill_rate=(n_f / n_l) if n_l else None, fill_rate_ci95=wilson(n_f, n_l),
                 windows_held=len(held), one_sided=sum(1 for w in ws if w['opening'] == 'ONE'),
                 both_sided=sum(1 for w in ws if w['opening'] == 'BOTH'),
                 cond_completion=(sum(1 for w in held if w['completed']) / len(held)) if held else None,
                 depth_ticks=dict(sorted(dep.items())),
                 mean_open_fill_px=(sum(D(p) for w in ws for p in w['open_px']) /
                                    max(1, sum(len(w['open_px']) for w in ws))) if n_f else None,
                 net=str(sum(pn)) if pn else None, net_per_window=str(sum(pn) / len(pn)) if pn else None,
                 capital=str(sum(cp)) if cp else None,
                 net_per_usd=str(sum(pn) / sum(cp)) if pn and cp and sum(cp) > 0 else None,
                 pnl_label=labels or None)
        out['arms'][arm] = a
        print('  arm %s: windows %d | M1 opening legs %d, filled %d, rate %s (Wilson 95%% %s) | M2 completion | held'
              ' %s | M4 held %d (one-sided %d, both %d), depth ticks %s, mean opening fill px %s | M3 net %s,'
              ' net/window %s, net/$ %s [%s]'
              % (arm, len(ws), n_l, n_f, None if a['fill_rate'] is None else round(a['fill_rate'], 3),
                 tuple(None if v is None else round(v, 3) for v in a['fill_rate_ci95']),
                 None if a['cond_completion'] is None else round(a['cond_completion'], 3), len(held),
                 a['one_sided'], a['both_sided'], a['depth_ticks'], a['mean_open_fill_px'], a['net'],
                 a['net_per_window'], a['net_per_usd'], ','.join(labels) or 'no P&L input'))
    t = out['arms']['T']
    if A.dry_run_from_slug:
        out['F1'] = 'NOT_APPLICABLE_DRY_RUN'
    else:
        out['F1'] = 'PASS' if not fid and W else ('FAIL: %s' % dict(fid) if fid else 'NO_WINDOWS')
    if t['opening_legs']:
        p = binom_cdf(t['opening_legs_filled'], t['opening_legs'], 0.50)
        out['F2_p_at_most_x_given_0_50'] = p
        out['F2'] = 'DEEP_OPENING_FILL_MODEL_FALSIFIED' if p < 0.05 else 'CONSISTENT_NOT_PROVEN'
    else:
        out['F2'] = 'NO_T_ARM_OPENING_LEGS'
    print('  F1 fidelity: %s' % out['F1'])
    print('  F2 deep-opening fill model: %s%s' % (out['F2'], '' if 'F2_p_at_most_x_given_0_50' not in out
                                                   else ' (P(X <= %d | n=%d, 0.50) = %.4f)'
                                                   % (t['opening_legs_filled'], t['opening_legs'],
                                                      out['F2_p_at_most_x_given_0_50'])))
    print('  EV: NOT ASSESSABLE at this N (pre-registered; section 6 of the package).')
    if A.json:
        json.dump(out, open(A.json, 'w'), indent=1, default=str)


if __name__ == '__main__':
    main()
