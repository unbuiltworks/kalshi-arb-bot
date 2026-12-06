"""Amendment A1 to the held-out manifest (PREREG_order_plan_v1_A1.md), written after the v1 downloads and BEFORE any
held-out simulation: every 2026-11-07 l2 file answered HTTP 410 (incomplete data, no download charged), leaving 30
of the 60 windows. Replacement rule, outcome-blind (nothing about prices, volume or outcomes is read):

  1. every remaining 2026-11-15 catalog slug with window END <= cutoff (= amendment time - 21 d - 1 h) and no
     status-200 ledger row, sha256(slug)-descending;
  2. then 2026-11-14 catalog slugs with no status-200 ledger row (never used by any study), sha256(slug)-descending,
  until the held-out set (v1 survivors + replacements) has 60 windows; 2 downloads each, 120 for the task at most.

usage: python3 -I op_manifest_a1.py --catalog markets.parquet --v1 manifest_heldout_v1.json --cutoff ISO --out OUT
"""
import argparse
import hashlib
import json
import os
import re
import sys
from datetime import date, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'pricethrough'))
import op_manifest as M  # noqa: E402
import pt_manifest as PM  # noqa: E402

N = 60


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--catalog', required=True)
    ap.add_argument('--v1', required=True)
    ap.add_argument('--cutoff', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    import pandas as pd
    cutoff = datetime.fromisoformat(a.cutoff.replace('Z', '+00:00'))
    have = PM.have_slugs()
    v1 = json.load(open(a.v1))
    keep = [x for x in v1 if x['market_slug'] in have]
    rows = pd.read_parquet(a.catalog, columns=['exchange', 'market_slug', 'record_start', 'record_end']).to_dict('records')
    pools = {date(2026, 11, 15): set(), date(2026, 11, 14): set()}
    for row in rows:
        slug = row['market_slug']
        if row['exchange'] != 'polymarket_us' or not re.fullmatch(r'cpc-btc-updown-5m-\d{4}-\d{2}-\d{2}-\d{4}z', slug):
            continue
        day = date.fromisoformat(slug.removeprefix('cpc-btc-updown-5m-')[:10])
        first = date.fromisoformat(str(row['record_start'])[:10])
        last = date.fromisoformat(str(row['record_end'])[:10])
        if day not in pools or not first <= day <= last or slug in have:
            continue
        if day == date(2026, 11, 15) and M.window_end(slug) > cutoff:
            continue
        pools[day].add(slug)
    add = []
    for d in (date(2026, 11, 15), date(2026, 11, 14)):
        for slug in sorted(pools[d], key=lambda x: hashlib.sha256(x.encode()).digest(), reverse=True):
            if len(keep) + len(add) >= N:
                break
            add.append({'market_slug': slug, 'date': d.isoformat(),
                        **{k: '%s/%s/%s/%s.parquet' % (PM.API, k, d.strftime('%Y/%m/%d'), slug) for k in ('l2', 'trades')}})
    with open(a.out, 'w') as fh:
        json.dump(dict(v1_survivors=keep, replacements=add, all=keep + add, cutoff=cutoff.isoformat()), fh, indent=1)
    print('v1 survivors %d, replacements %d (%s), total %d, new downloads %d' % (
        len(keep), len(add), {d: sum(x['date'] == d for x in add) for d in ('2026-11-15', '2026-11-14')},
        len(keep) + len(add), 2 * len(add)))


if __name__ == '__main__':
    sys.exit(main())
