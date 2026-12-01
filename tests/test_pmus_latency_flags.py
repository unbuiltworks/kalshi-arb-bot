"""dev/l5-latency (1 Dec): two default-OFF latency settings.

PMUS_TWO_SIDED_CANCEL_READBACK  the cadence of the read-backs after a
                                cancel POST (never the POST itself);
PMUS_RN1_PLACE_EVENT_ABORT      a ladder stops sending new orders when a
                                touch change of its market is already
                                waiting in the socket queue.
Both can only remove requests / orders. No network, no orders."""
import json
import os
import time
from decimal import Decimal as D

import pytest

from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, bb  # noqa: F401
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)


def test_both_default_off():
    if os.getenv("PMUS_TWO_SIDED_CANCEL_READBACK") is None:
        assert M.CANCEL_READBACK is None
    if os.getenv("PMUS_RN1_PLACE_EVENT_ABORT") is None:
        assert M.PLACE_EVENT_ABORT is False


# ------------------------------------------------ cancel read-back cadence
def test_readback_value_is_bounded_and_covers_the_old_wait():
    assert M._cancel_readback("") is None
    assert M._cancel_readback("fast") is None
    assert M._cancel_readback("0.7") is None
    assert M._cancel_readback("-1,0.2") is None        # never negative
    assert M._cancel_readback("5,0.2") is None         # never a long hold
    assert M._cancel_readback("0.7,0.01") is None      # never a hot loop
    assert M._cancel_readback("0.7,2") is None
    first, step, reads = M._cancel_readback("0.7,0.2")
    assert (first, step) == (0.7, 0.2)
    assert first + (reads - 1) * step >= 1.2           # as long as before
    for raw in ("0,0.05", "1.0,0.5", "0.3,0.25"):
        f, s, n = M._cancel_readback(raw)
        assert n >= 2 and f + (n - 1) * s >= 1.2


class _Q1:
    class RejectedNoFill(Exception):
        pass

    def __init__(self, states):
        self.states, self.reads = list(states), 0

    def _order_status(self, t, oid):
        self.reads += 1
        return {"state": self.states[min(self.reads, len(self.states)) - 1]}


class _T:
    def __init__(self):
        self.calls = []

    def request(self, method, path, body=None, **kw):
        self.calls.append((method, path))
        return {}


def _venue(states, monkeypatch, cadence):
    v = M.Venue.__new__(M.Venue)
    v.t, v.q1 = _T(), _Q1(states)
    v.status_from = lambda o: {"qty": D(0), "px": None, "state": o["state"],
                               "open": "PENDING" in o["state"]}
    monkeypatch.setattr(M, "CANCEL_READBACK", cadence)
    slept = []
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    return v, slept


PENDING_THEN_DONE = ["PENDING_CANCEL"] * 8 + ["CANCELED"]


def test_flag_off_reads_exactly_as_before(monkeypatch):
    v, slept = _venue(PENDING_THEN_DONE, monkeypatch, None)
    st = v.cancel_fast("o1", SLUG)
    assert st["state"] == "CANCELED" and not st["open"]
    assert v.t.calls == [("POST", "/v1/order/o1/cancel")]
    assert v.q1.reads == 9 and slept == [0.1] * 8


def test_cancel_post_is_sent_first_and_reads_are_fewer(monkeypatch):
    """The venue shows the cancel final ~0.9 s after the POST: old cadence
    9 reads, new cadence 2. The POST is the first thing that happens."""
    order = []
    v, slept = _venue(PENDING_THEN_DONE, monkeypatch,
                      M._cancel_readback("0.7,0.2"))
    monkeypatch.setattr(time, "sleep",
                        lambda s: (order.append("sleep"), slept.append(s)))
    real = v.t.request
    v.t.request = lambda *a, **k: (order.append("post"), real(*a, **k))[1]
    # terminal by the time of the second spaced read
    v.q1.states = ["PENDING_CANCEL", "CANCELED"]
    st = v.cancel_fast("o1", SLUG)
    assert order[0] == "post"                 # never delayed by the flag
    assert not st["open"] and st["state"] == "CANCELED"
    assert v.q1.reads == 2 and slept == [0.7, 0.2]


