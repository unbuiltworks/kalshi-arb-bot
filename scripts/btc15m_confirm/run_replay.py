"""Task 3: replay the existing controller on every BTC15m window of the recorder tape (and, for the same-harness
comparison, on every current-build BTC5m live window's step-log books), three configurations x fill models.
usage: python3 run_replay.py TAPE_DIR OUTCOMES_JSON STEPS_CSV_GZ WINDOWS_CSV OUT_DIR
writes OUT_DIR/windows_<market>_<config>_<model>.csv and OUT_DIR/fills_<...>.csv.gz"""
import sys, os, json, gzip, csv, datetime as dt, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E



def w0_of(slug):
    return dt.datetime.strptime(slug[-16:], '%Y-%m-%d-%H%Mz').replace(tzinfo=dt.timezone.utc).timestamp()


def load_15m(tape, outcomes):
    OUT = json.load(open(outcomes))
    ev = collections.defaultdict(list)
    for line in gzip.open(os.path.join(tape, 'ladder.jsonl.gz'), 'rt'):
        r = json.loads(line); s = r['slug']
        bk = None
        if r.get('status') in ('OK', 'STALE') and r['bid'] is not None and r['ask'] is not None and r['bids'] and r['asks']:
            bk = {'bid': float(r['bid']), 'ask': float(r['ask']),
                  'bids': [(float(p), float(q)) for p, q in r['bids']], 'asks': [(float(p), float(q)) for p, q in r['asks']]}
            if not (0 < bk['bid'] < bk['ask'] < 1): bk = None
        ev[s].append(('L', r['t'] - w0_of(s), bk))
    for line in gzip.open(os.path.join(tape, 'trades.jsonl.gz'), 'rt'):
        r = json.loads(line); s = r['slug']
        ev[s].append(('T', r['t'] - w0_of(s), float(r['px']), float(r['qty']), r['dir']))
    W = {}
    for s, e in ev.items():
        o = OUT.get(s) or {}
        if o.get('up_won') is None or o.get('source') != 'SHADOW_VENUE_RESOLUTION': continue
        e.sort(key=lambda x: (x[1], 0 if x[0] == 'L' else 1))
        if not any(x[0] == 'L' and x[1] < 60 for x in e) or not any(x[0] == 'L' and x[1] > 840 for x in e): continue
        W[s] = (e, o['up_won'], None)
    return W


def load_5m(steps_csv, windows_csv):
    up = {}
    for r in csv.DictReader(open(windows_csv)):
        if r['out_up_won'] in ('True', 'False'): up[r['id_slug']] = r['out_up_won'] == 'True'
    st = collections.defaultdict(list)
    for r in csv.DictReader(gzip.open(steps_csv, 'rt')):
        if r['utc'] < '2026-12-04T14:05' or r['armed'] != 'True': continue
        bk = None
        try:
            b, a = float(r['bid']), float(r['ask'])
            if 0 < b < a < 1:
                bk = {'bid': b, 'ask': a, 'bids': [(b, float(r['bid_shares'] or 0))], 'asks': [(a, float(r['ask_shares'] or 0))]}
        except ValueError:
            pass
        st[r['slug']].append((float(r['t']), bk))
    W = {}
    for s, v in st.items():
        if s not in up: continue
        v.sort(key=lambda x: x[0])
        W[s] = ([('L', t - 0.01, bk) for t, bk in v], up[s], [t for t, _ in v])
    return W


def run(market, W, window_s, models, out):
    for cfg in E.CONFIGS:
        P, C = E.params_for(cfg, window_s)
        for model in models:
            camp = E.Campaign(); rows = []; fl = []
            for s in sorted(W, key=w0_of):
                e, up, steps = W[s]
                camp.start_window(w0_of(s))
                r = E.run_window(e, P, C, model, window_s, up, camp, step_times=steps)
                rows.append({'slug': s, **{k: v for k, v in r.items() if k not in ('fills', 'why', 'refused')},
                             'why': json.dumps(r['why'], sort_keys=True), 'refused': json.dumps(r['refused'], sort_keys=True)})
                for f in r['fills']: fl.append({'slug': s, **f})
            tag = '%s_%s_%s' % (market, cfg, model)
            with open(os.path.join(out, 'windows_%s.csv' % tag), 'w', newline='') as f:
                w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
            with gzip.open(os.path.join(out, 'fills_%s.csv.gz' % tag), 'wt', newline='') as f:
                if fl:
                    w = csv.DictWriter(f, fieldnames=list(fl[0])); w.writeheader(); w.writerows(fl)
            n = len(rows); S = sum(x['settled'] for x in rows); K = sum(x['capital'] for x in rows)
            print('%-5s %-20s %-7s n %3d settled/w %+.4f capital/w %.3f per$ %+.2f%% fills %d' % (
                market, cfg, model, n, S / n, K / n, 100 * S / K if K else 0, len(fl)), flush=True)


if __name__ == '__main__':
    tape, outcomes, steps_csv, windows_csv, out = sys.argv[1:6]
    os.makedirs(out, exist_ok=True)
    W15 = load_15m(tape, outcomes); print('BTC15m windows', len(W15), flush=True)
    run('15m', W15, 900.0, ('BACK', 'FRONT', 'THROUGH'), out)
    W5 = load_5m(steps_csv, windows_csv); print('BTC5m windows', len(W5), flush=True)
    run('5m', W5, 300.0, ('THROUGH',), out)
