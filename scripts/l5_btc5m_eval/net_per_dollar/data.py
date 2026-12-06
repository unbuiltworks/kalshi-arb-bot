"""Current-build BTC5m live windows (fills + STEP books) for the net-per-dollar study.

Population: the 97 current-build windows of the 131-window study (2026-12-04 1405z .. 2026-12-05 1655z,
`reports/evidence/residual_paths_20261205/`) plus the 24 guard A/B windows (2026-12-05 2200z .. 2355z,
`reports/evidence/navd_ab_20261205/frozen_eval/`). Both fill tables were built by
`scripts/l5_btc5m_eval/residual_paths/load.py`; settled per-fill sums equal the venue totals
(-0.1580 and -0.0681). Read-only.
"""
import collections, csv, gzip, os, pickle

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
E131 = os.path.join(ROOT, 'reports', 'evidence', 'residual_paths_20261205')
ENAV = os.path.join(ROOT, 'reports', 'evidence', 'navd_ab_20261205', 'frozen_eval')
f = lambda v: float(v) if v not in ('', None, 'None') else None


def load():
    F = [x for x in pickle.load(gzip.open(os.path.join(E131, 'fills131.pkl.gz'), 'rb'))
         if x['slug'][-16:] >= '2026-12-04-1405z']
    G = pickle.load(open(os.path.join(ENAV, 'fills.pkl'), 'rb'))
    for x in F:
        x['src'] = 'S97'
    for x in G:
        x['src'] = 'NAVD24'
    FW = collections.defaultdict(list)
    for x in F + G:
        FW[x['slug']].append(x)
    for k in FW:
        FW[k].sort(key=lambda x: x['i'])
    STEPS = collections.defaultdict(list)
    for fn in (os.path.join(E131, 'steps_131.csv.gz'), os.path.join(ENAV, 'steps.csv.gz')):
        for r in csv.DictReader(gzip.open(fn, 'rt')):
            if r['slug'] not in FW or r['why'] == 'SYNTHETIC_VENUE_FINAL' or f(r['t']) is None:
                continue
            STEPS[r['slug']].append(r)
    for k in STEPS:
        STEPS[k].sort(key=lambda r: f(r['t']))
    WIN = sorted(FW)
    UPW = {s: (FW[s][0]['won'] if FW[s][0]['side'] == 'UP' else not FW[s][0]['won']) for s in WIN}
    return FW, STEPS, WIN, UPW


def load_all():
    """As load(), plus current-build windows that traded nothing (no fill): the opening plan's NONE outcome.
    -> FW, STEPS, WIN (all windows), UPW, SRC {slug: 'S97' | 'NAVD24'}"""
    FW, STEPS, WIN, UPW = load()
    SRC = {s: FW[s][0]['src'] for s in WIN}
    for fn, src in ((os.path.join(E131, 'windows_131.csv.gz'), 'S97'), (os.path.join(ENAV, 'windows.csv'), 'NAVD24')):
        op = gzip.open(fn, 'rt') if fn.endswith('.gz') else open(fn)
        for w in csv.DictReader(op):
            s = w['id_slug']
            if s in UPW or s[-16:] < '2026-12-04-1405z' or w['out_up_won'] not in ('True', 'False'):
                continue
            UPW[s] = w['out_up_won'] == 'True'
            SRC[s] = src
    stp = collections.defaultdict(list)
    for fn in (os.path.join(E131, 'steps_131.csv.gz'), os.path.join(ENAV, 'steps.csv.gz')):
        for r in csv.DictReader(gzip.open(fn, 'rt')):
            if r['slug'] in UPW and r['slug'] not in STEPS and r['why'] != 'SYNTHETIC_VENUE_FINAL' \
                    and f(r['t']) is not None:
                stp[r['slug']].append(r)
    for k, v in stp.items():
        STEPS[k] = sorted(v, key=lambda r: f(r['t']))
    WIN = sorted(UPW)
    return FW, STEPS, WIN, UPW, SRC
