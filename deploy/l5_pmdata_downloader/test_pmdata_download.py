import hashlib
import io
import json
import os
import socket
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pmdata_download as D  # noqa: E402

KEY = 'sk-test-SECRET-value-123'
HIST = D.DEFAULTS['historical_ledger']


class FakeHTTP:
    def __init__(self, status=200):
        self.status, self.calls = status, []

    def __call__(self, url, headers, timeout=60):
        self.calls.append((url, dict(headers)))
        st = self.status(url) if callable(self.status) else self.status
        return st, (b'PAR1' + url.encode() + b'PAR1') if st == 200 else b'err'


def run(tmp_path, http, **kw):
    out = io.StringIO()
    kw.setdefault('env', {'PMDATA_API_KEY': KEY})
    rc = D.main([], get=http, cache_root=str(tmp_path / 'pmdata'), out=out, guard=False, **kw)
    lines = out.getvalue().strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith('L5_PMDATA_DOWNLOAD ')
    return rc, json.loads(lines[0].split(' ', 1)[1]), out.getvalue()


def all_files_text(root):
    t = ''
    for dp, _, fn in os.walk(root):
        for f in fn:
            with open(os.path.join(dp, f), 'rb') as fh:
                t += fh.read().decode('latin-1')
    return t


def test_batch_is_pinned_and_twenty():
    m = D.load_batch(D.DEFAULTS['batch'])
    assert len(m) == 10 and len({e['market_slug'] for e in m}) == 10
    assert all(e['date'] <= '2026-11-15' for e in m)


def test_first_run_20_counted_sha_verified_then_idempotent(tmp_path):
    http = FakeHTTP()
    rc, s, _ = run(tmp_path, http)
    assert rc == 0 and s['counted'] == 20 and len(http.calls) == 20
    assert s['buckets']['btc5m_hist'] == dict(used=20, left=60)
    assert s['ledger_seeded'] and s['historical_200'] == 360
    root = tmp_path / 'pmdata'
    man = [json.loads(x) for x in open(root / 'MANIFEST.jsonl')]
    assert len(man) == 20
    for r in man:
        p = root / 'polymarket_us' / r['type'] / r['date'].replace('-', '/') / (r['slug'] + '.parquet')
        assert hashlib.sha256(p.read_bytes()).hexdigest() == r['sha256'] and p.stat().st_size == r['bytes']
    http2 = FakeHTTP()
    rc, s, _ = run(tmp_path, http2)
    assert rc == 0 and s['counted'] == 0 and http2.calls == [] and s['skipped'] == 20


def test_key_never_logged_or_written(tmp_path):
    http = FakeHTTP()
    _, _, text = run(tmp_path, http)
    assert KEY not in text
    assert all(h.get('api_key') == KEY for _, h in http.calls)
    assert all(u.startswith('https://api.pmdata.dev/') for u, _ in http.calls)
    assert KEY not in all_files_text(tmp_path)


def test_historical_files_are_refetch_blocked(tmp_path, monkeypatch):
    hist = [json.loads(x) for x in open(HIST)]
    r200 = [r for r in hist if r.get('status') == 200 and r['type'] == 'l2'][:3]
    batch = [dict(market_slug=r['slug'], date=r['date']) for r in r200]
    p = tmp_path / 'b.json'
    raw = json.dumps(batch).encode()
    p.write_bytes(raw)
    monkeypatch.setattr(D, 'BATCH_SHA256', hashlib.sha256(raw).hexdigest())
    http = FakeHTTP()
    rc, s, _ = run(tmp_path, http, batch=str(p))
    assert http.calls == [] and s['counted'] == 0 and s['refetch_blocked'] == 3


def test_other_manifest_refused(tmp_path):
    p = tmp_path / 'other.json'
    p.write_text('[{"market_slug": "x", "date": "2026-11-10"}]')
    http = FakeHTTP()
    rc, s, _ = run(tmp_path, http, batch=str(p))
    assert rc == 5 and 'pinned' in s['error'] and http.calls == []


