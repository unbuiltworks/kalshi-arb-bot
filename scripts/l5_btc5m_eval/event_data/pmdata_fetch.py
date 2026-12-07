"""PMData Polymarket US downloader: cache-first, quota-bucketed, persistent ledger. Read-only research.

Every requested file (type, date, slug) is resolved in this order, and only step 4 touches api.pmdata.dev:
  1. local cache       (pmdata_cache local working copy, sha256-verified)        -> CACHED
  2. data-branch       (MANIFEST.jsonl of `data/pmdata-raw`, blob materialized)   -> CACHED_BRANCH
  3. historical ledger (any status-200 row in download_ledger.jsonl): the file was paid for once and is not
     re-downloaded unless --allow-refetch is passed                                -> REFETCH_BLOCKED
  4. quota check, then one HTTP GET; a 200 is stored with pmdata_cache.put() and counted.

Quota (quota_buckets.json, hard ceilings): every request names --bucket. A counted download is a ledger row with
status 200, counted=true and utc >= the quota epoch. A request is refused when bucket_used+1 > bucket ceiling or
global_used+1 > global cap. 401/403/404/410/5xx/network errors are logged with counted=false and consume nothing.
Refetches are counted like any other download and flagged refetch=true.

The API key: sent in the `api_key` header ONLY if PMDATA_API_KEY is set; otherwise no header is sent (the network
proxy injects it for api.pmdata.dev). Keys and headers are never printed, logged or written.

usage:
  python3 -I pmdata_fetch.py --manifest m.json --bucket btc5m_hist --dry-run           # planned counted downloads
  python3 -I pmdata_fetch.py --manifest m.json --bucket btc5m_hist [--allow-refetch]  # real run (spends quota)
  python3 -I pmdata_fetch.py --quota                                                   # bucket usage
"""
import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

import pmdata_cache as C

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
API = 'https://api.pmdata.dev/v1/polymarket_us'
DEFAULT_CACHE = C.DEFAULT_ROOT
DEFAULT_QUOTA = os.path.join(HERE, 'quota_buckets.json')
QUOTA_DEFAULTS = dict(epoch_utc='2026-12-07T04:58:00+00:00', global_cap=289,
                      buckets=dict(own_live_overlay=120, btc5m_hist=80, sports_reward=50, crypto_other=30, reserve=9))
DEFAULT_LEDGER = os.path.join(ROOT, 'reports', 'evidence', 'pmdata_20261206', 'download_ledger.jsonl')
KEY_ENV = 'PMDATA_API_KEY'
STOP_STATUSES = {401: 'KEY_NOT_AVAILABLE', 403: 'KEY_NOT_AVAILABLE', 429: 'RATE_LIMITED'}
FORBIDDEN_KEYS = ('api_key', 'headers', 'authorization', 'header')
TYPES = ('l2', 'trades')


def url_for(kind, date, slug, include_incomplete=False):
    y, m, d = date.split('-')
    u = '%s/%s/%s/%s/%s/%s.parquet' % (API, kind, y, m, d, slug)
    return u + ('?include_incomplete=true' if include_incomplete else '')


def http_get(url, headers, timeout=60):
    """-> (status, body bytes). Network errors raise OSError."""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b''
        return e.code, body


def headers_from_env():
    h = {'User-Agent': 'research-client/1.0'}
    key = os.environ.get(KEY_ENV)
    if key:
        h['api_key'] = key
    return h


class Ledger:
    """Append-only JSONL ledger. Never stores request headers."""

    def __init__(self, path):
        self.path = path
        self.rows = []
        if os.path.exists(path):
            with open(path) as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        self.rows.append(json.loads(line))

    def downloads(self):
        """All status-200 rows ever (historical + counted)."""
        return sum(1 for r in self.rows if r.get('status') == 200)

    def fetched_before(self, kind, date, slug):
        """Any status-200 row for this file -> that row (the file was downloaded at least once)."""
        for r in reversed(self.rows):
            if r.get('type') == kind and r.get('date') == date and r.get('slug') == slug and r.get('status') == 200:
                return r
        return None

    def next_row_id(self):
        return len(self.rows) + 1

    def counted(self, epoch_utc):
        """-> (global_used, {bucket: used}) over counted status-200 rows at/after the quota epoch."""
        ep = parse_utc(epoch_utc)
        per = {}
        for r in self.rows:
            if r.get('status') == 200 and r.get('counted') and parse_utc(r['utc']) >= ep:
                per[r.get('bucket')] = per.get(r.get('bucket'), 0) + 1
        return sum(per.values()), per

    def last_status(self, kind, date, slug):
        for r in reversed(self.rows):
            if r.get('type') == kind and r.get('date') == date and r.get('slug') == slug:
                return r.get('status')
        return None

    def add(self, row):
        assert not any(k.lower() in FORBIDDEN_KEYS for k in row), 'refusing to log headers/keys'
        os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
        with open(self.path, 'a') as fh:
            fh.write(json.dumps(row, sort_keys=True) + '\n')
        self.rows.append(row)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()




