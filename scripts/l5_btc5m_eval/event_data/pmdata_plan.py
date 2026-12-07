"""Catalog-only planning for PMData re-acquisition and new btc5m_hist / sports_other downloads. No counted request.

Inputs: the free public catalog https://public-data.pmdata.dev/v1/polymarket_us/markets.parquet (no key, not counted;
pass a local copy with --catalog), the historical download ledger. Outputs (into --out):
  reacq_original80.json     the 40 market-days (80 files) of the first PMData set (ledger rows 1-81, commit d64a13353)
  reacq_all_lost.json       every market-day with any status-200 ledger row (all raw files were lost)
  btc5m_hist_candidates.json  80 new BTC5m market-days (= 160 counted downloads), stratified, outcome-blind
  catalog_coverage.json     sports / other-crypto coverage in the currently free window
"""
import argparse
import collections
import datetime as dt
import json
import os
import random

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
LEDGER = os.path.join(ROOT, 'reports', 'evidence', 'pmdata_20261206', 'download_ledger.jsonl')
API = 'https://api.pmdata.dev/v1/polymarket_us'
BTC5M_FIRST_FULL = '2026-11-08'   # coverage before Nov 8 is incomplete (catalog: <=102 BTC5m markets/day before Nov 7)
# Volatility PROXY (the catalog has no prices): BTC intraday realized-vol regime by UTC hour. Label only; the
# realized vol of each window is computed from the tape after download.
VOL_PROXY = {**{h: 'low' for h in (0, 1, 2, 3, 4, 5, 6, 22, 23)},
             **{h: 'mid' for h in (7, 8, 9, 10, 11, 12, 19, 20, 21)},
             **{h: 'high' for h in (13, 14, 15, 16, 17, 18)}}


def entry(slug, date):
    return dict(market_slug=slug, date=date, l2='%s/l2/%s/%s.parquet' % (API, date.replace('-', '/'), slug),
                trades='%s/trades/%s/%s.parquet' % (API, date.replace('-', '/'), slug))


def ledger_rows(path=LEDGER):
    with open(path) as fh:
        return [json.loads(x) for x in fh if x.strip()]


def reacq(rows, upto=None):
    seen, out = set(), []
    for r in rows[:upto]:
        if r.get('status') == 200 and (r['date'], r['slug']) not in seen:
            seen.add((r['date'], r['slug']))
            out.append(entry(r['slug'], r['date']))
    return out


def free_cutoff(today):
    return (today - dt.timedelta(days=21)).strftime('%Y-%m-%d')   # dates strictly before this are free


