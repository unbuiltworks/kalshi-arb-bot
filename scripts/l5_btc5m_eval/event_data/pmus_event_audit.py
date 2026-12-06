"""Offline PMData coverage/quality checks. No orders, credentials or paid calls.

Catalog URL and parquet schemas: https://pmdata.dev/docs/schemas/polymarket-us/
The catalog only identifies candidate days, not complete event coverage.
"""
from datetime import date, timedelta
import argparse
import hashlib
import json
import math
import re
from pathlib import Path

CATALOG = 'https://public-data.pmdata.dev/v1/polymarket_us/markets.parquet'
API = 'https://api.pmdata.dev/v1/polymarket_us'
COMPLETE_START = date(2026, 11, 8)  # provider's documented BTC5m coverage fix
OPEN = 'MARKET_STATE_OPEN'


def manifest(rows, start, end, as_of, limit=50):
    """Select BTC5m market-days by UTC date, round-robin across dates.

    Free-only: strictly older than 21 days. No implicit file downloads.
    Each candidate uses at most two downloads; trade files may not exist.
    """
    if not 1 <= limit <= 300 or start > end:
        raise ValueError('invalid range or limit')
    start = max(start, COMPLETE_START)
    end = min(end, as_of - timedelta(days=22))
    days = {}
    for row in rows:
        slug = row['market_slug']
        if row['exchange'] != 'polymarket_us' or not re.fullmatch(
                r'cpc-btc-updown-5m-\d{4}-\d{2}-\d{2}-\d{4}z', slug):
            continue
        day = date.fromisoformat(slug.removeprefix('cpc-btc-updown-5m-')[:10])
        first = date.fromisoformat(str(row['record_start'])[:10])
        last = date.fromisoformat(str(row['record_end'])[:10])
        if start <= day <= end and first <= day <= last:
            days.setdefault(day, set()).add(slug)
    # Deterministic outcome-blind ordering spreads samples across the day.
    pools = {d: sorted(slugs, key=lambda s: hashlib.sha256(s.encode()).digest())
             for d, slugs in sorted(days.items())}
    result = []
    while pools and len(result) < limit:
        for d in list(pools):
            slugs = pools[d]
            if not slugs:
                del pools[d]
                continue
            slug = slugs.pop()
            result.append({'market_slug': slug, 'date': d.isoformat(),
                           **{k: f'{API}/{k}/{d:%Y/%m/%d}/{slug}.parquet'
                              for k in ('l2', 'trades')}})
            if len(result) == limit:
                break
    return result


def book_row_ok(row):
    """Validate a full snapshot; locked books are reported separately."""
    try:
        for side in ('bid', 'offer'):
            p, q = list(row[side + '_prices']), list(row[side + '_sizes'])
            if len(p) != len(q) or not all(math.isfinite(x) and 0 <= x <= 1 for x in p):
                return False
            if not all(math.isfinite(x) and x >= 0 for x in q):
                return False
            if p != sorted(set(p), reverse=(side == 'bid')):
                return False
        return True
    except (TypeError, ValueError, KeyError):
        return False


def audit(l2, trades):
    """Pandas DataFrames; do not reorder books or silently drop bad rows."""
    import pandas as pd
    required = {'market_slug', 'timestamp', 'local_timestamp', 'state'}
    if not required | {'bid_prices', 'bid_sizes', 'offer_prices', 'offer_sizes'} <= set(l2):
        raise ValueError('missing L2 columns')
    if not required | {'price', 'quantity', 'trade_id', 'maker_side', 'maker_intent',
                        'taker_side', 'taker_intent'} <= set(trades):
        raise ValueError('missing trade columns')
    if l2.empty or l2.market_slug.nunique() != 1:
        raise ValueError('expected nonempty single-market L2 file')
    slug = l2.market_slug.iloc[0]
    if not trades.market_slug.eq(slug).all():
        raise ValueError('trade/L2 slug mismatch')
    def time_stats(frame):
        x = pd.to_datetime(frame.timestamp, utc=True, errors='raise')
        y = pd.to_datetime(frame.local_timestamp, utc=True, errors='raise')
        if x.isna().any() or y.isna().any():
            raise ValueError('missing timestamp')
        lag = (y-x).dt.total_seconds()*1000
        return {'rows': len(frame), 'first': str(x.min()), 'last': str(x.max()),
                'exchange_time_reversals': int((x.diff().dt.total_seconds()<0).sum()),
                'receive_time_reversals': int((y.diff().dt.total_seconds()<0).sum()),
                'negative_receive_lag': int((lag<0).sum()),
                'receive_lag_ms_p50': float(lag.median()) if len(lag) else None,
                'receive_lag_ms_p99': float(lag.quantile(.99)) if len(lag) else None,
                'max_interevent_s': float(x.diff().dt.total_seconds().max()) if len(x)>1 else None}
    invalid = crossed = one_sided = 0
    for row in l2.to_dict('records'):
        if not book_row_ok(row):
            invalid += 1
            continue
        if row['state'] == OPEN:
            b, a = row['bid_prices'], row['offer_prices']
            if len(b)==0 or len(a)==0:
                one_sided += 1
            elif b[0]>=a[0]:
                crossed += 1
    prices = pd.to_numeric(trades.price, errors='coerce')
    quantities = pd.to_numeric(trades.quantity, errors='coerce')
    return {'market_slug': slug, 'l2': time_stats(l2), 'trades': time_stats(trades),
            'invalid_books': invalid, 'open_locked_or_crossed': crossed,
            'open_one_sided': one_sided,
            'invalid_trade_values': int((~prices.between(0,1) |
                 ~quantities.map(lambda x: math.isfinite(x) and x>0)).sum()),
            'duplicate_trade_ids': int(trades.trade_id.duplicated().sum()),
            'trade_states': trades.state.fillna('MISSING').value_counts().to_dict(),
            'book_states': l2.state.fillna('MISSING').value_counts().to_dict(),
            'note': 'Gaps are diagnostics, not proof of missed events; no queue or EV inferred.'}


def main():
    import pandas as pd
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    m = sub.add_parser('manifest')
    m.add_argument('--catalog', default=CATALOG)
    for key in ('start', 'end', 'as-of'):
        m.add_argument('--'+key, type=date.fromisoformat, required=True)
    m.add_argument('--limit', type=int, default=50)
    a = sub.add_parser('audit')
    a.add_argument('--l2', type=Path, required=True)
    a.add_argument('--trades', type=Path, required=True)
    args = p.parse_args()
    if args.command == 'manifest':
        result = manifest(pd.read_parquet(args.catalog).to_dict('records'),
                          args.start, args.end, args.as_of, args.limit)
    else:
        result = audit(pd.read_parquet(args.l2), pd.read_parquet(args.trades))
    print(json.dumps(result, indent=2, default=str, allow_nan=False))


if __name__ == '__main__':
    main()
