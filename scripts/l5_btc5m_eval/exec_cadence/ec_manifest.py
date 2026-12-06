"""Outcome-blind manifest of NEW PMData BTC5m test windows for the event-driven execution study
(pre-registration PREREG_exec_cadence_v1.md section 4).

Rule (fixed before any download): candidates = catalog rows with exchange polymarket_us, slug
cpc-btc-updown-5m-YYYY-MM-DD-HHMMz, slug date in {2026-11-13, 2026-11-14} (the latest days >= 3 weeks old),
record_start <= date <= record_end, minus every slug holding a status-200 row in the download ledger at build time
(that is, every window any prior study downloaded). Each date's pool is sorted by sha256('exec_cadence_v1|' + slug)
ascending (a SALTED order, so it does not coincide with the unsalted order other studies use) and popped from the
end, round-robin 2026-11-13, 2026-11-14 until N. Nothing about prices, volume or outcomes is read.

usage: python3 -I ec_manifest.py --catalog markets.parquet --n 30 --out manifest_test.json
"""
import argparse, hashlib, json, os, re, sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'pricethrough'))
import pt_manifest as PM  # noqa: E402

DATES = (date(2026, 11, 13), date(2026, 11, 14))
SALT = 'exec_cadence_v1|'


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
    pools = {d: sorted(s, key=lambda x: hashlib.sha256((SALT + x).encode()).digest()) for d, s in pools.items()}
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
    ap.add_argument('--n', type=int, default=30)
    ap.add_argument('--out', required=True)
    a = ap.parse_args()
    import pandas as pd
    rows = pd.read_parquet(a.catalog, columns=['exchange', 'market_slug', 'record_start', 'record_end']).to_dict('records')
    m = build(rows, PM.have_slugs(), a.n)
    with open(a.out, 'w') as fh:
        json.dump(m, fh, indent=1)
    print('%d candidates: %s' % (len(m), {d.isoformat(): sum(x['date'] == d.isoformat() for x in m) for d in DATES}))


if __name__ == '__main__':
    sys.exit(main())
