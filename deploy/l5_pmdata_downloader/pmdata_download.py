"""One-shot, non-trading PMData downloader: first btc5m_hist batch onto the l5-research volume.

Safety scope (this release only):
- imports only the event_data PMData modules (pmdata_fetch, pmdata_cache); no trading/venue code; no git;
- the ONLY manifest it runs is the pinned batch (sha256 below): 10 windows x (l2 + trades) = 20 counted downloads;
- bucket fixed to btc5m_hist; hard cap of 20 counted downloads per run, on top of the quota_buckets.json ceilings;
- refetch is impossible: there is no --allow-refetch flag, and every file with a historical status-200 ledger row
  is REFETCH_BLOCKED (the persistent ledger is seeded from the historical ledger on first run);
- outbound network is restricted in-process to api.pmdata.dev (getaddrinfo/create_connection guards, no proxies);
- PMDATA_API_KEY is read from the environment, sent only as the `api_key` header, never printed/logged/written;
- stops on the first 401/403/429; sha256-verifies every stored file (bytes + sha in ledger and MANIFEST.jsonl);
- skips files already present; prints ONE line `L5_PMDATA_DOWNLOAD {...}` and exits.

Cache layout (local-directory mode, no git push): <cache>/polymarket_us/{type}/{YYYY}/{MM}/{DD}/{slug}.parquet and
<cache>/MANIFEST.jsonl, same layout as the data/pmdata-raw branch.
"""
import datetime as dt
import hashlib
import json
import os
import shutil
import socket
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(HERE, 'event_data'),
           os.path.join(HERE, '..', '..', 'scripts', 'l5_btc5m_eval', 'event_data')):
    if os.path.isfile(os.path.join(_p, 'pmdata_fetch.py')):
        sys.path.insert(0, os.path.abspath(_p))
        break

import pmdata_cache as C   # noqa: E402
import pmdata_fetch as F   # noqa: E402

ALLOWED_HOST = 'api.pmdata.dev'
BUCKET = 'btc5m_hist'
BATCH_CAP = 20
BATCH_FILE = 'batch_btc5m_hist_001.json'
BATCH_SHA256 = 'a4a49304c3354d6c871367d660d2b0935fc5c2f4da8be3acf371042136754d41'
STATE_ROOT = os.environ.get('L5_RESEARCH_ROOT', '/state/l5-research')
EVIDENCE = os.path.join(HERE, '..', '..', 'reports', 'evidence')


def _first(*paths):
    for p in paths:
        if os.path.exists(p):
            return os.path.abspath(p)
    return os.path.abspath(paths[0])


DEFAULTS = dict(
    cache_root=os.path.join(STATE_ROOT, 'pmdata'),
    batch=_first(os.path.join(HERE, BATCH_FILE)),
    historical_ledger=_first(os.path.join(HERE, 'historical_ledger.jsonl'),
                             os.path.join(EVIDENCE, 'pmdata_20261206', 'download_ledger.jsonl')),
    quota_config=_first(os.path.join(HERE, 'event_data', 'quota_buckets.json'), F.DEFAULT_QUOTA),
)


class GuardError(RuntimeError):
    pass


# ---------------------------------------------------------------- network guard
_orig_getaddrinfo = socket.getaddrinfo
_orig_create_connection = socket.create_connection


def _host_ok(host):
    if isinstance(host, bytes):
        host = host.decode('ascii', 'replace')
    return isinstance(host, str) and host.rstrip('.').lower() == ALLOWED_HOST


def install_network_guard():
    def getaddrinfo(host, *a, **k):
        if not _host_ok(host):
            raise GuardError('network guard: host not allowed')
        return _orig_getaddrinfo(host, *a, **k)

    def create_connection(address, *a, **k):
        if not _host_ok(address[0]):
            raise GuardError('network guard: host not allowed')
        return _orig_create_connection(address, *a, **k)

    socket.getaddrinfo = getaddrinfo
    socket.create_connection = create_connection


# ---------------------------------------------------------------- http (no proxies, pmdata only)
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def make_get(opener=_OPENER):
    def get(url, headers, timeout=60):
        if urllib.request.urlparse(url).hostname != ALLOWED_HOST or not url.startswith('https://'):
            raise GuardError('refusing non-pmdata url')
        req = urllib.request.Request(url, headers=headers)
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            try:
                return e.code, e.read()
            except Exception:
                return e.code, b''
    return get


def capped_get(get, cap=BATCH_CAP):
    """Wrap get(): refuse any request once `cap` status-200 responses were received in this run."""
    state = dict(ok=0, requests=0)

    def wrapped(url, headers, timeout=60):
        if state['ok'] >= cap:
            raise GuardError('batch cap reached')
        state['requests'] += 1
        st, body = get(url, headers, timeout)
        if st == 200:
            state['ok'] += 1
        return st, body
    wrapped.state = state
    return wrapped


# ---------------------------------------------------------------- local-directory cache (no git)
def local_put(file, kind, date, slug, sha256, url=None, fetched_utc=None, ledger_row_id=None, refetch=False,
              root=None, **_):
    got = C.sha256_file(file)
    if got != sha256:
        raise C.CacheError('sha256 mismatch')
    prev = C._find(C.read_manifest(root), kind, date, slug)
    if prev:
        if prev['sha256'] != sha256:
            raise C.CacheError('different content already cached for %s %s %s' % (kind, date, slug))
        return dict(prev, dedup=True, pushed=None)
    dst = os.path.join(root, C.rel_path(kind, date, slug))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(file, dst + '.part')
    os.replace(dst + '.part', dst)
    if C.sha256_file(dst) != sha256:
        os.remove(dst)
        raise C.CacheError('sha256 mismatch after store')
    row = dict(url=url, type=kind, date=date, slug=slug, bytes=os.path.getsize(dst), sha256=sha256,
               fetched_utc=fetched_utc, ledger_row_id=ledger_row_id)
    if refetch:
        row['refetch'] = True
    assert not any(k.lower() in F.FORBIDDEN_KEYS for k in row)
    with open(os.path.join(root, C.MANIFEST), 'a') as fh:
        fh.write(json.dumps(row, sort_keys=True) + '\n')
        fh.flush()
        os.fsync(fh.fileno())
    return dict(row, dedup=False, pushed=False, local_path=dst)


