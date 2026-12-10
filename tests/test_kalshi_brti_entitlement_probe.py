import asyncio
import json
import re

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import src.kalshi_brti_entitlement_probe as p

FAKE_KEY_ID = "KEYID-SECRET-1234"


class Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._b = body

    def json(self):
        return self._b


class FakeClient:
    def __init__(self, status=200, body=None):
        self.calls = []
        self.status = status
        self.body = body if body is not None else {"payload": [{"value": "97000.12", "time": 1}]}

    async def request(self, method, path, **kw):
        self.calls.append((method, path, kw))
        return Resp(self.status, self.body)


@pytest.mark.parametrize("m,path", [
    ("POST", p.ALLOWED_PATH),
    ("DELETE", p.ALLOWED_PATH),
    ("GET", "/trade-api/v2/portfolio/balance"),
    ("GET", "/trade-api/v2/portfolio/orders"),
    ("POST", "/trade-api/v2/portfolio/orders"),
    ("GET", "/trade-api/v2/cfbenchmarks/values/../../portfolio/balance"),
    ("GET", "/trade-api/v2/cfbenchmarks/history/values"),
])
def test_allowlist_refuses(m, path):
    with pytest.raises(p.ProbeRefused):
        p.check_request(m, path)


def test_rest_probe_only_get_allowlisted_path():
    c = FakeClient()
    out = asyncio.run(p.rest_probe(c))
    assert c.calls == [("GET", p.ALLOWED_PATH, {"params": {"id": "BRTI"}})]
    assert out["status"] == 200 and out["value"] == 97000.12


def test_source_has_no_order_or_portfolio_calls():
    src = open(p.__file__).read()
    assert "portfolio" not in src
    assert not re.search(r"\.(post|delete|put)\(", src)
    assert '"POST"' not in src and '"DELETE"' not in src


def test_default_off(monkeypatch):
    monkeypatch.delenv("KALSHI_BRTI_PROBE", raising=False)
    r = asyncio.run(p.main_async())
    assert r["skipped"] and "rest" not in r


def test_no_secrets_in_output(monkeypatch, capsys):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    class C(FakeClient):
        def __init__(self, base_url=None):
            super().__init__(status=401, body={"account_id": "ACCT-9", "balance": 123})
            self._private_key = key
            self.api_key_id = FAKE_KEY_ID

        async def close(self):
            pass

    import src.auth as auth
    monkeypatch.setattr(auth, "KalshiClient", C)
    monkeypatch.setenv("KALSHI_BRTI_PROBE", "1")
    p.main()
    out = capsys.readouterr().out
    rep = json.loads(out)
    assert rep["rest"]["status"] == 401
    for bad in (FAKE_KEY_ID, "ACCT-9", "balance", "KALSHI-ACCESS", "SIGNATURE", "BEGIN"):
        assert bad not in out


def test_exception_reports_type_only(monkeypatch, capsys):
    class Boom(FakeClient):
        async def request(self, *a, **k):
            raise ValueError("-----BEGIN PRIVATE KEY----- leaked")
    out = asyncio.run(p.rest_probe(Boom()))
    assert out["error"] == "ValueError" and "BEGIN" not in json.dumps(out)


def test_ws_probe_subscribes_only_brti_and_logs_no_headers():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sent = []
    seen_headers = {}
    msgs = [json.dumps({"type": "subscribed", "msg": {"sid": 1}}),
            json.dumps({"type": "cfbenchmarks_value", "msg": {"index_id": "BRTI", "received_at": 1,
                        "data": json.dumps({"value": "97001.5", "time": 1})}})]

    class WS:
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def send(self, s): sent.append(json.loads(s))
        async def recv(self):
            if msgs:
                return msgs.pop(0)
            await asyncio.sleep(10)

    def connect(url, additional_headers):
        seen_headers.update(additional_headers)
        assert url == p.PROD_WS
        return WS()

    out = asyncio.run(p.ws_probe(key, FAKE_KEY_ID, 0.3, connect=connect))
    assert sent == [{"id": 1, "cmd": "subscribe",
                     "params": {"channels": ["cfbenchmarks_value"], "index_ids": ["BRTI"]}}]
    assert out["ticks"] == 1 and out["last_value"] == 97001.5
    s = json.dumps(out)
    assert FAKE_KEY_ID not in s and seen_headers["KALSHI-ACCESS-SIGNATURE"] not in s
