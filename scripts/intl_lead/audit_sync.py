"""Offline audit of xv_sync tape rows; never estimates trades or profit."""
from collections import Counter
from datetime import datetime
import argparse
import gzip
import json
import math


def numeric(value):
    if isinstance(value, bool):
        raise ValueError('boolean is not numeric evidence')
    x = float(value)
    if not math.isfinite(x):
        raise ValueError('nonfinite evidence')
    return x


def epoch(value):
    """Accept seconds, milliseconds, or explicitly timezone-aware ISO time."""
    try:
        x = numeric(value)
    except (TypeError, ValueError):
        if not isinstance(value, str):
            raise ValueError('missing source timestamp')
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            raise ValueError('source timestamp lacks timezone')
        x = dt.timestamp()
    if x > 1e11:
        x /= 1000
    if not 1e9 <= x <= 1e10:
        raise ValueError('unsupported timestamp units')
    return x


def classify(row, max_age=3.0):
    """Return a timing verdict, not executable eligibility or a fill."""
    if row.get('us_source') != 'authenticated_ws' or row.get('intl_source') != 'public_ws':
        return 'wrong_source', None
    if not row.get('slug') or not row.get('token'):
        return 'missing_mapping', None
    try:
        t = numeric(row['observed_t'])
        read = numeric(row['us_read_t'])
        age = numeric(row['us_age_s'])
        ur = read - age
        ir = numeric(row['intl_received_t'])
        if age < 0 or not ur <= read <= t or ir > t:
            return 'receipt_clock_order', None
        if max(t - ur, t - ir) > max_age:
            return 'stale_receipt', None
        d = row['us_depth']
        ub, ua, bq, aq = [numeric(d[k]) for k in ('bid','ask','bid_qty','ask_qty')]
        ib, ia = numeric(row['intl_bid']), numeric(row['intl_ask'])
        if not (0 < ub < ua < 1 and 0 < ib < ia < 1 and min(bq, aq) > 0):
            return 'invalid_book', None
    except (TypeError, ValueError, KeyError, OverflowError):
        return 'invalid_observation', None
    try:
        us = epoch(row.get('us_source_ts'))
        it = epoch(row.get('intl_source_ts'))
    except (TypeError, ValueError, OverflowError):
        return 'missing_or_invalid_source_time', None
    if us > ur or it > ir:
        return 'source_clock_order', None
    if max(t - us, t - it) > max_age:
        return 'stale_source', None
    return 'timing_valid', (row['slug'], row['token'], us, it, ub, ua, bq, aq, ib, ia)


def audit(rows, max_age=3.0):
    counts = Counter()
    by_market = {}
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get('k') != 'xv_sync':
            continue
        status, key = classify(row, max_age)
        if key is not None:
            if key in seen:
                status = 'duplicate_valid_observation'
            else:
                seen.add(key)
        counts[status] += 1
        by_market.setdefault(str(row.get('slug') or 'unknown'), Counter())[status] += 1
    return {'counts': dict(counts), 'by_market': {k: dict(v) for k,v in by_market.items()},
            'max_age_s': max_age,
            'note': 'Timing-valid observations are not independent fills, verified settlement mappings, or profitable entries.'}


def read_rows(paths):
    for path in paths:
        opener = gzip.open if path.endswith('.gz') else open
        with opener(path, 'rt', encoding='utf-8') as fh:
            for line in fh:
                yield json.loads(line)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('paths', nargs='+')
    p.add_argument('--max-age', type=float, default=3.0)
    args = p.parse_args()
    if not math.isfinite(args.max_age) or args.max_age <= 0:
        p.error('max-age must be positive and finite')
    print(json.dumps(audit(read_rows(args.paths), args.max_age), indent=2))


if __name__ == '__main__':
    main()
