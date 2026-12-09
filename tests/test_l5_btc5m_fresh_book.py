"""Fresh-book recheck at submit (L5_BTC5M_FRESH_BOOK_CHECK). Default OFF:
with the flag unset or anything but "1" the code path is never entered,
and the orders, refusals and report are exactly those of the prior code."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (   # noqa: F401
    Rig, T0, W_1200, W_1205, armed, authorize_5m, clean_env, scripted)
from tests.test_l5_btc5m_open_after_reject_guard import leg

ENV = X.FRESH_BOOK_ENV
AGE = X.FRESH_BOOK_MAX_AGE_ENV


class WsBook:
    """The in-memory AuthBook surface the check reads: snapshot() only."""

    def __init__(self, bid, ask, age=0.02):
        self.bid, self.ask, self.age, self.calls = bid, ask, age, 0

    def snapshot(self, slug):
        self.calls += 1
        if self.bid is None:
            return None
        return {"bid": D(self.bid), "ask": D(self.ask),
                "stream_age_s": self.age, "book_updates": 7,
                "source": "authenticated_ws"}


# ------------------------------------------------------------ pure parts

@pytest.mark.parametrize("side,px,bid,ask,want", [
    ("UP", "0.42", "0.42", "0.44", None),          # joins the bid
    ("UP", "0.42", "0.41", "0.42", X.FRESH_BOOK_WOULD_CROSS),
    ("UP", "0.42", "0.40", "0.41", X.FRESH_BOOK_WOULD_CROSS),
    ("DOWN", "0.32", "0.66", "0.67", None),        # limit 0.34
    ("DOWN", "0.32", "0.68", "0.69", X.FRESH_BOOK_WOULD_CROSS),
    ("DOWN", "0.32", "0.67", "0.68", None),        # limit 0.33
])
def test_fault_cross(side, px, bid, ask, want):
    snap = {"bid": bid, "ask": ask, "stream_age_s": 0.01}
    got, det = X.fresh_book_fault(leg(side=side, price=px), snap, 0.25)
    assert got == want, det


def test_fault_stale_unreadable_and_taker():
    o = leg()
    assert X.fresh_book_fault(o, {"bid": "0.4", "ask": "0.5",
                                  "stream_age_s": 0.3}, 0.25)[0] \
        == X.FRESH_BOOK_STALE
    assert X.fresh_book_fault(o, {"bid": "0.4", "ask": "0.5",
                                  "stream_age_s": None}, 0.25)[0] \
        == X.FRESH_BOOK_STALE
    assert X.fresh_book_fault(o, None, 0.25)[0] == X.FRESH_BOOK_UNREADABLE
    assert X.fresh_book_fault(o, {"bid": "x", "ask": None,
                                  "stream_age_s": 0.0}, 0.25)[0] \
        == X.FRESH_BOOK_UNREADABLE
    assert X.fresh_book_fault(leg(post_only=False), None, 0.25) == (None, {})


@pytest.mark.parametrize("raw,on", [(None, False), ("", False), ("0", False),
                                    ("true", False), ("YES", False),
                                    ("1", True), (" 1 ", True)])
def test_flag_parse(monkeypatch, raw, on):
    if raw is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, raw)
    assert X.fresh_book_check_on() is on


@pytest.mark.parametrize("raw,s", [(None, 0.25), ("100", 0.1), ("x", 0.25),
                                   ("-5", 0.25), ("0", 0.25)])
def test_age_parse(monkeypatch, raw, s):
    if raw is None:
        monkeypatch.delenv(AGE, raising=False)
    else:
        monkeypatch.setenv(AGE, raw)
    assert X.fresh_book_max_age_s() == pytest.approx(s)


# ---------------------------------------------------- through the executor

def _run(tmp_path, monkeypatch, sub, flag, ws=None, orders=None):
    if flag is None:
        monkeypatch.delenv(ENV, raising=False)
    else:
        monkeypatch.setenv(ENV, flag)
    monkeypatch.setenv("L5_SHARED_RESERVATION",
                       str(tmp_path / f"reservation_{sub}.json"))
    (tmp_path / sub).mkdir(exist_ok=True)
    authorize_5m(monkeypatch, tmp_path / sub, now_fn=lambda: T0,
                 starts=(W_1200, W_1205))
    rig = Rig(tmp_path / sub)
    if ws is not None:
        rig.venue.ws_book = ws
    if orders:
        scripted(monkeypatch, *orders)
    reps = [rig.step(), rig.tick(5.0).step(bid="0.58", ask="0.60"),
            rig.tick(5.0).step(bid="0.40", ask="0.42", p_up="0.40")]
    return rig, reps


def _strip(reps):
    #: the whole report, minus what names its own temp directory
    return json.loads(json.dumps(reps, default=str).replace(
        "/a/", "/X/").replace("/b/", "/X/").replace("/c/", "/X/")
        .replace("reservation_a", "R").replace("reservation_b", "R")
        .replace("reservation_c", "R"))


@pytest.mark.parametrize("orders", [
    None, (leg(price="0.40"), leg(side="DOWN", price="0.55"))])
@pytest.mark.parametrize("flag", [None, "0", "", "true"])
def test_off_is_bit_identical(tmp_path, armed, monkeypatch, orders, flag):
    base_rig, base = _run(tmp_path, monkeypatch, "a", None, None, orders)
    #: off with a book attached that WOULD refuse everything, and a check
    #: that raises if ever reached: still identical, never consulted.
    ws = WsBook("0.01", "0.02")

    def boom(*a, **k):
        raise AssertionError("fresh-book check reached while OFF")

    with monkeypatch.context() as m:
        m.setattr(X, "fresh_book_fault", boom)
        off_rig, off = _run(tmp_path, m, "b", flag, ws, orders)
    assert ws.calls == 0
    assert base_rig.venue.sent == off_rig.venue.sent
    if orders:
        assert base_rig.venue.sent
    assert all("fresh_book" not in r for r in off)
    assert _strip(base) == _strip(off)


def test_on_refuses_a_cross_and_sends_nothing(tmp_path, armed, monkeypatch):
    ws = WsBook("0.38", "0.40")       # UP 0.40 would cross the 0.40 ask
    rig, reps = _run(tmp_path, monkeypatch, "a", "1", ws,
                     (leg(price="0.40"),))
    assert ws.calls >= 1
    sent_up = [s for s in rig.venue.sent if s["side"] == "UP"
               and D(s["price"]) == D("0.40")]
    assert not sent_up
    rs = [r["reason"] for rep in reps for r in rep["refused"]]
    assert X.FRESH_BOOK_WOULD_CROSS in rs
    fb = [d for rep in reps for d in rep.get("fresh_book") or ()]
    assert fb and fb[0]["refusal"] == X.FRESH_BOOK_WOULD_CROSS
    assert fb[0]["limit"] == "0.40"


def test_on_passes_a_resting_order_unchanged(tmp_path, armed, monkeypatch):
    orders = (leg(price="0.40"), leg(side="DOWN", price="0.55"))
    base_rig, _ = _run(tmp_path, monkeypatch, "a", None, None, orders)
    ws = WsBook("0.30", "0.60")       # wide: nothing crosses
    on_rig, reps = _run(tmp_path, monkeypatch, "b", "1", ws, orders)
    assert base_rig.venue.sent == on_rig.venue.sent and on_rig.venue.sent
    assert all(d["refusal"] is None
               for rep in reps for d in rep.get("fresh_book") or ())


def test_on_stale_or_missing_book_fails_closed(tmp_path, armed, monkeypatch):
    rig, reps = _run(tmp_path, monkeypatch, "a", "1",
                     WsBook("0.30", "0.60", age=5.0), (leg(price="0.40"),))
    assert not rig.venue.sent
    rs = [r["reason"] for rep in reps for r in rep["refused"]]
    assert X.FRESH_BOOK_STALE in rs
    rig2, reps2 = _run(tmp_path, monkeypatch, "b", "1", None,
                       (leg(price="0.40"),))
    assert not rig2.venue.sent
    assert X.FRESH_BOOK_UNREADABLE in [
        r["reason"] for rep in reps2 for r in rep["refused"]]
