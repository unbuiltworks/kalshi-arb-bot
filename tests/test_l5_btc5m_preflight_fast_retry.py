"""L5_BTC5M_PREFLIGHT_FAST_RETRY: a tighter bounded preflight retry early in
the window, default off, that never arms without fresh two-sided depth.

Offline and deterministic against the runner's scripted venue. Mechanism
only: nothing here is evidence about when the real venue serves a book.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_runner as TR
from tests.test_l5_btc5m_preflight_retry import flaky


class Book:
    """The two calls the gate makes on the authenticated book."""

    def __init__(self, ready=True, reason=None, bid="5", ask="7", boom=False):
        self.ready, self.reason, self.bid, self.ask = ready, reason, bid, ask
        self.boom, self.asked = boom, []

    def readiness(self, slug, max_age_s, now=None):
        self.asked.append((slug, max_age_s))
        if self.boom:
            raise RuntimeError("socket")
        return {"ok": self.ready, "reason": self.reason, "frame_age_s": 0.2}

    def snapshot(self, slug):
        return {"bid": D("0.48"), "ask": D("0.50"),
                "bid_shares": self.bid, "ask_shares": self.ask}


def test_default_is_off_and_only_exact_yes_turns_it_on(monkeypatch):
    monkeypatch.delenv(RUN.PREFLIGHT_FAST_ENV, raising=False)
    assert RUN.preflight_fast_retry() is False
    for v in ("yes", "1", "true", "YES ", "ON"):
        monkeypatch.setenv(RUN.PREFLIGHT_FAST_ENV, v)
        assert RUN.preflight_fast_retry() is False, v
    monkeypatch.setenv(RUN.PREFLIGHT_FAST_ENV, "YES")
    assert RUN.preflight_fast_retry() is True


def test_off_keeps_the_friday_schedule_and_asks_nothing_of_the_book(
        tmp_path, monkeypatch):
    monkeypatch.delenv(RUN.PREFLIGHT_FAST_ENV, raising=False)
    rig = TR.Rig(tmp_path, monkeypatch)
    rig.session.t.ws_book = bk = Book(ready=False, reason="STALE")
    calls = flaky(rig, fail_until_t=10_000)
    rig.session.start()
    assert calls == [0.0, 3.0, 9.0, 21.0, 45.0, 69.0]
    assert bk.asked == []
    rig2 = TR.Rig(tmp_path / "b", monkeypatch)
    rig2.session.t.ws_book = Book(ready=False, reason="STALE")
    flaky(rig2, fail_until_t=0)
    st = rig2.session.start()
    assert st["transport_armed"] is True       # Friday: the book is not asked


def test_on_retries_tighter_inside_the_same_deadline_and_bounded(
        tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREFLIGHT_FAST_ENV, "YES")
    rig = TR.Rig(tmp_path, monkeypatch)
    rig.session.t.ws_book = Book()
    calls = flaky(rig, fail_until_t=10_000)
    st = rig.session.start()
    assert st["transport_armed"] is False and rig.venue.armed is False
    assert calls[:6] == [0.0, 1.0, 2.0, 4.0, 6.0, 9.0]
    assert calls[-1] <= RUN.PREFLIGHT_UNTIL_S
    assert len(calls) <= RUN.PREFLIGHT_FAST_MAX_ATTEMPTS
    assert all(b - a <= 3.0 for a, b in zip(calls, calls[1:]))


def test_on_a_book_readable_at_34s_is_seen_within_3s_not_at_45s(
        tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREFLIGHT_FAST_ENV, "YES")
    rig = TR.Rig(tmp_path, monkeypatch)
    rig.session.t.ws_book = Book()
    calls = flaky(rig, fail_until_t=34.0, check="book_readable")
    st = rig.session.start()
    assert st["transport_armed"] is True
    assert 34.0 <= calls[-1] <= 37.0
    assert st["preflight_attempts"][-1]["fresh_book"]["ok"] is True


@pytest.mark.parametrize("book, why", [
    (None, "NO_AUTH_BOOK"),
    (Book(ready=False, reason="STALE"), "STALE"),
    (Book(ready=False, reason="NOT_SUBSCRIBED_BEFORE_OPEN"),
     "NOT_SUBSCRIBED_BEFORE_OPEN"),
    (Book(ask="0"), "NO_DEPTH"),
    (Book(bid=None), "DEPTH_UNKNOWN"),
    (Book(boom=True), "ERROR_RuntimeError"),
])
def test_on_a_passed_preflight_without_fresh_two_sided_depth_never_arms(
        tmp_path, monkeypatch, book, why):
    monkeypatch.setenv(RUN.PREFLIGHT_FAST_ENV, "YES")
    rig = TR.Rig(tmp_path, monkeypatch)
    if book is None:
        vars(rig.session.t).pop("ws_book", None)
    else:
        rig.session.t.ws_book = book
    flaky(rig, fail_until_t=0)                 # the venue preflight passes
    st = rig.session.start()
    assert st["transport_armed"] is False and rig.venue.armed is False
    assert st["preflight"] == "FAILED"
    last = st["preflight_attempts"][-1]
    assert last["failed"] == ["fresh_two_sided_depth"]
    assert last["fresh_book"] == {"ok": False, "reason": why}


def test_the_fresh_book_bound_is_three_seconds_for_this_market(
        tmp_path, monkeypatch):
    monkeypatch.setenv(RUN.PREFLIGHT_FAST_ENV, "YES")
    rig = TR.Rig(tmp_path, monkeypatch)
    rig.session.t.ws_book = bk = Book()
    flaky(rig, fail_until_t=0)
    rig.session.start()
    assert bk.asked == [(rig.session.market, 3.0)]


def test_nothing_is_placed_before_the_window_or_by_the_gate():
    import inspect
    src = inspect.getsource(RUN.fresh_two_sided_depth)
    for word in ("place", "submit", "order", "cancel"):
        assert word not in src.lower(), word
