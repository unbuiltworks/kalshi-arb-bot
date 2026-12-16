"""End-to-end, simulated-clock validation of the EXISTING event-driven loop
(L5_BTC5M_EVENT_LOOP, src/l5_btc5m_c6_timing.py) on the production runner
and executor: fill -> next decision and book event -> opening decision,
before versus after. No source change is tested here that is new: this pins
what the existing switch does so it can be enabled deliberately.

Every figure is SIMULATED on an exact clock with zero request time; it is a
mechanism bound, not venue or latency evidence.
"""
from __future__ import annotations

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_event_wakeup as EW
from tests import test_l5_btc5m_own_fill_wake as OFW

ENVS = (LAT.EVENT_LOOP_ENV, LAT.EVENT_LOOP_MIN_INTERVAL_ENV,
        LAT.EVENT_LOOP_HEARTBEAT_ENV, LAT.MEASURE_ENV, LAT.SAME_CYCLE_ENV)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)


def rig(tmp_path, monkeypatch, timeline=None, *, loop=None, env=None, **kw):
    e = dict(env or {})
    if loop is not None:
        e[LAT.EVENT_LOOP_ENV] = loop
    return OFW.Rig(tmp_path, monkeypatch, timeline, own=None, env=e, **kw)


def hint_at(r, t, order=0):
    """What the private order stream's bridge does on the loop thread when
    an event for an order of ours arrives: `Session.note_order_event`."""
    def go():
        vid = list(r.venue.by_oid)[order]
        r.session.note_order_event(vid, "FILL")
    return r.at(t, go)


def starts(r):
    return [e["t_in_window_s"] for e in r.steps()]


class TestFillReaction:

    def test_simulated_fill_to_decision(self, tmp_path, monkeypatch):
        """Our resting order fills at t = 12.3 s. The step that polls it
        and decides next: 15.0 s with the loop unset (2.7 s later); with
        EVENT_LOOP and no stream, the 2 s heartbeat step (14.0 s, 1.7 s);
        with EVENT_LOOP and a private-stream hint, at most the 1 s
        minimum interval after the previous step began (here 0.7 s)."""
        off = rig(tmp_path / "off", monkeypatch).fill_first(
            12.3, print_delay=None).trade()
        hb = rig(tmp_path / "hb", monkeypatch, loop="ON").fill_first(
            12.3, print_delay=None).trade()
        ev = rig(tmp_path / "ev", monkeypatch, loop="ON").fill_first(
            12.3, print_delay=None)
        hint_at(ev, 12.3)
        ev.trade()
        d = {k: round(r.booked_at() - 12.3, 2)
             for k, r in (("off", off), ("hb", hb), ("ev", ev))}
        print("SIMULATED fill -> polling decision: unset %.2f s; EVENT_LOOP "
              "heartbeat only %.2f s; EVENT_LOOP + stream hint %.2f s"
              % (d["off"], d["hb"], d["ev"]))
        assert d["off"] == pytest.approx(2.7)
        assert d["hb"] <= LAT.HEARTBEAT_DEFAULT_S
        # bounded by the minimum interval after the previous step's start
        # (a heartbeat step began at 12.0 s; the hint's step at 13.0 s)
        assert d["ev"] <= LAT.MIN_INTERVAL_DEFAULT_S
        # the fill was booked by the signed poll of that step, once
        for r in (off, hb, ev):
            assert len([e for e in r.steps() if e.get("fills")]) == 1
        woke = [e for e in ev.steps()
                if e["t_in_window_s"] == ev.booked_at()][0]
        assert woke["event_loop"]["reason"] == LAT.WAKE_ORDER_HINT
        # and it was a FULL step: gates read, the order polled
        t = ev.booked_at()
        assert any(abs(x - t) < 1e-6 for x in ev.risk_calls)
        assert any(abs(x - t) < 1e-6 and k == "order" for x, k in ev.calls)

    def test_a_hint_never_books_or_sends_by_itself(self, tmp_path,
                                                   monkeypatch):
        """A hint with no fill behind it: one earlier full step, nothing
        booked, nothing extra sent."""
        base = rig(tmp_path / "b", monkeypatch, loop="ON").trade()
        r = rig(tmp_path / "h", monkeypatch, loop="ON")
        hint_at(r, 12.3)
        r.trade()
        assert not [e for e in r.steps() if e.get("fills")]
        assert r.venue.sent == base.venue.sent
        # (row timestamps differ: the steps ran at different moments)
        assert {c: (x["state"], x["filled_qty"])
                for c, x in r.ex.orders().items()} == {
            c: (x["state"], x["filled_qty"])
            for c, x in base.ex.orders().items()}

    def test_a_foreign_order_event_does_not_wake(self, tmp_path,
                                                 monkeypatch):
        base = rig(tmp_path / "b", monkeypatch, loop="ON").trade()
        r = rig(tmp_path / "f", monkeypatch, loop="ON")
        r.at(12.3, lambda: r.session.note_order_event("not-ours", "FILL"))
        r.trade()
        assert starts(r) == starts(base)


