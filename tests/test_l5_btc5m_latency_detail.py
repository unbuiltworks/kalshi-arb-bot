"""L5_BTC5M_LATENCY_DETAIL (default OFF, log only; needs LATENCY_MEASURE).

Offline. Checks the extra `latency` fields, the transport's preview/order
split, the per-window book timing line, and unset parity.
"""
from __future__ import annotations

import json

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_runner as RUN
from src import l5_pmus_transport as T


class Ex:
    pass


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.delenv(LAT.DETAIL_ENV, raising=False)
    monkeypatch.delenv(LAT.MEASURE_ENV, raising=False)


def on(monkeypatch):
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    monkeypatch.setenv(LAT.DETAIL_ENV, "ON")


def test_needs_both_switches(monkeypatch):
    assert LAT.detail_on() is False
    monkeypatch.setenv(LAT.DETAIL_ENV, "ON")
    assert LAT.detail_on() is False
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    assert LAT.detail_on() is True
    monkeypatch.setenv(LAT.DETAIL_ENV, "on")
    assert LAT.detail_on() is False


def scenario(monkeypatch, detail):
    """One step: book read, decision, two legs sent; next step: UP fill
    learnt, DOWN complement sent."""
    now = {"t": 1000.0}
    monkeypatch.setattr(LAT, "wall", lambda: now["t"])
    ex = Ex()
    out = []
    LAT.begin_step(ex, "m")
    if detail:
        LAT.note_book(ex, {"stream_age_s": "0.050"}, 1000.0)
    now["t"] = 1000.2
    LAT.note_decision(ex)
    for i, side in enumerate(("UP", "DOWN")):
        kw = ({"coid": "c%d" % i, "side": side,
               "timing": {"preview_s": 0.04, "order_post_s": 0.06}}
              if detail else {})
        LAT.note_submit(ex, "m", 1000.5 + i, 1000.6 + i, {}, **kw)
    out.append(LAT.end_step(ex))
    LAT.begin_step(ex, "m")
    now["t"] = 1005.0
    row = {"updateTime": 1003.0}
    if detail:
        LAT.note_fill(ex, row, "c0", "UP", "m")
    else:
        LAT.note_fill(ex, row)
    now["t"] = 1005.1
    LAT.note_decision(ex)
    kw = {"coid": "c2", "side": "DOWN", "timing": None} if detail else {}
    LAT.note_submit(ex, "m", 1005.4, 1005.5, {}, **kw)
    out.append(LAT.end_step(ex))
    return out


def test_detail_fields(monkeypatch):
    on(monkeypatch)
    a, b = scenario(monkeypatch, True)
    assert a["book_read_to_decision_s"] == 0.2
    assert a["book_frame_to_decision_s"] == 0.25
    assert a["submit_legs"] == [
        {"side": "UP", "decision_to_submit_s": 0.3, "preview_s": 0.04,
         "order_post_s": 0.06},
        {"side": "DOWN", "decision_to_submit_s": 1.3, "preview_s": 0.04,
         "order_post_s": 0.06}]
    assert a["ack_to_fill_s"] == []
    # ack of c0 at 1000.6 (local); venue fill time 1003.0
    assert b["ack_to_fill_s"] == [2.4]
    assert b["first_fill_to_complement_submit_s"] == [2.4]
    assert b["first_fill_learnt_to_complement_submit_s"] == [0.4]
    assert b["submit_legs"][0]["preview_s"] is None
    json.dumps(LAT.step_fields({"latency": b}))


def test_only_the_first_opposite_submit_is_the_complement(monkeypatch):
    on(monkeypatch)
    now = {"t": 10.0}
    monkeypatch.setattr(LAT, "wall", lambda: now["t"])
    ex = Ex()
    LAT.begin_step(ex, "m")
    LAT.note_fill(ex, {}, "c0", "UP", "m")           # no venue fill time
    LAT.note_decision(ex)
    LAT.note_submit(ex, "m", 11.0, 11.1, {}, coid="a", side="UP")
    LAT.note_submit(ex, "m", 12.0, 12.1, {}, coid="b", side="DOWN")
    LAT.note_submit(ex, "m", 13.0, 13.1, {}, coid="c", side="DOWN")
    rec = LAT.end_step(ex)
    assert rec["first_fill_to_complement_submit_s"] == []
    assert rec["first_fill_learnt_to_complement_submit_s"] == [2.0]


def test_unset_record_is_identical(monkeypatch):
    """MEASURE on, DETAIL unset: the record is the pre-existing record."""
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    base = scenario(monkeypatch, False)
    for rec in base:
        assert not {"submit_legs", "ack_to_fill_s",
                    "book_read_to_decision_s", "book_frame_to_decision_s",
                    "first_fill_to_complement_submit_s"} & set(rec)
    # the shared fields are the same numbers with DETAIL on
    on(monkeypatch)
    det = scenario(monkeypatch, True)
    for x, y in zip(base, det):
        assert {k: v for k, v in y.items() if k in x} == x




