"""Recorder /freshness endpoint: per-market write-time freshness, fail closed.

Deterministic: every tracker uses an injected clock.
"""
from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from src import pmus_ws_evidence_recorder as rec
from tests.fixtures import l5_btc5m_recorder_gate_e5f637c6 as gate

SLUG = "btc-updown-5m-1765300000"
T0 = 1_765_300_000.0


class Clock:
    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t


def _book(slug=SLUG):
    return {"market_data_snapshot": {
        "market_slug": slug,
        "bids": [{"px": {"value": "0.49"}, "qty": "10"}],
        "asks": [{"px": {"value": "0.51"}, "qty": "12"}]}}


def _trade(slug=SLUG):
    return {"trade": {"market_slug": slug, "price": "0.5", "qty": "1",
                      "side": "BUY"}}


def _ladder_state(t, n=3, slug=SLUG):
    return {slug: {"ladder_history": [{"t": t - n + 1 + i} for i in range(n)]}}


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv(rec.FRESHNESS_ENV, "ON")
    monkeypatch.delenv(rec.FRESHNESS_TOKEN_ENV, raising=False)


@pytest.fixture
def clk():
    return Clock()


@pytest.fixture
def tr(clk):
    t = rec.FreshnessTracker(clock=clk)
    t.set_connected(True)
    t.set_subscribed([SLUG])
    return t


def _get(tr, qs="", auth=None):
    code, blob = rec.freshness_http(rec.FRESHNESS_HTTP_PATH + qs, auth, tr)
    return code, (json.loads(blob) if blob else None)


def _client(body, now, market=SLUG):
    env = {gate.GATE_ENV: "ON", gate.URL_ENV: "http://x/freshness"}
    return gate.check(market, now=now, env=env, fetch=lambda _u: body)


def test_fresh_pass_and_contract_fields(tr, clk):
    tr.note_frame(_book(), True, _ladder_state(T0))
    tr.note_frame(_trade(), True)
    clk.t = T0 + 10
    code, body = _get(tr)
    assert code == 200 and body["now"] == T0 + 10 and body["connected"]
    assert body["markets"] == {SLUG: [{"t": T0}]}
    assert body["forced_window_subscribe"] == [SLUG]
    pm = body["per_market"][SLUG]
    assert pm["fresh"] is True and pm["why"] is None and pm["subscribed"]
    assert pm["last_book_age_s"] == 10.0 and pm["last_ladder_age_s"] == 10.0
    assert pm["ladder_rows"] == 3 and pm["book_updates"] == 1
    assert pm["last_trade_age_s"] == 10.0 and pm["trade_rows"] == 1
    v = _client(body, clk.t)
    assert v["ok"] is True and v["age_s"] == 10.0


def test_no_private_fields_exposed(tr):
    tr.note_frame(_book(), True, _ladder_state(T0))
    _, body = _get(tr)
    blob = json.dumps(body)
    for bad in ("0.49", "0.51", "bids", "asks", "order_id", "account",
                "token", "secret", "px"):
        assert bad not in blob, bad


def test_newly_subscribed_not_fresh_until_first_book(tr, clk):
    code, body = _get(tr)
    assert code == 200
    pm = body["per_market"][SLUG]
    assert pm["subscribed"] and pm["fresh"] is False and pm["why"] == "NO_BOOK"
    assert body["markets"] == {} and body["forced_window_subscribe"] == []
    assert _client(body, clk.t)["why"] == "MARKET_NOT_ON_TAPE"
    tr.note_frame(_trade(), True)           # a trade is not a book
    assert _get(tr)[1]["per_market"][SLUG]["why"] == "NO_BOOK"
    tr.note_frame(_book(), True, _ladder_state(T0))
    assert _get(tr)[1]["per_market"][SLUG]["fresh"] is True


def test_fresh_to_stale_without_refresh(tr, clk):
    tr.note_frame(_book(), True, _ladder_state(T0))
    clk.t = T0 + 120
    assert _get(tr)[1]["per_market"][SLUG]["fresh"] is True
    clk.t = T0 + 121                        # no new frame, only time
    _, body = _get(tr)
    pm = body["per_market"][SLUG]
    assert pm["fresh"] is False and pm["why"] == "BOOK_STALE"
    assert pm["last_book_age_s"] == 121.0
    assert body["forced_window_subscribe"] == []
    assert _client(body, clk.t)["why"] == "TAPE_STALE"


def test_unknown_market_not_fresh(tr, clk):
    tr.note_frame(_book(), True, _ladder_state(T0))
    code, body = _get(tr, "?market=btc-updown-5m-999")
    assert code == 200 and body["markets"] == {} and body["per_market"] == {}
    assert _client(body, clk.t, "btc-updown-5m-999")["why"] == \
        "MARKET_NOT_ON_TAPE"
    assert _client(_get(tr)[1], clk.t, "btc-updown-5m-999")["ok"] is False


def test_market_filter_is_market_specific(tr):
    tr.set_subscribed([SLUG, "other"])
    tr.note_frame(_book(), True, _ladder_state(T0))
    tr.note_frame(_book("other"), True, _ladder_state(T0, slug="other"))
    _, body = _get(tr, "?market=" + SLUG)
    assert list(body["markets"]) == [SLUG] and list(body["per_market"]) == [SLUG]


def test_unsubscribed_market_not_in_forced(tr):
    tr.note_frame(_book("other"), True, _ladder_state(T0, slug="other"))
    pm = _get(tr)[1]["per_market"]["other"]
    assert pm["fresh"] is False and pm["why"] == "NOT_SUBSCRIBED"


