import json
import pmdata_fetch as F

MANIFEST = [dict(market_slug='cpc-btc-updown-5m-2026-11-%02d-1200z' % d, date='2026-11-%02d' % d) for d in (8, 9, 10)]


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


def _setup(tmp_path):
    return F.Ledger(str(tmp_path / 'ledger.jsonl')), str(tmp_path / 'data')


def test_budget_cap_and_ledger_persist_across_runs(tmp_path, monkeypatch):
    monkeypatch.setenv(F.KEY_ENV, 'secret-key-value-123')
    ledger, out = _setup(tmp_path)
    http = FakeHTTP()
    s = F.run(MANIFEST, out, ledger, cap=3, get=http, sleep=lambda s: None, log=lambda *a: None)
    assert s['fetched'] == 3 and s['stop'] == 'CAP_REACHED' and ledger.downloads() == 3
    assert all(h.get('api_key') == 'secret-key-value-123' for _u, h in http.calls)   # sent in the header ...
    text = (tmp_path / 'ledger.jsonl').read_text()
    assert 'secret-key-value-123' not in text and 'api_key' not in text              # ... never stored
    rows = [json.loads(x) for x in text.splitlines()]
    assert {r['type'] for r in rows} == {'l2', 'trades'} and all(len(r['sha256']) == 64 for r in rows)
    # second run: cached files are not re-fetched, the cap is on the ledger total
    ledger2 = F.Ledger(str(tmp_path / 'ledger.jsonl'))
    http2 = FakeHTTP()
    s2 = F.run(MANIFEST, out, ledger2, cap=4, get=http2, sleep=lambda s: None, log=lambda *a: None)
    assert s2['cached'] == 3 and s2['fetched'] == 1 and ledger2.downloads() == 4 and len(http2.calls) == 1


def test_401_stops_immediately(tmp_path, monkeypatch):
    monkeypatch.delenv(F.KEY_ENV, raising=False)
    ledger, out = _setup(tmp_path)
    http = FakeHTTP(default=401)
    msgs = []
    s = F.run(MANIFEST, out, ledger, cap=80, get=http, sleep=lambda s: None, log=msgs.append)
    assert s['stop'] == 'KEY_NOT_AVAILABLE' and len(http.calls) == 1 and ledger.downloads() == 0
    assert 'api_key' not in http.calls[0][1]
    assert any('key not available' in m for m in msgs)
    assert F.probe('x', '2026-11-10', out, ledger, get=FakeHTTP(default=403))[0] == 'KEY_NOT_AVAILABLE'


def test_404_costs_nothing_and_skips_trades(tmp_path):
    ledger, out = _setup(tmp_path)
    http = FakeHTTP(status_by_type={'l2': 404})
    s = F.run(MANIFEST, out, ledger, cap=80, get=http, sleep=lambda s: None, log=lambda *a: None)
    assert s['not_found'] == 3 and ledger.downloads() == 0
    assert all('/l2/' in u for u, _h in http.calls)          # no trades request after a missing book


def test_trades_404_keeps_l2_and_network_retry(tmp_path):
    ledger, out = _setup(tmp_path)
    http = FakeHTTP(status_by_type={'trades': 404}, fail_first=2)
    s = F.run(MANIFEST[:1], out, ledger, cap=80, get=http, sleep=lambda s: None, log=lambda *a: None)
    assert s['fetched'] == 1 and s['not_found'] == 1 and ledger.downloads() == 1
    assert F.url_for('l2', '2026-11-08', 'abc') == 'https://api.pmdata.dev/v1/polymarket_us/l2/2026/11/08/abc.parquet'