def parse_utc(s):
    t = dt.datetime.fromisoformat(s.replace('Z', '+00:00'))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def load_quota(path=DEFAULT_QUOTA):
    q = copy.deepcopy(QUOTA_DEFAULTS)
    if path and os.path.exists(path):
        with open(path) as fh:
            q.update(json.load(fh))
    if sum(q['buckets'].values()) > q['global_cap']:
        raise SystemExit('quota config: bucket ceilings exceed the global cap')
    return q


class Quota:
    """Hard ceilings over counted ledger rows. `planned` lets dry-run reserve without writing the ledger."""

    def __init__(self, ledger, cfg):
        self.ledger, self.cfg = ledger, cfg
        self.planned = {}

    def used(self):
        g, per = self.ledger.counted(self.cfg['epoch_utc'])
        for b, n in self.planned.items():
            per[b] = per.get(b, 0) + n
            g += n
        return g, per

    def check(self, bucket):
        """-> None if one more counted download fits, else the refusal reason."""
        if bucket not in self.cfg['buckets']:
            return 'UNKNOWN_BUCKET'
        g, per = self.used()
        if per.get(bucket, 0) + 1 > self.cfg['buckets'][bucket]:
            return 'BUCKET_CAP'
        if g + 1 > self.cfg['global_cap']:
            return 'GLOBAL_CAP'
        return None

    def report(self):
        g, per = self.used()
        return dict(epoch_utc=self.cfg['epoch_utc'], global_cap=self.cfg['global_cap'], global_used=g,
                    global_left=self.cfg['global_cap'] - g,
                    buckets={b: dict(cap=c, used=per.get(b, 0), left=c - per.get(b, 0))
                             for b, c in self.cfg['buckets'].items()},
                    historical_200_rows=self.ledger.downloads())


def resolve(kind, date, slug, ledger, cache_root, allow_refetch=False, use_branch=True):
    """Steps 1-3 (no PMData request). -> (state, row): CACHED / CACHED_BRANCH / REFETCH_BLOCKED /
    NEED_REFETCH / NEED_NEW."""
    hit = C.local_hit(kind, date, slug, cache_root)
    if hit:
        return 'CACHED', hit
    if use_branch:
        try:
            hit = C.lookup(kind, date, slug, cache_root)
        except C.CacheError:
            hit = None
        if hit:
            return 'CACHED_BRANCH', hit
    prev = ledger.fetched_before(kind, date, slug)
    if prev:
        return ('NEED_REFETCH' if allow_refetch else 'REFETCH_BLOCKED'), prev
    return 'NEED_NEW', None


def fetch_one(kind, date, slug, bucket, ledger, quota, cache_root=DEFAULT_CACHE, allow_refetch=False,
              get=http_get, headers=None, include_incomplete=False, retries=3, sleep=time.sleep,
              dry_run=False, put=C.put, use_branch=True):
    """-> (status, row). status is one of the resolve() states, QUOTA_REFUSED:<reason>, PLANNED, an HTTP
    status, or NETERR. Retries only network errors / 5xx."""
    state, prev = resolve(kind, date, slug, ledger, cache_root, allow_refetch, use_branch)
    if state in ('CACHED', 'CACHED_BRANCH', 'REFETCH_BLOCKED'):
        return state, prev
    refetch = state == 'NEED_REFETCH'
    why = quota.check(bucket)
    if why:
        return 'QUOTA_REFUSED:' + why, dict(type=kind, date=date, slug=slug, bucket=bucket, refetch=refetch)
    if dry_run:
        quota.planned[bucket] = quota.planned.get(bucket, 0) + 1
        return 'PLANNED', dict(type=kind, date=date, slug=slug, bucket=bucket, refetch=refetch)
    url = url_for(kind, date, slug, include_incomplete)
    status, body, err = None, b'', None
    for attempt in range(retries + 1):
        try:
            status, body = get(url, headers if headers is not None else headers_from_env())
            err = None
        except OSError as e:          # URLError, timeouts, resets
            status, body, err = None, b'', type(e).__name__
        if status is not None and status < 500:
            break
        if attempt < retries:
            sleep(2 ** attempt)
    row = dict(slug=slug, type=kind, date=date, url_path=url.split('/v1/', 1)[1], status=status,
               bytes=len(body), utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
               bucket=bucket, counted=status == 200, refetch=refetch, ledger_row_id=ledger.next_row_id())
    if err:
        row['error'] = err
    if status == 200:
        sha = hashlib.sha256(body).hexdigest()
        tmp = os.path.join(cache_root, '.incoming-%s-%s-%s.parquet' % (kind, date, slug))
        os.makedirs(cache_root, exist_ok=True)
        with open(tmp, 'wb') as fh:
            fh.write(body)
        row['sha256'] = sha
        ledger.add(row)        # counted before anything else can fail: the download was spent
        try:
            res = put(tmp, kind, date, slug, sha, url=url.split('?')[0], fetched_utc=row['utc'],
                      ledger_row_id=row['ledger_row_id'], refetch=refetch, root=cache_root)
            row['cache_pushed'] = res.get('pushed')
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        return 200, row
    ledger.add(row)
    return (status if status is not None else 'NETERR'), row


