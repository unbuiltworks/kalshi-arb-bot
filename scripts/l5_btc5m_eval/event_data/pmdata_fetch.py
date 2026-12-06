"""Budgeted PMData Polymarket US downloader with a persistent ledger. Read-only research.

Downloads l2 / trades parquet files listed by `pmus_event_audit.py manifest` (one JSON list of
{market_slug, date, l2, trades}) from https://api.pmdata.dev/v1/polymarket_us/{type}/{YYYY}/{MM}/{DD}/{slug}.parquet

Budget rules (PMData free tier: 600 downloads at signup for data older than 3 weeks, then 50/month):
  * every HTTP 200 is one download; the ledger counts them across runs and the hard cap (default 80) applies to
    the LEDGER TOTAL, so re-running never exceeds the budget;
  * a file already downloaded (200 in the ledger and the file on disk with the same sha256) is never re-fetched;
  * 404 (no file; costs nothing) and 410 (incomplete data, not requested) are logged and skipped;
  * 401/403 stop the run immediately ("key not available"); 429 stops too;
  * trades are fetched only after the market-day's l2 returned 200.

The API key: sent in the `api_key` header ONLY if the environment variable PMDATA_API_KEY is set, otherwise
no header is sent (the session's network proxy may inject it). The key is never printed, logged or written:
the ledger holds slug, type, date, url path, http status, bytes, sha256, local path and UTC time only.

Raw parquet goes under data/pmdata/ (gitignored). Commit only derived summaries.

usage:
  python3 -I pmdata_fetch.py --manifest manifest.json [--cap 80] [--out data/pmdata] [--ledger ...]
  python3 -I pmdata_fetch.py --probe-slug cpc-btc-updown-5m-2026-11-10-1200z --probe-date 2026-11-10   # key check
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, '..', '..', '..'))
API = 'https://api.pmdata.dev/v1/polymarket_us'
DEFAULT_OUT = os.path.join(ROOT, 'data', 'pmdata')
DEFAULT_LEDGER = os.path.join(ROOT, 'reports', 'evidence', 'pmdata_20261206', 'download_ledger.jsonl')
KEY_ENV = 'PMDATA_API_KEY'
STOP_STATUSES = {401: 'KEY_NOT_AVAILABLE', 403: 'KEY_NOT_AVAILABLE', 429: 'RATE_LIMITED'}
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
        return sum(1 for r in self.rows if r.get('status') == 200)

    def have(self, kind, date, slug):
        for r in reversed(self.rows):
            if r.get('type') == kind and r.get('date') == date and r.get('slug') == slug and r.get('status') == 200:
                p = r.get('path')
                if p and os.path.exists(p) and sha256_file(p) == r.get('sha256'):
                    return r
        return None

    def last_status(self, kind, date, slug):
        for r in reversed(self.rows):
            if r.get('type') == kind and r.get('date') == date and r.get('slug') == slug:
                return r.get('status')
        return None

    def add(self, row):
        assert not any(k.lower() in ('api_key', 'headers', 'authorization') for k in row)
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


def local_path(out, kind, date, slug):
    return os.path.join(out, kind, date, slug + '.parquet')


def fetch_one(kind, date, slug, out, ledger, get=http_get, headers=None, include_incomplete=False,
              retries=3, sleep=time.sleep):
    """-> (status or 'CACHED' or 'NETERR', ledger row or None). Retries only network errors / 5xx."""
    prev = ledger.have(kind, date, slug)
    if prev:
        return 'CACHED', prev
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
               bytes=len(body), utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'))
    if err:
        row['error'] = err
    if status == 200:
        p = local_path(out, kind, date, slug)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + '.part'
        with open(tmp, 'wb') as fh:
            fh.write(body)
        os.replace(tmp, p)
        row['sha256'] = hashlib.sha256(body).hexdigest()
        row['path'] = p
    ledger.add(row)
    return (status if status is not None else 'NETERR'), row


def run(manifest, out, ledger, cap=80, types=TYPES, get=http_get, headers=None, include_incomplete=False,
        sleep=time.sleep, log=print):
    """Fetch manifest entries in order until the ledger total reaches cap. -> summary dict."""
    summary = dict(start_downloads=ledger.downloads(), fetched=0, cached=0, not_found=0, gone_410=0,
                   neterr=0, other=0, stop=None, cap=cap)
    for e in manifest:
        slug, date = e['market_slug'], e['date']
        for kind in types:
            if kind != 'l2' and 'l2' in types:
                l2s = ledger.last_status('l2', date, slug)
                if l2s != 200:
                    continue                 # no book file: do not spend on trades
            if not ledger.have(kind, date, slug) and ledger.downloads() >= cap:
                summary['stop'] = 'CAP_REACHED'
                break
            st, row = fetch_one(kind, date, slug, out, ledger, get=get, headers=headers,
                                include_incomplete=include_incomplete, sleep=sleep)
            if st == 'CACHED':
                summary['cached'] += 1
            elif st == 200:
                summary['fetched'] += 1
            elif st == 404:
                summary['not_found'] += 1
            elif st == 410:
                summary['gone_410'] += 1
            elif st == 'NETERR':
                summary['neterr'] += 1
            elif st in STOP_STATUSES:
                summary['stop'] = STOP_STATUSES[st]
                break
            else:
                summary['other'] += 1
            log('%-6s %s %s -> %s (%s bytes)' % (kind, date, slug, st, row.get('bytes') if row else ''))
        if summary['stop']:
            break
    summary['end_downloads'] = ledger.downloads()
    if summary['stop'] == 'KEY_NOT_AVAILABLE':
        log('key not available: PMData returned 401/403; nothing further requested')
    return summary


def probe(slug, date, out, ledger, get=http_get, headers=None):
    """One-file key check (an l2 file). 200 counts as one download; 401/403 -> key not available."""
    st, row = fetch_one('l2', date, slug, out, ledger, get=get, headers=headers)
    if st in (401, 403):
        return 'KEY_NOT_AVAILABLE', st
    if st in (200, 'CACHED'):
        return 'KEY_OK', st
    if st == 404:
        return 'KEY_OK_FILE_MISSING', st     # 404 implies the key was accepted (unauthenticated -> 401)
    return 'UNKNOWN', st


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--manifest')
    ap.add_argument('--out', default=DEFAULT_OUT)
    ap.add_argument('--ledger', default=DEFAULT_LEDGER)
    ap.add_argument('--cap', type=int, default=80)
    ap.add_argument('--types', default='l2,trades')
    ap.add_argument('--include-incomplete', action='store_true')
    ap.add_argument('--probe-slug')
    ap.add_argument('--probe-date')
    a = ap.parse_args()
    if a.cap < 0 or a.cap > 600:
        sys.exit('cap must be within the free-tier signup budget (0..600)')
    ledger = Ledger(a.ledger)
    if a.probe_slug:
        if ledger.downloads() >= a.cap:
            sys.exit('cap reached; probe not sent')
        res, st = probe(a.probe_slug, a.probe_date, a.out, ledger)
        print(json.dumps(dict(result=res, status=st, ledger_downloads=ledger.downloads())))
        sys.exit(0 if res.startswith('KEY_OK') else 3)
    if not a.manifest:
        sys.exit('--manifest required')
    with open(a.manifest) as fh:
        manifest = json.load(fh)
    s = run(manifest, a.out, ledger, cap=a.cap, types=tuple(a.types.split(',')),
            include_incomplete=a.include_incomplete)
    print(json.dumps(s, indent=1))
    sys.exit(3 if s['stop'] == 'KEY_NOT_AVAILABLE' else 0)


if __name__ == '__main__':
    main()