class TestOpeningOnBookEvent:

    def test_simulated_book_event_to_opening(self, tmp_path, monkeypatch):
        """The book turns two-sided at 7.35 s (EW.LATE). Unset: the opening
        goes at the 10.0 s step. EVENT_LOOP: at the next slice."""
        off = rig(tmp_path / "off", monkeypatch, EW.LATE).trade()
        on = rig(tmp_path / "on", monkeypatch, EW.LATE, loop="ON").trade()
        a, b = off.times("submit")[0] - 7.35, on.times("submit")[0] - 7.35
        print("SIMULATED first two-sided book -> opening submit: unset "
              "%.2f s; EVENT_LOOP %.2f s" % (a, b))
        assert a == pytest.approx(2.65)
        assert 0 <= b <= 2 * LAT.SLICE_S + 1e-6
        assert on.sent()[0] == off.sent()[0]
        first = [e for e in on.steps() if e.get("placed")][0]
        assert first["event_loop"]["reason"] == LAT.WAKE_BOOK


class TestRateAndSerialization:

    @pytest.mark.parametrize("mi", [None, "0.5", "0.01", "3"])
    def test_steps_are_never_closer_than_the_minimum_interval(
            self, tmp_path, monkeypatch, mi):
        """A price-moving book every 0.1 s: steps are still at least the
        minimum interval apart (floor 0.5 s), one at a time (the rig fails
        on overlapping decisions)."""
        env = {} if mi is None else {LAT.EVENT_LOOP_MIN_INTERVAL_ENV: mi}
        r = rig(tmp_path, monkeypatch, EW.busy(other=("0.61", "0.63")),
                loop="ON", env=env).trade()
        want = LAT.event_loop_config(RUN.STEP_S)["min_interval_s"]
        assert want >= LAT.MIN_INTERVAL_FLOOR_S
        ts = starts(r)
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        assert min(gaps) >= want - 1e-6
        assert max(gaps) <= RUN.STEP_S + 1e-6
        assert len(set(c["client_order_id"] for c in r.venue.sent)) == len(
            r.venue.sent)

    def test_quiet_book_cadence_is_the_heartbeat(self, tmp_path,
                                                 monkeypatch):
        """Cost, stated: with nothing happening the full step (and its
        signed reads) runs every heartbeat (default 2 s) instead of 5 s."""
        off = rig(tmp_path / "off", monkeypatch).trade()
        on = rig(tmp_path / "on", monkeypatch, loop="ON").trade()
        print("SIMULATED quiet window: steps unset %d, EVENT_LOOP %d; "
              "signed order reads unset %d, EVENT_LOOP %d" % (
                  len(starts(off)), len(starts(on)), off.n("order"),
                  on.n("order")))
        assert len(starts(on)) > len(starts(off))
        assert len(starts(on)) <= (RUN.WINDOW_S / LAT.HEARTBEAT_DEFAULT_S) + 1

    def test_heartbeat_at_step_s_keeps_the_original_read_budget(
            self, tmp_path, monkeypatch):
        """Heartbeat = STEP_S: a quiet window takes the original number of
        steps; only events add steps, each at least min-interval apart."""
        off = rig(tmp_path / "off", monkeypatch).trade()
        on = rig(tmp_path / "on", monkeypatch, loop="ON", env={
            LAT.EVENT_LOOP_HEARTBEAT_ENV: "5"}).trade()
        assert starts(on) == starts(off)
        assert on.calls == off.calls and on.venue.sent == off.venue.sent


class TestUnsetParity:

    @pytest.mark.parametrize("flag", [None, "", "on", "1"])
    def test_unset_is_the_original_loop(self, tmp_path, monkeypatch, flag):
        got = EW.fingerprint(rig(tmp_path / "a", monkeypatch, EW.busy(),
                                 loop=flag).trade())
        with monkeypatch.context() as mp:
            EW.original_loop(mp)
            want = EW.fingerprint(rig(tmp_path / "b", mp, EW.busy(),
                                      loop=flag).trade())
        assert got == want
        assert not any("event_loop" in e for e in got["events"])


class TestRealStreamBridge:
    """The private order stream's own bridge (HINTS mode), fed a venue-shape
    fill frame: the event loop's wait drains it on the loop thread and the
    next full step starts. The fill is booked by that step's signed poll."""

    def test_a_stream_fill_frame_wakes_the_full_step(self, tmp_path,
                                                     monkeypatch):
        from src import l5_btc5m_order_stream as OS
        from tests import test_l5_btc5m_private_order_stream as PS
        monkeypatch.setattr(OS, "ACTIVE", None)
        r = rig(tmp_path, monkeypatch, loop="ON").fill_first(
            12.3, print_delay=None)
        b = PS.bridge(r.session)

        def frame():
            b.stream.ingest(PS.upd(list(r.venue.by_oid)[0]))
        r.at(12.3, frame)
        r.trade()
        assert b.counts["forwarded"] == 1
        assert r.booked_at() - 12.3 <= LAT.MIN_INTERVAL_DEFAULT_S
        step = [e for e in r.steps()
                if e["t_in_window_s"] == r.booked_at()][0]
        assert step["event_loop"]["reason"] == LAT.WAKE_ORDER_HINT

    def test_shadow_mode_never_wakes(self, tmp_path, monkeypatch):
        from src import l5_btc5m_order_stream as OS
        from tests import test_l5_btc5m_private_order_stream as PS
        monkeypatch.setattr(OS, "ACTIVE", None)
        base = rig(tmp_path / "b", monkeypatch, loop="ON").fill_first(
            12.3, print_delay=None).trade()
        r = rig(tmp_path / "s", monkeypatch, loop="ON").fill_first(
            12.3, print_delay=None)
        b = PS.bridge(r.session, mode=OS.MODE_SHADOW)
        r.at(12.3, lambda: b.stream.ingest(PS.upd(list(r.venue.by_oid)[0])))
        r.trade()
        assert b.counts["forwarded"] == 0
        assert starts(r) == starts(base)