# ---------------------------------------------------------------- ledger seeding / batch pinning
def seed_ledger(path, historical):
    """First run: copy the historical ledger verbatim. Later runs: require every historical status-200 row."""
    with open(historical) as fh:
        hist = [json.loads(x) for x in fh if x.strip()]
    if not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.seed'
        shutil.copyfile(historical, tmp)
        os.replace(tmp, path)
        seeded = True
    else:
        seeded = False
    led = F.Ledger(path)
    have = {(r.get('type'), r.get('date'), r.get('slug')) for r in led.rows if r.get('status') == 200}
    need = {(r.get('type'), r.get('date'), r.get('slug')) for r in hist if r.get('status') == 200}
    if not need <= have:
        raise GuardError('persistent ledger is missing historical status-200 rows')
    return led, seeded, len(need)


def load_batch(path):
    with open(path, 'rb') as fh:
        raw = fh.read()
    if hashlib.sha256(raw).hexdigest() != BATCH_SHA256:
        raise GuardError('manifest is not the pinned batch')
    m = json.loads(raw)
    if len(m) * 2 > BATCH_CAP:
        raise GuardError('batch exceeds cap')
    return m


def _summary(s, quota, extra):
    rep = quota.report()
    out = dict(counted=s.get('counted_spent', 0) if s else 0,
               skipped=(s['cached'] + s['cached_branch'] + s['refetch_blocked']) if s else 0,
               cached=s['cached'] if s else 0, refetch_blocked=s['refetch_blocked'] if s else 0,
               refused=s['refused'] if s else 0, stop=s['stop'] if s else None,
               failures=dict(not_found=s['not_found'], gone_410=s['gone_410'], neterr=s['neterr'],
                             other=s['other']) if s else {},
               buckets={b: dict(used=v['used'], left=v['left']) for b, v in rep['buckets'].items()},
               global_used=rep['global_used'], global_left=rep['global_left'])
    out.update(extra)
    return out


def main(argv=None, get=None, env=None, cache_root=None, batch=None, historical_ledger=None, quota_config=None,
         out=sys.stdout, guard=True):
    argv = sys.argv[1:] if argv is None else argv
    if argv:
        print('L5_PMDATA_DOWNLOAD ' + json.dumps(dict(error='no_arguments_accepted')), file=out)
        return 2
    env = os.environ if env is None else env
    cache_root = cache_root or DEFAULTS['cache_root']
    batch = batch or DEFAULTS['batch']
    historical_ledger = historical_ledger or DEFAULTS['historical_ledger']
    quota_config = quota_config or DEFAULTS['quota_config']
    ledger_path = os.path.join(cache_root, 'download_ledger.jsonl')
    key = env.get(F.KEY_ENV) or ''
    extra = dict(utc=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'), bucket=BUCKET,
                 batch=os.path.basename(batch), batch_cap=BATCH_CAP, key_present=bool(key))
    if guard:
        install_network_guard()
    try:
        manifest = load_batch(batch)
        os.makedirs(cache_root, exist_ok=True)
        ledger, seeded, hist200 = seed_ledger(ledger_path, historical_ledger)
        extra.update(ledger_seeded=seeded, historical_200=hist200)
        quota = F.Quota(ledger, F.load_quota(quota_config))
        if not key:
            raise GuardError('PMDATA_API_KEY not set')
        # pre-flight: plan the run against a scratch quota (no requests, no ledger writes)
        plan_q = F.Quota(ledger, quota.cfg)
        plan = F.run(manifest, BUCKET, ledger, plan_q, cache_root, allow_refetch=False, dry_run=True,
                     get=None, log=lambda *_: None, put=local_put, use_branch=False)
        if plan['counted_planned'] > BATCH_CAP:
            raise GuardError('planned downloads exceed batch cap')
        extra['planned'] = plan['counted_planned']
        headers = {'User-Agent': 'research-client/1.0', 'api_key': key}
        g = capped_get(get or make_get())
        n0 = len(ledger.rows)
        s = F.run(manifest, BUCKET, ledger, quota, cache_root, allow_refetch=False, dry_run=False, get=g,
                  headers=headers, log=lambda *_: None, put=local_put, use_branch=False)
        new = ledger.rows[n0:]
        extra['bytes'] = sum(r.get('bytes', 0) for r in new if r.get('status') == 200)
        extra['requests'] = g.state['requests']
        extra['files'] = [dict(type=r['type'], slug=r['slug'], status=r['status'], bytes=r.get('bytes'),
                               sha256=r.get('sha256')) for r in new]
        res = _summary(s, quota, extra)
        rc = 3 if s['stop'] in ('KEY_NOT_AVAILABLE', 'RATE_LIMITED') else (4 if s['stop'] else 0)
    except (GuardError, C.CacheError, OSError, ValueError) as e:
        extra['error'] = type(e).__name__ + ': ' + str(e)
        try:
            res = _summary(None, quota, extra)        # noqa: F821
        except NameError:
            res = dict(extra)
        rc = 5
    line = 'L5_PMDATA_DOWNLOAD ' + json.dumps(res, sort_keys=True)
    if key:
        assert key not in line
    print(line, file=out)
    return rc


if __name__ == '__main__':
    sys.exit(main())