def test_failed_write_not_fresh_until_next_success(tr, clk):
    tr.note_frame(_book(), True, _ladder_state(T0))
    clk.t = T0 + 5
    tr.note_frame(_book(), False, _ladder_state(T0 + 5))
    _, body = _get(tr)
    pm = body["per_market"][SLUG]
    assert pm["fresh"] is False and pm["why"] == "WRITE_FAILED"
    assert pm["write_failures"] == 1 and pm["write_ok"] is False
    assert body["markets"] == {} and body["forced_window_subscribe"] == []
    assert _client(body, clk.t)["ok"] is False
    clk.t = T0 + 6
    tr.note_frame(_trade(), False)          # any failed write keeps it down
    assert _get(tr)[1]["per_market"][SLUG]["why"] == "WRITE_FAILED"
    tr.note_frame(_book(), True, _ladder_state(T0 + 6))
    _, body = _get(tr)
    assert body["per_market"][SLUG]["fresh"] is True
    assert _client(body, clk.t)["ok"] is True


def test_disconnect_and_reconnect(tr, clk):
    tr.note_frame(_book(), True, _ladder_state(T0))
    tr.set_connected(False)
    code, body = _get(tr)
    assert code == 503 and body["why"] == "RECORDER_NOT_CONNECTED"
    assert "markets" not in body and _client(body, clk.t)["ok"] is False
    tr.set_connected(True)                  # reconnect, book still recent
    assert _get(tr)[1]["per_market"][SLUG]["fresh"] is True
    clk.t = T0 + 200                        # reconnected but no new book
    assert _get(tr)[1]["per_market"][SLUG]["why"] == "BOOK_STALE"
    tr.note_frame(_book(), True, _ladder_state(clk.t))
    assert _get(tr)[1]["per_market"][SLUG]["fresh"] is True


def test_fresh_tracker_starts_disconnected(clk):
    code, body = _get(rec.FreshnessTracker(clock=clk))
    assert code == 503 and body["why"] == "RECORDER_NOT_CONNECTED"


def test_internal_error_is_503(tr, monkeypatch):
    tr.note_frame(_book(), True, _ladder_state(T0))

    def boom(*_a, **_k):
        raise RuntimeError("x")
    monkeypatch.setattr(rec, "freshness_response", boom)
    code, body = _get(tr)
    assert code == 503 and body["why"].startswith("INTERNAL_ERROR")
    assert _client(body, T0)["ok"] is False


def test_note_frame_never_raises(tr):
    tr.note_frame(object(), True, {"x": "garbage"})
    tr.note_frame(_book(), True, {SLUG: "garbage"})


def test_disabled_is_404(tr, monkeypatch):
    monkeypatch.delenv(rec.FRESHNESS_ENV)
    assert _get(tr)[0] == 404


def test_token_required_when_set(tr, monkeypatch):
    monkeypatch.setenv(rec.FRESHNESS_TOKEN_ENV, "s3cret")
    assert _get(tr)[0] == 401
    assert _get(tr, auth="Bearer wrong")[0] == 401
    assert _get(tr, auth="Bearer s3cret")[0] == 200


def test_concurrent_requests_and_writes(tr, clk):
    errors, codes = [], []
    stop = threading.Event()

    def writer():
        i = 0
        while not stop.is_set():
            tr.note_frame(_book(), i % 7 != 0, _ladder_state(T0))
            tr.set_subscribed([SLUG, "s%d" % (i % 5)])
            i += 1

    def reader():
        try:
            for _ in range(300):
                c, b = _get(tr)
                codes.append(c)
                json.dumps(b)
        except Exception as exc:            # noqa: BLE001
            errors.append(exc)
    w = threading.Thread(target=writer)
    w.start()
    rs = [threading.Thread(target=reader) for _ in range(4)]
    for r in rs:
        r.start()
    for r in rs:
        r.join()
    stop.set()
    w.join()
    assert not errors and set(codes) == {200} and len(codes) == 1200


def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_end_to_end_http_real_client(tmp_path, monkeypatch):
    """The lane client's own fetch+evaluate against the real HTTP server."""
    import time as _t
    t = rec.FreshnessTracker(clock=_t.time)
    monkeypatch.setattr(rec, "FRESHNESS", t)
    t.set_connected(True)
    t.set_subscribed([SLUG])
    t.note_frame(_book(), True, _ladder_state(_t.time()))
    port = _port()
    srv = rec.serve_status_doc(Path(tmp_path), port)
    assert srv is not None
    try:
        url = "http://127.0.0.1:%d%s?market=%s" % (
            port, rec.FRESHNESS_HTTP_PATH, SLUG)
        env = {gate.GATE_ENV: "ON", gate.URL_ENV: url}
        v = gate.check(SLUG, env=env)
        assert v["ok"] is True, v
        assert gate.check("nope", env=env)["ok"] is False
        req = urllib.request.Request(url, data=b"x", method="POST")
        with pytest.raises(urllib.error.HTTPError) as ei:
            urllib.request.urlopen(req, timeout=3)
        assert ei.value.code == 501
        t.set_connected(False)
        v = gate.check(SLUG, env=env)
        assert v["ok"] is False and v["why"].startswith("FETCH_FAILED")
    finally:
        srv.shutdown()


def test_append_reports_write_outcome(tmp_path, monkeypatch):
    assert rec.append(Path(tmp_path), {"kind": "x"}) is True
    monkeypatch.setattr(rec, "daily_path",
                        lambda _r, _n=None: Path("/proc/forbidden/x.jsonl"))
    monkeypatch.setattr(rec, "sweep_raw_tapes",
                        lambda _r, **_k: {"deleted": 0})
    assert rec.append(Path(tmp_path), {"kind": "x"}) is False
