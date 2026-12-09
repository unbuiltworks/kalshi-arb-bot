"""Recorder /freshness endpoint: contract with the BTC5m lane gate, fail closed."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from src import pmus_ws_evidence_recorder as rec
from tests.fixtures import l5_btc5m_recorder_gate_e5f637c6 as gate

SLUG = "btc-updown-5m-1765300000"
NOW = 1_765_300_100.0


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv(rec.FRESHNESS_ENV, "ON")
    monkeypatch.delenv(rec.FRESHNESS_TOKEN_ENV, raising=False)
    rec._LIVE_FRESHNESS["snap"] = None
    yield
    rec._LIVE_FRESHNESS["snap"] = None


def _state(ladder_t=None, n=3):
    s = {"trades": [{"t": NOW - 5, "px": "0.5"}], "book_updates": 7,
         "bbo_history": [{"t": NOW - 2, "bid": "0.49", "ask": "0.51"}]}
    if ladder_t is not None:
        s["ladder_history"] = [{"t": ladder_t - i, "bids": [["0.49", "10"]],
                                "asks": []} for i in range(n)]
    return {SLUG: s}


def _publish(state, subs=(SLUG,), connected=True, at=NOW):
    rec.publish_live_freshness(state, list(subs), connected, at)


def _get(qs="", auth=None, now=NOW):
    code, blob = rec.freshness_http(rec.FRESHNESS_HTTP_PATH + qs, auth, now)
    return code, (json.loads(blob) if blob else None)


def _client(body, market=SLUG, now=NOW):
    env = {gate.GATE_ENV: "ON", gate.URL_ENV: "http://x/freshness"}
    return gate.check(market, now=now, env=env, fetch=lambda _u: body)


def test_fresh_pass_and_contract_fields():
    _publish(_state(ladder_t=NOW - 10))
    code, body = _get()
    assert code == 200
    assert body["markets"] == {SLUG: [{"t": NOW - 10}]}
    assert body["forced_window_subscribe"] == [SLUG]
    assert body["now"] == NOW and body["connected"] is True
    pm = body["per_market"][SLUG]
    assert pm["subscribed"] is True and pm["last_ladder_age_s"] == 10.0
    assert pm["ladder_rows"] == 3 and pm["last_trade_age_s"] == 5.0
    assert pm["last_book_age_s"] == 2.0 and pm["book_updates"] == 7
    v = _client(body)
    assert v["ok"] is True and v["age_s"] == 10.0


def test_no_private_fields_exposed():
    _publish(_state(ladder_t=NOW - 10))
    _, body = _get()
    blob = json.dumps(body)
    for bad in ("0.49", "0.51", "bids", "asks", "order_id", "account",
                "token", "secret", "px"):
        assert bad not in blob, bad
    assert set(body["per_market"][SLUG]) == {
        "market", "subscribed", "last_ladder_t", "last_ladder_age_s",
        "ladder_rows", "last_book_t", "last_book_age_s", "book_updates",
        "last_trade_age_s", "trade_rows"}


def test_unknown_market_not_fresh():
    _publish(_state(ladder_t=NOW - 10))
    code, body = _get("?market=btc-updown-5m-999")
    assert code == 200 and body["markets"] == {}
    assert body["forced_window_subscribe"] == []
    assert _client(body, "btc-updown-5m-999")["why"] == "MARKET_NOT_ON_TAPE"
    _, full = _get()
    assert _client(full, "btc-updown-5m-999")["ok"] is False


def test_market_filter_is_market_specific():
    st = _state(ladder_t=NOW - 10)
    st["other"] = {"ladder_history": [{"t": NOW - 1}]}
    _publish(st, subs=(SLUG, "other"))
    _, body = _get("?market=" + SLUG)
    assert list(body["markets"]) == [SLUG]
    assert body["forced_window_subscribe"] == [SLUG]


def test_stale_tape_not_fresh():
    _publish(_state(ladder_t=NOW - 300))
    code, body = _get()
    assert code == 200
    v = _client(body)
    assert v["ok"] is False and v["why"] == "TAPE_STALE"


def test_not_connected_is_503():
    _publish(_state(ladder_t=NOW - 1), connected=False)
    code, body = _get()
    assert code == 503 and body["why"] == "RECORDER_NOT_CONNECTED"
    assert "markets" not in body
    assert _client(body)["ok"] is False


def test_no_snapshot_is_503():
    code, body = _get()
    assert code == 503 and body["why"] == "NO_SNAPSHOT"
    assert _client(body)["ok"] is False


def test_old_snapshot_is_503():
    _publish(_state(ladder_t=NOW - 1), at=NOW - 200)
    code, body = _get()
    assert code == 503 and body["why"] == "SNAPSHOT_STALE"


def test_internal_error_is_503(monkeypatch):
    _publish(_state(ladder_t=NOW - 1))

    def boom(*_a, **_k):
        raise RuntimeError("x")
    monkeypatch.setattr(rec, "freshness_response", boom)
    code, body = _get()
    assert code == 503 and body["why"].startswith("INTERNAL_ERROR")
    assert _client(body)["ok"] is False


def test_corrupt_snapshot_fails_closed():
    rec._LIVE_FRESHNESS["snap"] = {"published_at": NOW, "connected": True,
                                   "per_market": "garbage"}
    code, _ = _get()
    assert code == 503


def test_disabled_is_404(monkeypatch):
    monkeypatch.delenv(rec.FRESHNESS_ENV)
    _publish(_state(ladder_t=NOW - 1))
    assert rec._LIVE_FRESHNESS["snap"] is None
    assert _get()[0] == 404


def test_token_required_when_set(monkeypatch):
    monkeypatch.setenv(rec.FRESHNESS_TOKEN_ENV, "s3cret")
    _publish(_state(ladder_t=NOW - 1))
    assert _get()[0] == 401
    assert _get(auth="Bearer wrong")[0] == 401
    assert _get(auth="Bearer s3cret")[0] == 200


def _serve(tmp_path):
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    s.close()
    return rec.serve_status_doc(Path(tmp_path), port), port


def test_end_to_end_http_real_client(tmp_path):
    """The lane client's own fetch+evaluate against the real HTTP server."""
    import time as _t
    now = _t.time()
    st = {SLUG: {"ladder_history": [{"t": now - 3}], "trades": [],
                 "bbo_history": [{"t": now - 3}]}}
    rec.publish_live_freshness(st, [SLUG], True, now)
    srv, port = _serve(tmp_path)
    assert srv is not None
    try:
        url = "http://127.0.0.1:%d%s?market=%s" % (
            port, rec.FRESHNESS_HTTP_PATH, SLUG)
        env = {gate.GATE_ENV: "ON", gate.URL_ENV: url}
        v = gate.check(SLUG, env=env)
        assert v["ok"] is True, v
        assert gate.check("nope", env=env)["ok"] is False
        # POST is not served
        req = urllib.request.Request(url, data=b"x", method="POST")
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(req, timeout=3)
        assert ei.value.code == 501
        # disconnected -> 503 -> client FETCH_FAILED
        rec.publish_live_freshness(st, [SLUG], False, now)
        v = gate.check(SLUG, env=env)
        assert v["ok"] is False and v["why"].startswith("FETCH_FAILED")
    finally:
        srv.shutdown()
