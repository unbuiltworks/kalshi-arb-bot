import hashlib
import json
import subprocess

import pytest

import pmdata_cache as C
import pmdata_fetch as F

MANIFEST = [dict(market_slug='cpc-btc-updown-5m-2026-11-%02d-1200z' % d, date='2026-11-%02d' % d) for d in (8, 9, 10)]
SECRET = 'secret-key-value-123'


class FakeHTTP:
    def __init__(self, status_by_type=None, default=200, fail_first=0):
        self.calls = []
        self.status_by_type = status_by_type or {}
        self.default = default
        self.fail_first = fail_first

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        if self.fail_first:
            self.fail_first -= 1
            raise OSError('reset')
        kind = url.split('/polymarket_us/')[1].split('/')[0]
        st = self.status_by_type.get(kind, self.default)
        return st, (b'PAR1' + url.encode() + b'PAR1') if st == 200 else b'{"error":"x"}'


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.delenv(C.PUSH_ENV, raising=False)
    remote = tmp_path / 'remote.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(remote)], check=True)
    root = str(tmp_path / 'cache')
    C.ensure_local(root, remote=str(remote))
    ledger = F.Ledger(str(tmp_path / 'ledger.jsonl'))
    cfg = dict(epoch_utc='2000-01-01T00:00:00+00:00', global_cap=519,
               buckets=dict(own_live_overlay=300, btc5m_hist=160, sports_other=40, reserve=19))
    return dict(tmp=tmp_path, remote=str(remote), root=root, ledger=ledger, cfg=cfg)


def _run(e, manifest=MANIFEST, bucket='btc5m_hist', http=None, cfg=None, **kw):
    q = F.Quota(e['ledger'], cfg or e['cfg'])
    return F.run(manifest, bucket, e['ledger'], q, e['root'], get=http or FakeHTTP(), sleep=lambda s: None,
                 log=lambda *a: None, **kw), q


def test_dedup_cache_hit_never_requests(env):
    s, _ = _run(env)
    assert s['fetched'] == 6 and env['ledger'].downloads() == 6
    http = FakeHTTP()
    s2, _ = _run(env, http=http)
    assert s2['cached'] == 6 and s2['fetched'] == 0 and http.calls == []


def test_dedup_from_data_branch_after_local_loss(env, tmp_path, monkeypatch):
    monkeypatch.setenv(C.PUSH_ENV, '1')          # local bare remote is private by construction
    _run(env)
    root2 = str(tmp_path / 'cache2')             # fresh container: only the branch survives
    C.ensure_local(root2, remote=env['remote'])
    http = FakeHTTP()
    q = F.Quota(env['ledger'], env['cfg'])
    s = F.run(MANIFEST, 'btc5m_hist', env['ledger'], q, root2, get=http, sleep=lambda s: None, log=lambda *a: None)
    assert s['cached_branch'] == 6 and http.calls == []


def test_ledger_200_blocks_refetch_unless_allowed_and_counts_it(env):
    env['ledger'].add(dict(type='l2', date='2026-11-08', slug=MANIFEST[0]['market_slug'], status=200,
                           sha256='0' * 64, utc='2026-12-06T00:00:00+00:00'))
    http = FakeHTTP()
    s, _ = _run(env, manifest=MANIFEST[:1], http=http)
    assert s['refetch_blocked'] == 1 and http.calls == []      # trades skipped too: no book available
    s2, q = _run(env, manifest=MANIFEST[:1], http=http, allow_refetch=True)
    assert s2['refetched'] == 1 and s2['fetched'] == 1
    rows = [r for r in env['ledger'].rows if r.get('counted')]
    assert [r['refetch'] for r in rows] == [True, False] and q.report()['buckets']['btc5m_hist']['used'] == 2


