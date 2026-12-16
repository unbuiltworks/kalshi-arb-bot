"""L5_BTC5M_PREFLIGHT_FAST (default OFF): early authenticated-socket book
substitute after the first REST 404, and market resolve from the resource
that answered last. Offline; sleeps are counted, not slept (SIMULATED).
"""
from __future__ import annotations

import pytest

from src import l5_pmus_transport as T
from src import pmus_auth as Q1
from tests import test_l5_missed_window_recovery as MW
from tests.test_l5_missed_window_recovery import creds  # noqa: F401

SLUG = MW.SLUG


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.delenv(T.PREFLIGHT_FAST_ENV, raising=False)
    T._RESOLVE_HINT.clear()
    yield
    T._RESOLVE_HINT.clear()


@pytest.fixture()
def slept(monkeypatch, creds):                                # noqa: F811
    out = []
    monkeypatch.setattr(T, "BOOK_READ_BACKOFF_S", 1.0)
    import time
    monkeypatch.setattr(time, "sleep", lambda s: out.append(s))
    return out


def run(book_status, socket):
    t = MW.tp(book_status, socket)
    try:
        rep = t.preflight()
    except T.PreflightFailed:
        rep = t.preflight_report
    return t, rep


def norm(rep):
    return [(c["check"], c["passed"], c.get("blocking")) for c in rep["checks"]]


def test_only_exact_on(monkeypatch):
    for v in ("", "on", "1", "true"):
        monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, v)
        assert T.preflight_fast_on() is False
    monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, "ON")
    assert T.preflight_fast_on() is True


def test_simulated_before_after_book_404(monkeypatch, slept):
    """SIMULATED: REST book 404s, socket ready. Unset: 3 reads and 1 s + 2 s
    of sleep. ON: 1 read, no sleep; the same checks pass."""
    t0, off = run(404, MW._Socket())
    off_sleeps = [s for s in slept if s >= 1.0]
    del slept[:]
    monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, "ON")
    t1, on = run(404, MW._Socket())
    on_sleeps = [s for s in slept if s >= 1.0]
    assert off_sleeps == [1.0, 2.0] and on_sleeps == []
    n = lambda t: sum(1 for c in t.http.calls if c[1] == MW.BOOK_PATH)
    assert n(t0) == 3 and n(t1) == 1
    assert off["preflight"] == on["preflight"] == "PASSED"
    assert norm(off) == norm(on)
    assert MW.check(on, "book_read_attempts")["detail"] == [
        "attempt1:HTTPError", "ws_fallback:early", "ws_fallback:accepted"]
    assert MW.check(on, "book_readable_via_authenticated_ws")["passed"]
    print("SIMULATED preflight book-read sleep: unset %.1f s, ON %.1f s" % (
        sum(off_sleeps), sum(on_sleeps)))


@pytest.mark.parametrize("flag", [None, "", "on", "OFF"])
def test_unset_parity(monkeypatch, slept, flag):
    if flag is not None:
        monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, flag)
    t, rep = run(404, MW._Socket())
    assert [s for s in slept if s >= 1.0] == [1.0, 2.0]
    assert MW.check(rep, "book_read_attempts")["detail"] == [
        "attempt1:HTTPError", "attempt2:HTTPError", "attempt3:HTTPError",
        "ws_fallback:accepted"]
    assert T._RESOLVE_HINT == {}


@pytest.mark.parametrize("sock", [
    None, MW._Socket(age=120.0), MW._Socket(state="MARKET_STATE_CLOSED"),
    MW._Socket(bid=None)])
def test_on_an_unqualified_socket_keeps_the_retries_and_fails(
        monkeypatch, slept, sock):
    monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, "ON")
    t, rep = run(404, sock)
    assert [s for s in slept if s >= 1.0] == [1.0, 2.0]
    assert rep["preflight"] == "FAILED"
    assert sum(1 for c in t.http.calls if c[1] == MW.BOOK_PATH) == 3


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_on_only_a_404_qualifies(monkeypatch, slept, status):
    monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, "ON")
    t, rep = run(status, MW._Socket())
    assert rep["preflight"] == "FAILED"
    assert [s for s in slept if s >= 1.0] == [1.0, 2.0]


def test_on_a_working_rest_book_is_unchanged(monkeypatch, slept):
    _t, off = run(None, MW._Socket())
    monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, "ON")
    _t, on = run(None, MW._Socket())
    assert norm(off) == norm(on)
    assert MW.check(on, "book_readable_via_authenticated_ws") is None


# ------------------------------------------------------------ resolve
class Http:
    """Only (gateway, events) serves the market."""

    def __init__(self, serve=(Q1.GATEWAY, "events")):
        self.calls, self.serve = [], serve

    def request(self, method, path, body=None, base=None):
        kind = "events" if path.startswith("/v1/events/") else "market"
        self.calls.append((base, kind))
        if (base, kind) != self.serve:
            raise RuntimeError("404")
        mk = {"slug": SLUG, "x": 1}
        return {"event": {"markets": [{"slug": "other"}, mk]}} \
            if kind == "events" else {"market": mk}


ORDER = [(Q1.API, "market"), (Q1.API, "events"), (Q1.GATEWAY, "market"),
         (Q1.GATEWAY, "events")]


def test_resolve_unset_asks_in_the_original_order_every_time():
    for _ in range(2):
        h = Http()
        assert T.resolve_market(h, SLUG)["slug"] == SLUG
        assert h.calls == ORDER
    assert T._RESOLVE_HINT == {}


def test_resolve_on_asks_the_last_answerer_first(monkeypatch):
    """SIMULATED: 4 GETs on the first window, 1 on the next."""
    monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, "ON")
    h = Http()
    T.resolve_market(h, SLUG)
    assert h.calls == ORDER
    h = Http()
    assert T.resolve_market(h, SLUG) == {"slug": SLUG, "x": 1}
    assert h.calls == [(Q1.GATEWAY, "events")]


def test_resolve_on_keeps_every_fallback(monkeypatch):
    monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, "ON")
    T.resolve_market(Http(), SLUG)
    h = Http(serve=(Q1.API, "events"))            # the answerer moved
    assert T.resolve_market(h, SLUG)["slug"] == SLUG
    assert h.calls == [(Q1.GATEWAY, "events"), (Q1.API, "market"),
                       (Q1.API, "events")]
    h = Http(serve=("nowhere", "x"))
    with pytest.raises(LookupError):
        T.resolve_market(h, SLUG)
    assert sorted(h.calls) == sorted(ORDER)


def test_resolve_on_still_matches_the_exact_slug(monkeypatch):
    monkeypatch.setenv(T.PREFLIGHT_FAST_ENV, "ON")
    T.resolve_market(Http(), SLUG)
    with pytest.raises(LookupError):
        T.resolve_market(Http(), SLUG + "x")