def run(manifest, bucket, ledger, quota, cache_root=DEFAULT_CACHE, types=TYPES, allow_refetch=False,
        dry_run=False, get=http_get, headers=None, include_incomplete=False, sleep=time.sleep, log=print,
        put=C.put, use_branch=True):
    """Fetch manifest entries in order. Trades are requested only when the market-day's l2 is available
    (cached, fetched now, or planned in a dry run). -> summary dict."""
    s = dict(bucket=bucket, dry_run=dry_run, cached=0, cached_branch=0, refetch_blocked=0, planned_new=0,
             planned_refetch=0, fetched=0, refetched=0, not_found=0, gone_410=0, neterr=0, other=0,
             refused=0, stop=None)
    for e in manifest:
        slug, date = e['market_slug'], e['date']
        l2_ok = False
        for kind in types:
            if kind != 'l2' and 'l2' in types and not l2_ok:
                continue                 # no book file: do not spend on trades
            st, row = fetch_one(kind, date, slug, bucket, ledger, quota, cache_root, allow_refetch, get=get,
                                headers=headers, include_incomplete=include_incomplete, sleep=sleep,
                                dry_run=dry_run, put=put, use_branch=use_branch)
            ok = st in ('CACHED', 'CACHED_BRANCH', 'PLANNED', 200)
            if kind == 'l2':
                l2_ok = ok
            if st == 'CACHED':
                s['cached'] += 1
            elif st == 'CACHED_BRANCH':
                s['cached_branch'] += 1
            elif st == 'REFETCH_BLOCKED':
                s['refetch_blocked'] += 1
            elif st == 'PLANNED':
                s['planned_refetch' if row['refetch'] else 'planned_new'] += 1
            elif st == 200:
                s['refetched' if row['refetch'] else 'fetched'] += 1
            elif str(st).startswith('QUOTA_REFUSED'):
                s['refused'] += 1
                s['stop'] = st
            elif st == 404:
                s['not_found'] += 1
            elif st == 410:
                s['gone_410'] += 1
            elif st == 'NETERR':
                s['neterr'] += 1
            elif st in STOP_STATUSES:
                s['stop'] = STOP_STATUSES[st]
            else:
                s['other'] += 1
            if not dry_run or st != 'PLANNED':
                log('%-6s %s %s -> %s' % (kind, date, slug, st))
            if s['stop']:
                break
        if s['stop']:
            break
    s['counted_planned' if dry_run else 'counted_spent'] = (
        s['planned_new'] + s['planned_refetch'] if dry_run else s['fetched'] + s['refetched'])
    s['quota_after'] = quota.report()
    if s['stop'] == 'KEY_NOT_AVAILABLE':
        log('key not available: PMData returned 401/403; nothing further requested (not counted)')
    return s


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--manifest')
    ap.add_argument('--bucket')
    ap.add_argument('--cache-root', default=DEFAULT_CACHE)
    ap.add_argument('--ledger', default=DEFAULT_LEDGER)
    ap.add_argument('--quota-config', default=DEFAULT_QUOTA)
    ap.add_argument('--types', default='l2,trades')
    ap.add_argument('--include-incomplete', action='store_true')
    ap.add_argument('--allow-refetch', action='store_true')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--no-branch', action='store_true', help='skip the data-branch fetch (local cache only)')
    ap.add_argument('--quota', action='store_true', help='print bucket usage and exit')
    a = ap.parse_args()
    ledger = Ledger(a.ledger)
    quota = Quota(ledger, load_quota(a.quota_config))
    if a.quota:
        print(json.dumps(quota.report(), indent=1))
        return
    if not a.manifest or not a.bucket:
        sys.exit('--manifest and --bucket are required')
    if a.bucket not in quota.cfg['buckets']:
        sys.exit('unknown bucket %r (known: %s)' % (a.bucket, ', '.join(quota.cfg['buckets'])))
    if not a.no_branch:
        C.ensure_local(a.cache_root)
    with open(a.manifest) as fh:
        manifest = json.load(fh)
    s = run(manifest, a.bucket, ledger, quota, a.cache_root, types=tuple(a.types.split(',')),
            allow_refetch=a.allow_refetch, dry_run=a.dry_run, include_incomplete=a.include_incomplete,
            use_branch=not a.no_branch)
    print(json.dumps(s, indent=1))
    sys.exit(3 if s['stop'] == 'KEY_NOT_AVAILABLE' else (4 if s['stop'] else 0))


if __name__ == '__main__':
    main()