def test_still_pending_is_still_reported_open(monkeypatch):
    """Fail closed as before: an order that never turns terminal stays
    OPEN for the caller (it is polled again; nothing is re-placed)."""
    v, slept = _venue(["PENDING_CANCEL"], monkeypatch,
                      M._cancel_readback("0.7,0.2"))
    st = v.cancel_fast("o1", SLUG)
    assert st["open"] is True
    assert sum(slept) >= 1.2 and v.q1.reads == 4


def test_reject_and_fill_truth_unchanged(monkeypatch):
    v, _ = _venue(["FILLED"], monkeypatch, M._cancel_readback("0.7,0.2"))
    assert v.cancel_fast("o1", SLUG)["state"] == "FILLED"   # raced fill

    def boom(t, oid):
        raise v.q1.RejectedNoFill()
    v.q1._order_status = boom
    assert v.cancel_fast("o1", SLUG) == {
        "qty": D(0), "px": None, "open": False, "state": "REJECTED"}


# ------------------------------------------------- ladder: queued change
def _ladder(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (1, 2, 3))
    return e, v


def _rows(capsys, kind):
    return [json.loads(l.split(" ", 1)[1])
            for l in capsys.readouterr().out.splitlines()
            if l.startswith("PMUS_TWO_SIDED ") and '"%s"' % kind in l]


def test_flag_off_ladder_ignores_the_queue(bb, monkeypatch):
    e, v = _ladder(bb, monkeypatch)
    monkeypatch.setattr(M, "PLACE_EVENT_ABORT", False)
    e._evq.put((SLUG, {}, {}, time.monotonic()))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.45", "2"), ("YES", "0.46", "2"),
                          ("YES", "0.47", "2")]


def test_no_queued_change_places_the_whole_ladder(bb, monkeypatch):
    e, v = _ladder(bb, monkeypatch)
    monkeypatch.setattr(M, "PLACE_EVENT_ABORT", True)
    e._evq.put(("another-market", {}, {}, time.monotonic()))
    e.step_market(SLUG)
    assert len(resting(v)) == 3
    assert e._evq.qsize() == 1                 # nothing taken off the queue


def test_change_arriving_mid_ladder_stops_the_rest(bb, monkeypatch, capsys):
    """30 Nov 18:38:07Z: the move arrived after the first order went out."""
    e, v = _ladder(bb, monkeypatch)
    monkeypatch.setattr(M, "PLACE_EVENT_ABORT", True)
    real, n = e.place, []

    def place(slug, side, px, qty, stage, **kw):
        real(slug, side, px, qty, stage, **kw)
        n.append(px)
        if len(n) == 1:                       # socket thread, meanwhile
            e._on_ws_change(SLUG, {"bid": "0.48", "ask": "0.50"},
                            {"bid": "0.44", "ask": "0.46"}, time.time())
    monkeypatch.setattr(e, "place", place)
    capsys.readouterr()
    e.step_market(SLUG)
    assert len(resting(v)) == 1 and len(n) == 1
    rows = [r for r in _rows(capsys, "ORDER_NOT_SENT")
            if r["why"] == "price_event_pending"]
    assert len(rows) == 2 and {r["side"] for r in rows} == {"YES"}
    assert e._evq.qsize() == 1                 # left for react() to handle
    assert not e.reserved_orders(SLUG)         # nothing reserved


def test_change_already_queued_sends_nothing_and_cancels_nothing(
        bb, monkeypatch):
    e, v = _ladder(bb, monkeypatch)
    monkeypatch.setattr(M, "PLACE_EVENT_ABORT", True)
    e.step_market(SLUG)                        # three levels rest
    ids = {k for k, o in v.orders.items() if o["open"]}
    assert len(ids) == 3
    for o in v.orders.values():                # one level fills
        if str(o["px"]) == "0.47":
            o["open"] = False
            break
    e._evq.put((SLUG, {}, {}, time.monotonic()))
    e.step_market(SLUG)                        # would replenish 0.47
    now = {k for k, o in v.orders.items() if o["open"]}
    assert now <= ids and len(now) == 2        # no new order, none pulled


def test_pending_check_never_raises(bb, monkeypatch):
    e, v = _ladder(bb, monkeypatch)
    monkeypatch.setattr(M, "PLACE_EVENT_ABORT", True)
    e._evq = None
    assert e.price_event_pending(SLUG) is False
    e.step_market(SLUG)
    assert len(resting(v)) == 3
