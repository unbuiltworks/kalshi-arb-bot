"""L5_BTC5M_OWN_FILL_WAKE_CANCEL_EVENT (default off): an order update
naming every cancel-pending order of ours, received after the last
reconciliation step began, lifts ONLY the CANCEL_PENDING refusal."""
import pytest

from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_own_fill_wake as OW

ENV = RUN.OWN_FILL_CANCEL_EVENT_ENV


def _pending(tmp_path, monkeypatch, flag, prints=()):
    monkeypatch.delenv(ENV, raising=False)
    r = OW.resting(tmp_path, monkeypatch, prints=list(prints))
    if flag is not None:
        monkeypatch.setenv(ENV, flag)
    (coid, row), = r.ex.live_orders().items()
    vid = row["venue_order_id"]
    r.venue.lag[vid] = 99
    res = r.ex._cancel(coid, r.session._now(), [])
    assert res["sent"] and not res["terminal"]
    r.calls.clear()
    return r, vid


def _wait(r):
    assert RUN.wake_wait(r.session, OW.STOP, None, {"ok": True}) is None
    return r.session._wake["fill"]


@pytest.mark.parametrize("flag", [None, "", "on", "YES", " ON1"])
def test_off_or_misspelt_keeps_cancel_pending(tmp_path, monkeypatch, flag):
    r, vid = _pending(tmp_path, monkeypatch, flag)
    s = r.session
    r.at(6.3, lambda: s.note_order_event(vid, "CANCELLED"))
    fl = _wait(r)
    assert r.t() == pytest.approx(10.0)
    assert fl["steps"] == 0 and fl["held"] == {"CANCEL_PENDING": 1}
    assert r.calls == []


def test_on_event_for_the_pending_order_starts_the_step(tmp_path,
                                                        monkeypatch):
    r, vid = _pending(tmp_path, monkeypatch, "ON")
    s = r.session
    r.at(6.3, lambda: s.note_order_event(vid, "CANCELLED"))
    fl = _wait(r)
    assert 6.3 <= r.t() < 7.5
    assert fl["steps"] == 1 and fl["held"] == {}
    assert fl["early"]["why"] == [RUN.HINT_ORDER_EVENT]
    # the wake itself sends nothing; the step's poll is what reconciles
    assert r.calls == []


def test_on_event_received_before_the_step_began_does_not_count(
        tmp_path, monkeypatch):
    r, vid = _pending(tmp_path, monkeypatch, "ON",
                      prints=[(6.3, OW.OWN_PX)])
    s = r.session
    s.note_order_event(vid, "CANCELLED")
    RUN.wake_mark_step(s)                 # a step began after it
    s._wake["fill"]["ev_n"] = len(s._wake_order_events)
    fl = _wait(r)
    assert r.t() == pytest.approx(10.0)
    assert fl["steps"] == 0 and fl["held"] == {"CANCEL_PENDING": 1}


def test_on_other_refusals_unchanged(tmp_path, monkeypatch):
    r, vid = _pending(tmp_path, monkeypatch, "ON")
    s = r.session
    (coid, _row), = r.ex.live_orders().items()
    r.ex._ledger["orders"][coid]["state"] = RUN.X.UNCERTAIN
    r.at(6.3, lambda: s.note_order_event(vid, "CANCELLED"))
    fl = _wait(r)
    assert fl["steps"] == 0 and "ORDER_STATE_UNKNOWN" in fl["held"]


def test_requires_own_fill_wake(monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    monkeypatch.delenv(RUN.OWN_FILL_WAKE_ENV, raising=False)
    assert RUN.own_fill_cancel_event_on() is False
    monkeypatch.setenv(RUN.OWN_FILL_WAKE_ENV, "ON")
    assert RUN.own_fill_cancel_event_on() is True


def test_ready_fails_closed_without_venue_id(monkeypatch):
    monkeypatch.setenv(ENV, "ON")
    monkeypatch.setenv(RUN.OWN_FILL_WAKE_ENV, "ON")

    class S:
        def __init__(self):
            self._wake_order_events = [("v1", "X")]
    rows = [{"cancel_requested": True, "venue_order_id": None}]
    assert not RUN.own_fill_cancel_event_ready(S(), {"events_marked": 0},
                                               rows)
    rows = [{"cancel_requested": True, "venue_order_id": "v1"},
            {"cancel_requested": True, "venue_order_id": "v2"}]
    assert not RUN.own_fill_cancel_event_ready(S(), {"events_marked": 0},
                                               rows)
    assert RUN.own_fill_cancel_event_ready(S(), {"events_marked": 0},
                                           rows[:1])