def _transport(monkeypatch):
    cls = next(v for v in vars(T).values() if isinstance(v, type)
               and "submit" in vars(v) and "_require_armed" in dir(v))
    # Exercise the real constructor. The stubbed _request below tests
    # timing only. Actual BTC5M wire checks live in test_*_order_boundary.
    t = cls(market_slug="m", http=object())
    calls = []
    monkeypatch.setattr(cls, "_require_armed", lambda self: None)

    def req(self, method, path, body=None, base=None):
        calls.append(path)
        return {"id": "V"}
    monkeypatch.setattr(cls, "_request", req)
    from src import l5_order_body as OB
    from src import l5_preview_gate as PG
    monkeypatch.setattr(OB, "from_intent", lambda i, m: {"b": 1})
    monkeypatch.setattr(OB, "preview_envelope", lambda b: {"p": b})
    monkeypatch.setattr(PG, "require_echo", lambda b, pv: True)
    return t, calls


def test_transport_split_and_parity(monkeypatch):
    t, calls = _transport(monkeypatch)
    assert t.submit({"client_order_id": "c"}) == {"id": "V"}
    assert calls == ["/v1/order/preview", "/v1/orders"]
    assert "submit_timings" not in vars(t)
    on(monkeypatch)
    clock = iter([1.0, 1.04, 1.05, 1.11])
    monkeypatch.setattr(T.time, "time", lambda: next(clock))
    assert t.submit({"client_order_id": "c"}) == {"id": "V"}
    assert calls == ["/v1/order/preview", "/v1/orders"] * 2
    assert t.submit_timings == {"c": {"preview_s": 0.04,
                                      "order_post_s": 0.06}}


def test_transport_order_post_error_still_raises(monkeypatch):
    t, calls = _transport(monkeypatch)
    on(monkeypatch)
    cls = type(t)

    def req(self, method, path, body=None, base=None):
        calls.append(path)
        if path == "/v1/orders":
            raise TimeoutError("x")
        return {}
    monkeypatch.setattr(cls, "_request", req)
    with pytest.raises(TimeoutError):
        t.submit({"client_order_id": "c"})
    assert calls == ["/v1/order/preview", "/v1/orders"]   # never resent
    assert t.order_post_attempted is True


class Book:
    def window_report(self, slug):
        return {"slug": slug, "first_book_offset_s": 1.2,
                "state_first_seen_offset_s": {"MARKET_STATE_OPEN": 0.4},
                "first_trade_offset_s": None, "subscribed_before_open": True,
                "pre_book_frames": 3, "book_resubscribes": None,
                "pre_book_sample": ["x"]}


class TT:
    pass


class Sess:
    market = "m"

    def __init__(self, book):
        self.t = TT()
        if book is not None:
            self.t.ws_book = book


def test_window_book_timing():
    got = RUN.window_book_timing(Sess(Book()))
    assert got == {"read": True, "first_book_offset_s": 1.2,
                   "state_first_seen_offset_s": {"MARKET_STATE_OPEN": 0.4},
                   "first_trade_offset_s": None,
                   "subscribed_before_open": True, "pre_book_frames": 3,
                   "book_resubscribes": None}
    assert RUN.window_book_timing(Sess(None))["read"] is False


def test_session_parity_and_window_line(tmp_path, monkeypatch):
    """Whole session: unset emits no new line or field; ON adds only the
    window line and latency fields (same sends, same ledger)."""
    from tests import test_l5_btc5m_event_wakeup as EW
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    off = EW.Rig(tmp_path / "off", monkeypatch, EW.QUIET, flag=None).trade()
    assert not off.kinds("L5_BTC5M_WINDOW_BOOK_TIMING")
    assert all("submit_legs" not in e["latency"] for e in off.steps())
    monkeypatch.setenv(LAT.DETAIL_ENV, "ON")
    onr = EW.Rig(tmp_path / "on", monkeypatch, EW.QUIET, flag=None).trade()
    assert len(onr.kinds("L5_BTC5M_WINDOW_BOOK_TIMING")) == 1
    assert onr.calls == off.calls and onr.venue.sent == off.venue.sent
    assert onr.clock.sleeps == off.clock.sleeps
    assert onr.ex.orders() == off.ex.orders()
    legs = [l for e in onr.steps() for l in e["latency"]["submit_legs"]]
    assert legs and all(l["side"] in ("UP", "DOWN") for l in legs)
    assert any(e["latency"]["book_read_to_decision_s"] is not None
               for e in onr.steps())
