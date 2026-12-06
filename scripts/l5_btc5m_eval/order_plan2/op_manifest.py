"""Outcome-blind manifest of the UNSEEN held-out PMData BTC5m windows for the order-plan test (pre-registration
PREREG_order_plan_v1.md). Rule fixed before any download:

  candidates = catalog rows with exchange polymarket_us, slug cpc-btc-updown-5m-YYYY-MM-DD-HHMMz, slug date in
  {2026-11-07, 2026-11-15} (the days just before and just after every PMData window any earlier study used, Nov 8-14),
  record_start <= date <= record_end, window END <= cutoff (= manifest time - 21 days - 1 h: the free tier serves data
  older than three weeks), minus every slug with a status-200 row in the download ledger. Each date's pool is sorted
  by sha256(slug) and popped from the largest digest, round-robin 2026-11-07, 2026-11-15, ... until N windows.
  Nothing about prices, volume or outcomes is read. Each window costs two downloads (l2 + trades).

usage: python3 -I op_manifest.py --catalog markets.parquet --n 60 --cutoff 2026-11-15T03:30:00Z --out manifest.json
"""
import argparse
import hashlib
import json
import os
import re
import sys
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'pricethrough'))
import pt_manifest as PM  # noqa: E402

DATES = (date(2026, 11, 7), date(2026, 11, 15))


def window_end(slug):
    s = slug.removeprefix('cpc-btc-updown-5m-')
    return datetime.strptime(s, '%Y-%m-%d-%H%Mz').replace(tzinfo=timezone.utc) + timedelta(minutes=5)


def build(rows, exclude, n, cutoff, dates=DATES):
    pools = {d: set() for d in dates}
    for row in rows:
        slug = row['market_slug']
        if row['exchange'] != 'polymarket_us' or not re.fullmatch(r'cpc-btc-updown-5m-\d{4}-\d{2}-\d{2}-\d{4}z', slug):
            continue
        day = date.fromisoformat(slug.removeprefix('cpc-btc-updown-5m-')[:10])
        first = date.fromisoformat(str(row['record_start'])[:10])
        last = date.fromisoformat(str(row['record_end'])[:10])
        if day in pools and first <= day <= last and slug not in exclude and window_end(slug) <= cutoff:
            pools[day].add(slug)
    pools = {d: sorted(s, key=lambda x: hashlib.sha256(x.encode()).digest()) for d, s in pools.items()}
    out = []
    while len(out) < n and any(pools.values()):
        for d in dates:
            if pools[d] and len(out) < n:
                slug = pools[d].pop()
                out.append({'market_slug': slug, 'date': d.isoformat(),
                            **{k: '%s/%s/%s/%s.parquet' % (PM.API, k, d.strftime('%Y/%m/%d'), slug)
                               for k in ('l2', 'trades')}})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--catalog', required=True)
    ap.add_argument('--n', type=int, default=60)
    ap.add_argument('--cutoff', required=True, help='latest allowed window END, UTC ISO (manifest time - 21 d - 1 h)')
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    import pandas as pd
    cutoff = datetime.fromisoformat(a.cutoff.replace('Z', '+00:00'))
    rows = pd.read_parquet(a.catalog, columns=['exchange', 'market_slug', 'record_start', 'record_end']).to_dict('records')
    m = build(rows, PM.have_slugs(), a.n, cutoff)
    with open(a.out, 'w') as fh:
        json.dump(m, fh, indent=1)
    print('%d windows (%d downloads): %s; cutoff %s' % (len(m), 2 * len(m), {
        d.isoformat(): sum(x['date'] == d.isoformat() for x in m) for d in DATES}, cutoff.isoformat()))


if __name__ == '__main__':
    sys.exit(main())