def btc5m_candidates(cat, rows, today, n_windows=80, seed=20261207):
    cut = free_cutoff(today)
    b = cat[cat.market_slug.str.startswith('cpc-btc-updown-5m-')].copy()
    b['date'] = b.market_slug.str.slice(18, 28)
    # market_start is the LISTING time (~12 h earlier); the 5-minute window starts at the slug time
    b['wstart'] = pd.to_datetime(b.market_slug.str.slice(18, 34), format='%Y-%m-%d-%H%Mz', utc=True, errors='coerce')
    b = b[b.wstart.notna()]
    b['hour'] = b.wstart.dt.hour
    b['weekday'] = b.wstart.dt.strftime('%a')
    close_lag = (b.market_end - b.wstart).dt.total_seconds()
    # settlement verifiable: the market closed ~300 s after the window start (normal 5m resolution, not voided or
    # extended) and the catalog's per-day record span covers the window's day
    b['settle_ok'] = close_lag.between(300, 360) & (b.record_end.dt.normalize() >= b.wstart.dt.normalize()) \
        & (b.record_start.dt.normalize() <= b.wstart.dt.normalize())
    used = {(r['date'], r['slug']) for r in rows}                 # any ledger row (200/401/410): not a new window
    pool = b[(b.date >= BTC5M_FIRST_FULL) & (b.date < cut) & b.settle_ok
             & ~b.apply(lambda r: (r.date, r.market_slug) in used, axis=1)].copy()
    pool['vol_proxy'] = pool.hour.map(VOL_PROXY)
    # strata = weekday x 4-hour block (42 cells); round-robin over cells, hour-within-block rotated so all 24 hours
    # appear; outcome-blind (random with a fixed seed, no price/outcome input)
    pool['block'] = pool.hour // 4
    rng = random.Random(seed)
    cells = collections.OrderedDict()
    for ci, (key, g) in enumerate(sorted(pool.groupby(['weekday', 'block']), key=lambda kv: kv[0])):
        byh = collections.defaultdict(list)
        for r in g.to_dict('records'):
            byh[r['hour']].append(r)
        hours = sorted(byh)
        hours = hours[ci % len(hours):] + hours[:ci % len(hours)]      # rotate so every hour gets used
        for h in hours:
            rng.shuffle(byh[h])
        seq = []
        while any(byh[h] for h in hours):
            seq += [byh[h].pop() for h in hours if byh[h]]
        cells[key] = seq
    order = list(cells)
    rng.shuffle(order)                     # which cells get a 2nd pick when n_windows < 2*cells is seeded, not alphabetic
    picks = []
    while len(picks) < n_windows and any(cells.values()):
        for key in order:
            if cells[key] and len(picks) < n_windows:
                picks.append(cells[key].pop(0))
    out = []
    for r in sorted(picks, key=lambda r: r['market_slug']):
        e = entry(r['market_slug'], r['date'])
        e.update(hour_utc=int(r['hour']), weekday=r['weekday'], vol_proxy=r['vol_proxy'], settle_check='catalog_span_ok')
        out.append(e)
    strat = dict(n_windows=len(out), counted_downloads=2 * len(out), free_dates=[BTC5M_FIRST_FULL, cut],
                 pool_windows=int(len(pool)),
                 by_weekday=collections.Counter(e['weekday'] for e in out),
                 by_hour=dict(sorted(collections.Counter(e['hour_utc'] for e in out).items())),
                 by_vol_proxy=collections.Counter(e['vol_proxy'] for e in out),
                 by_date=dict(sorted(collections.Counter(e['date'] for e in out).items())))
    return out, strat


def coverage(cat, today):
    cut = free_cutoff(today)
    d = cat.copy()
    d['day'] = d.market_end.dt.strftime('%Y-%m-%d')
    free = d[d.day < cut]
    res = dict(free_cutoff_exclusive=cut, catalog_rows=int(len(d)),
               free_rows_by_category=free.category.value_counts().to_dict())
    sp = free[free.category == 'sports']
    res['sports_free_by_market_type'] = sp.market_type.value_counts().to_dict()
    lg = sp.market_slug.str.split('-').str[1]
    res['sports_free_by_slug_league_top20'] = lg.value_counts().head(20).to_dict()
    res['sports_free_events'] = int(sp.event_slug.nunique())
    res['sports_free_by_day_last14'] = sp.day.value_counts().sort_index().tail(14).to_dict()
    cr = free[(free.category == 'crypto') & ~free.market_slug.str.startswith('cpc-btc-updown-5m-')]
    key = cr.market_slug.str.replace(r'-\d{4}-\d{2}-\d{2}.*$', '', regex=True)
    res['other_crypto_free_by_family_top25'] = key.value_counts().head(25).to_dict()
    res['other_crypto_free_rows'] = int(len(cr))
    res['other_crypto_free_by_series_top15'] = cr.series.fillna('NA').value_counts().head(15).to_dict()
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--catalog', required=True, help='local copy of the free markets.parquet catalog')
    ap.add_argument('--out', required=True)
    ap.add_argument('--today', default='2026-12-07')
    a = ap.parse_args()
    today = dt.datetime.strptime(a.today, '%Y-%m-%d')
    cat = pd.read_parquet(a.catalog)
    rows = ledger_rows()
    os.makedirs(a.out, exist_ok=True)

    def dump(name, obj):
        with open(os.path.join(a.out, name), 'w') as fh:
            json.dump(obj, fh, indent=1, default=str)
    dump('reacq_original80.json', reacq(rows, 81))
    dump('reacq_all_lost.json', reacq(rows))
    cands, strat = btc5m_candidates(cat, rows, today)
    dump('btc5m_hist_candidates.json', cands)
    dump('btc5m_hist_strata.json', strat)
    dump('catalog_coverage.json', coverage(cat, today))
    print(json.dumps(dict(reacq_original80=len(reacq(rows, 81)), reacq_all_lost=len(reacq(rows)), strata=strat),
                     indent=1, default=str))


if __name__ == '__main__':
    main()