def test_no_cli_args_accepted_so_no_refetch_flag(tmp_path):
    out = io.StringIO()
    assert D.main(['--allow-refetch'], out=out, guard=False) == 2
    assert 'allow_refetch' not in D.main.__code__.co_varnames


def test_quota_refusal(tmp_path):
    q = tmp_path / 'q.json'
    q.write_text(json.dumps(dict(global_cap=289, buckets=dict(btc5m_hist=5))))
    http = FakeHTTP()
    rc, s, _ = run(tmp_path, http, quota_config=str(q))
    assert s['counted'] == 5 and s['refused'] == 1 and len(http.calls) == 5 and rc == 4


def test_batch_cap_20_enforced(tmp_path, monkeypatch):
    m = json.load(open(D.DEFAULTS['batch']))
    big = m + [dict(market_slug='cpc-btc-updown-5m-2026-11-15-0105z', date='2026-11-15')]
    raw = json.dumps(big).encode()
    p = tmp_path / 'big.json'
    p.write_bytes(raw)
    monkeypatch.setattr(D, 'BATCH_SHA256', hashlib.sha256(raw).hexdigest())
    http = FakeHTTP()
    rc, s, _ = run(tmp_path, http, batch=str(p))
    assert rc == 5 and http.calls == [] and 'cap' in s['error']
    g = D.capped_get(FakeHTTP(), cap=20)
    for _ in range(20):
        g('https://api.pmdata.dev/x', {})
    with pytest.raises(D.GuardError):
        g('https://api.pmdata.dev/x', {})


@pytest.mark.parametrize('st,stop', [(401, 'KEY_NOT_AVAILABLE'), (403, 'KEY_NOT_AVAILABLE'), (429, 'RATE_LIMITED')])
def test_stop_on_first_auth_or_rate_error(tmp_path, st, stop):
    http = FakeHTTP(st)
    rc, s, _ = run(tmp_path, http)
    assert len(http.calls) == 1 and s['stop'] == stop and s['counted'] == 0 and rc == 3


def test_missing_key_makes_no_request(tmp_path):
    http = FakeHTTP()
    rc, s, _ = run(tmp_path, http, env={})
    assert rc == 5 and http.calls == [] and s['key_present'] is False


def test_network_guard_blocks_other_hosts(monkeypatch):
    seen = []
    monkeypatch.setattr(D, '_orig_getaddrinfo', lambda h, *a, **k: seen.append(h) or [])
    monkeypatch.setattr(D, '_orig_create_connection', lambda a, *x, **k: seen.append(a[0]))
    monkeypatch.setattr(socket, 'getaddrinfo', socket.getaddrinfo)
    monkeypatch.setattr(socket, 'create_connection', socket.create_connection)
    D.install_network_guard()
    for h in ('example.com', 'github.com', 'public-data.pmdata.dev', 'api.pmdata.dev.evil.com', '127.0.0.1'):
        with pytest.raises(D.GuardError):
            socket.getaddrinfo(h, 443)
        with pytest.raises(D.GuardError):
            socket.create_connection((h, 443))
    socket.getaddrinfo('api.pmdata.dev', 443)
    socket.create_connection(('api.pmdata.dev', 443))
    assert seen == ['api.pmdata.dev', 'api.pmdata.dev']
    with pytest.raises(D.GuardError):
        D.make_get()('https://example.com/x', {})


def test_image_copies_only_pmdata_files():
    with open(os.path.join(HERE, 'Dockerfile')) as fh:
        srcs = [l.split()[1] for l in fh if l.startswith('COPY')]
    assert sorted(os.path.basename(s) for s in srcs) == sorted([
        'pmdata_fetch.py', 'pmdata_cache.py', 'quota_buckets.json', 'download_ledger.jsonl',
        'batch_btc5m_hist_001.json', 'pmdata_download.py'])
    assert json.load(open(os.path.join(HERE, 'railway.json')))['deploy']['restartPolicyType'] == 'NEVER'
