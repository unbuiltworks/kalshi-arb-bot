"""Outcome-blind manifest of NEW PMData BTC5m test windows (pre-registration PREREG_pricethrough_v1.md, section 3).

Rule (fixed before any download): candidates = catalog rows with exchange polymarket_us, slug
cpc-btc-updown-5m-YYYY-MM-DD-HHMMz, slug date in {2026-11-13, 2026-11-14}, record_start <= date <= record_end
(the same filter as event_data/pmus_event_audit.manifest), minus every slug already holding a status-200 row in the
download ledger. Each date's pool is sorted by sha256(slug) ascending and popped from the END (largest digest first,
the pmus_event_audit order), round-robin 2026-11-13, 2026-11-14, ... until N candidates. Nothing about prices,
volume or outcomes is read. The fetcher walks the list in order and stops at the ledger cap (180 = 80 + 100 new).

usage: python3 -I pt_manifest.py --catalog markets.parquet --n 60 --out manifest.json
"""
import argparse
import hashlib
import json
import os
import re
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
LEDGER = os.path.join(ROOT, 'reports', 'evidence', 'pmdata_20261206', 'download_ledger.jsonl')
API = 'https://api.pmdata.dev/v1/polymarket_us'
DATES = (date(2026, 11, 13), date(2026, 11, 14))


def have_slugs(ledger=LEDGER):
    out = set()
    with open(ledger) as fh:
        for line in fh:
            if line.strip():
                r = json.loads(line)
                if r.get('status') == 200:
                    out.add(r['slug'])
    return out


def build(rows, exclude, n, dates=DATES):
    pools = {d: set() for d in dates}
    for row in rows:
        slug = row['market_slug']
        if row['exchange'] != 'polymarket_us' or not re.fullmatch(r'cpc-btc-updown-5m-\d{4}-\d{2}-\d{2}-\d{4}z', slug):
            continue
        day = date.fromisoformat(slug.removeprefix('cpc-btc-updown-5m-')[:10])
        first = date.fromisoformat(str(row['record_start'])[:10])
        last = date.fromisoformat(str(row['record_end'])[:10])
        if day in pools and first <= day <= last and slug not in exclude:
            pools[day].add(slug)
    pools = {d: sorted(s, key=lambda x: hashlib.sha256(x.encode()).digest()) for d, s in pools.items()}
    out = []
    while len(out) < n and any(pools.values()):
        for d in dates:
            if pools[d] and len(out) < n:
                slug = pools[d].pop()
                out.append({'market_slug': slug, 'date': d.isoformat(),
                            **{k: '%s/%s/%s/%s.parquet' % (API, k, d.strftime('%Y/%m/%d'), slug) for k in ('l2', 'trades')}})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--catalog', required=True)
    ap.add_argument('--n', type=int, default=60)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    import pandas as pd
    rows = pd.read_parquet(a.catalog, columns=['exchange', 'market_slug', 'record_start', 'record_end']).to_dict('records')
    m = build(rows, have_slugs(), a.n)
    with open(a.out, 'w') as fh:
        json.dump(m, fh, indent=1)
    print('%d candidates: %s' % (len(m), {d.isoformat(): sum(x['date'] == d.isoformat() for x in m) for d in DATES}))


if __name__ == '__main__':
    sys.exit(main())