def test_bucket_refusal_and_global_cap(env):
    cfg = dict(env['cfg'], buckets=dict(env['cfg']['buckets'], sports_other=3))
    http = FakeHTTP()
    s, q = _run(env, bucket='sports_other', http=http, cfg=cfg)
    assert s['fetched'] == 3 and s['stop'] == 'QUOTA_REFUSED:BUCKET_CAP' and len(http.calls) == 3
    cfg2 = dict(env['cfg'], global_cap=4)
    s2, _ = _run(env, bucket='btc5m_hist', http=http, cfg=cfg2)
    assert s2['fetched'] == 1 and s2['stop'] == 'QUOTA_REFUSED:GLOBAL_CAP'
    assert F.Quota(env['ledger'], env['cfg']).check('nope') == 'UNKNOWN_BUCKET'


def test_dry_run_plans_without_requests_or_ledger_writes(env):
    http = FakeHTTP()
    cfg = dict(env['cfg'], buckets=dict(env['cfg']['buckets'], reserve=5))
    s, q = _run(env, bucket='reserve', http=http, cfg=cfg, dry_run=True)
    assert http.calls == [] and env['ledger'].rows == []
    assert s['planned_new'] == 5 and s['stop'] == 'QUOTA_REFUSED:BUCKET_CAP' and s['counted_planned'] == 5


def test_failures_logged_but_not_counted(env):
    s, q = _run(env, http=FakeHTTP(default=401))
    assert s['stop'] == 'KEY_NOT_AVAILABLE' and len(env['ledger'].rows) == 1
    assert env['ledger'].rows[0]['counted'] is False and q.report()['global_used'] == 0
    s2, q2 = _run(env, http=FakeHTTP(status_by_type={'l2': 404}))
    assert s2['not_found'] == 3 and q2.report()['global_used'] == 0
    s3, _ = _run(env, manifest=MANIFEST[:1], http=FakeHTTP(fail_first=2))     # network retry
    assert s3['fetched'] == 2


def test_epoch_excludes_historical_rows(env):
    env['ledger'].add(dict(type='l2', date='2026-11-08', slug='x', status=200, counted=True, bucket='reserve',
                           utc='2026-12-06T00:00:00+00:00'))
    cfg = dict(env['cfg'], epoch_utc='2026-12-07T04:58:00+00:00')
    assert F.Quota(env['ledger'], cfg).report()['global_used'] == 0


def test_sha_verified_in_cache(env):
    s, _ = _run(env, manifest=MANIFEST[:1])
    for r in C.read_manifest(env['root']):
        p = C.lookup(r['type'], r['date'], r['slug'], env['root'])['local_path']
        assert hashlib.sha256(open(p, 'rb').read()).hexdigest() == r['sha256']
    bad = env['tmp'] / 'bad.parquet'
    bad.write_bytes(b'PAR1xPAR1')
    with pytest.raises(C.CacheError):
        C.put(str(bad), 'l2', '2026-11-11', 'y', '0' * 64, root=env['root'])


def test_key_sent_only_from_env_and_never_logged(env, monkeypatch, capsys):
    monkeypatch.setenv(F.KEY_ENV, SECRET)
    http = FakeHTTP()
    msgs = []
    q = F.Quota(env['ledger'], env['cfg'])
    F.run(MANIFEST[:1], 'btc5m_hist', env['ledger'], q, env['root'], get=http, sleep=lambda s: None,
          log=msgs.append)
    assert all(h.get('api_key') == SECRET for _u, h in http.calls)
    blob = (env['tmp'] / 'ledger.jsonl').read_text() + open(env['root'] + '/MANIFEST.jsonl').read() + '\n'.join(msgs)
    blob += subprocess.run(['git', '-C', env['root'], 'log', '-p'], capture_output=True, text=True).stdout
    assert SECRET not in blob and 'api_key' not in blob and 'User-Agent' not in blob
    monkeypatch.delenv(F.KEY_ENV)
    assert 'api_key' not in F.headers_from_env()
    with pytest.raises(AssertionError):
        env['ledger'].add(dict(status=200, headers={'x': 1}))
    assert F.url_for('l2', '2026-11-08', 'abc') == 'https://api.pmdata.dev/v1/polymarket_us/l2/2026/11/08/abc.parquet'
