"""L5_BTC5M_PRIVATE_ORDER_STREAM: the account's private order stream as a
HINT source for L5_BTC5M_OWN_FILL_WAKE.

Deterministic and offline. The client is the real, unmodified
src/pmus_private_ws.OrderStream; frames are fed to it by the test (and, in
`TestThreads`, by its own socket thread reading a FAKE websocket). The
session rig is the one of tests/test_l5_btc5m_own_fill_wake.py.

NOTHING HERE SAYS THE STREAM WORKS ON THE VENUE. The frames are the shapes
the client's own tests use; whether the venue sends them is unvalidated.

What is proved about the STRUCTURE:

  * neither switch set: the process is the process without the module;
  * ON without L5_BTC5M_OWN_FILL_WAKE=ON: not started, and the boot line
    says why;
  * an event for an order of ours starts the reconciliation step early,
    books nothing and sends nothing;
  * a repeated execution is a duplicate; an overflow or ignored events are
    a gap; a new connection is a reconnect -- each through the existing
    own-fill-wake hint path;
  * ids the ledger does not own never reach the session;
  * invalid_message frames, no snapshot, a disconnected or a stale stream:
    the window is the window with the stream off;
  * events cross from the socket thread to the loop thread only through
    the queue and `note_order_event`; the ledger is read on the loop thread;
  * a window never has more steps or signed reads than with the stream off;
  * SHADOW: health is logged, redacted; no event reaches a session.
"""
from __future__ import annotations

import json
import pathlib
import sys
import threading
import time
import types

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_order_stream as OS
from src import l5_btc5m_runner as RUN
from src import pmus_private_ws as PWS
from tests import test_l5_btc5m_event_wakeup as EW
from tests.test_l5_btc5m_event_wakeup import (
    QUIET, busy, fingerprint, original_loop)
from tests.test_l5_btc5m_own_fill_wake import (
    OWN_PX, SLICE, STOP, Rig, resting, storm)

ENVS = (OS.STREAM_ENV, OS.SHADOW_ENV, RUN.OWN_FILL_WAKE_ENV,
        RUN.OWN_FILL_MAX_STEPS_ENV)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    monkeypatch.setattr(OS, "ACTIVE", None)
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)


class SClock:
    """The stream's own (monotonic) clock, moved only by the test."""
    t = 1000.0

    def __call__(self):
        return self.t


def row(oid, state="ORDER_STATE_NEW", qty=2, leaves=2):
    return {"id": oid, "marketSlug": "m", "state": state, "quantity": qty,
            "leavesQuantity": leaves}


def snap(rows=()):
    return {"requestId": "r", "subscriptionType": PWS.SUB_ORDER,
            "orderSubscriptionSnapshot": {"orders": list(rows),
                                          "eof": True}}


def upd(oid, xid="e1", typ="EXECUTION_TYPE_FILL", **kw):
    return {"requestId": "r", "subscriptionType": PWS.SUB_ORDER,
            "orderSubscriptionUpdate": {"execution": {
                "id": xid, "order": row(oid, **kw), "type": typ}}}


INVALID = {"error": "invalid_message"}


def bridge(sess=None, mode=OS.MODE_HINTS, healthy=True):
    lines = []
    b = OS.Bridge(emit=lambda k, d: lines.append((k, dict(d))),
                  clock=SClock(), mode_=mode)
    b.lines = lines
    if healthy:
        b.stream.note_connected()
        b.stream.ingest(snap())
    if sess is not None:
        b.attach(sess)
    return b


def vid_of(r):
    return next(iter(r.ex.live_orders().values()))["venue_order_id"]


def wait(r):
    assert RUN.wake_wait(r.session, STOP, None, {"ok": True}) is None
    return r.session._wake["fill"]


def no_stream_key(fp):
    """A fingerprint without the summary's stream-health key (the one thing
    a bound stream adds to a window's records)."""
    out = dict(fp)
    out["events"] = [{k: v for k, v in e.items()
                      if k != "private_order_stream"} for e in fp["events"]]
    return out


# ======================================================================
# 1. SWITCHES
# ======================================================================
class TestSwitches:

    @pytest.mark.parametrize("v", [None, "", "on", "1", "true", "YES",
                                   "OFF", "ON1", " on "])
    def test_only_the_exact_spelling_enables_it(self, v):
        env = {RUN.OWN_FILL_WAKE_ENV: "ON"}
        if v is not None:
            env[OS.STREAM_ENV] = v
        assert OS.mode(env)["mode"] == OS.MODE_OFF
        env[OS.STREAM_ENV] = "ON"
        assert OS.mode(env)["mode"] == OS.MODE_HINTS

    @pytest.mark.parametrize("own", [None, "", "on", "1", "OFF"])
    def test_it_requires_own_fill_wake(self, own):
        env = {OS.STREAM_ENV: "ON"}
        if own is not None:
            env[RUN.OWN_FILL_WAKE_ENV] = own
        m = OS.mode(env)
        assert m["mode"] == OS.MODE_OFF
        assert RUN.OWN_FILL_WAKE_ENV in m["why"] and "requires" in m["why"]
        lines = []
        made = []
        got = OS.boot(lambda k, d: lines.append((k, dict(d))), env=env,
                      stream_factory=lambda b: made.append(b))
        assert got is None and OS.ACTIVE is None and made == []
        ((kind, doc),) = lines
        assert kind == OS.KIND_BOOT and doc["started"] is False
        assert doc["mode"] == OS.MODE_OFF and "requires" in doc["why"]

    def test_the_flag_names_agree_with_the_runner(self):
        assert OS.OWN_FILL_WAKE_ENV == RUN.OWN_FILL_WAKE_ENV
        assert OS.STREAM_ENV == "L5_BTC5M_PRIVATE_ORDER_STREAM"
        assert OS.SHADOW_ENV == "L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW"

    def test_neither_set_boots_nothing_and_logs_nothing(self):
        lines = []
        assert OS.boot(lambda k, d: lines.append(k), env={
            RUN.OWN_FILL_WAKE_ENV: "ON"}) is None
        assert lines == [] and OS.ACTIVE is None
        # ... and the runner's per-iteration calls are then nothing at all
        OS.tick()
        OS.attach(object())
        OS.detach(object())
        OS.drain(types.SimpleNamespace())

    def test_boot_starts_one_client_and_says_so(self):
        lines, started = [], []

        class Fake:
            conn_id = 0

            def __init__(self, b):
                self.b = b

            def start(self):
                started.append(self)

            def status(self):
                return {"connected": False}

            def healthy(self):
                return False
        b = OS.boot(lambda k, d: lines.append((k, dict(d))),
                    env={OS.STREAM_ENV: "ON", RUN.OWN_FILL_WAKE_ENV: "ON"},
                    stream_factory=Fake)
        assert b is OS.ACTIVE and len(started) == 1
        assert b.mode == OS.MODE_HINTS
        kind, doc = lines[-1]
        assert kind == OS.KIND_BOOT and doc["started"] is True
        assert doc["wire_format"].startswith("UNVALIDATED")
        assert "unknown" in doc["connections"]

    def test_a_client_that_cannot_be_built_leaves_the_stream_off(self):
        lines = []

        def boom(b):
            raise RuntimeError("no")
        assert OS.boot(lambda k, d: lines.append((k, dict(d))),
                       env={OS.SHADOW_ENV: "ON"},
                       stream_factory=boom) is None
        assert OS.ACTIVE is None
        assert lines[-1][1]["why"] == "START_FAILED:RuntimeError"

    def test_the_client_is_the_unmodified_private_ws_class(self):
        b = bridge()
        assert isinstance(b.stream, PWS.OrderStream)
        assert b.stream.on_event == b.on_order_event
        # the only frames it can send are the client's own subscribes
        assert PWS.OUTBOUND_FRAME_KEYS == frozenset({"subscribe"})

    def test_the_image_ships_both_modules(self):
        df = (pathlib.Path(__file__).resolve().parents[1] / "deploy"
              / "l5_btc5m_live" / "Dockerfile").read_text()
        for f in ("src/pmus_private_ws.py", "src/l5_btc5m_order_stream.py",
                  "src/pmus_auth.py"):
            assert "COPY %s %s" % (f, f) in df


# ======================================================================
# 2. FLAG OFF: THE ORIGINAL LOOP, EXACTLY
# ======================================================================
class TestFlagOffParity:

    @pytest.mark.parametrize("stream_env", [None, "", "on", "1", "OFF"])
    def test_stream_flag_off_is_the_original_loop(self, tmp_path,
                                                  monkeypatch, stream_env):
        def run(path, mp):
            if stream_env is not None:
                mp.setenv(OS.STREAM_ENV, stream_env)
            r = Rig(path, mp, QUIET, own=None, prints=storm())
            assert OS.boot(lambda k, d: None) is None
            r.fill_first(12.3)
            return r.trade()
        got = run(tmp_path / "branch", monkeypatch)
        with monkeypatch.context() as mp:
            original_loop(mp)
            want = run(tmp_path / "original", mp)
        assert fingerprint(got) == fingerprint(want)
        assert got.session.events and got.venue.sent
        assert "_order_stream" not in vars(got.session)
        assert SLICE not in got.clock.sleeps

    def test_on_without_own_fill_wake_is_the_original_loop(
            self, tmp_path, monkeypatch):
        """The stream asked for, own-fill wake not: nothing is started, and
        even a bridge bound by hand is never read by the loop."""
        def run(path, mp, bind):
            mp.setenv(OS.STREAM_ENV, "ON")
            r = Rig(path, mp, QUIET, own=None, prints=storm())
            assert OS.boot(lambda k, d: None) is None
            if bind:
                b = bridge()
                vars(r.session)["_order_stream"] = b
                r.at(20.0, lambda: b.stream.ingest(upd("v1")))
            r.fill_first(12.3)
            return r.trade()
        got = run(tmp_path / "branch", monkeypatch, True)
        with monkeypatch.context() as mp:
            original_loop(mp)
            want = run(tmp_path / "original", mp, False)
        assert fingerprint(got) == fingerprint(want)
        assert not vars(got.session).get("_wake_order_events")

    def test_own_fill_wake_alone_is_untouched(self, tmp_path, monkeypatch):
        """OWN-FILL WAKE on, no stream: the window is the window of the
        commit before, summary included (no stream key)."""
        r = Rig(tmp_path, monkeypatch, prints=storm()).trade()
        assert "private_order_stream" not in r.summary()
        assert not vars(r.session).get("_wake_order_events")


# ======================================================================
# 3. AN EVENT STARTS THE RECONCILIATION STEP EARLY
# ======================================================================
class TestEventIsAHint:

    def test_an_owned_order_event_pulls_the_step_forward(self, tmp_path,
                                                         monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        before = r.ex.orders()
        r.at(6.3, lambda: b.stream.ingest(upd(vid)))
        fl = wait(r)
        assert r.t() == pytest.approx(6.3, abs=SLICE + 1e-6)
        assert fl["early"]["why"] == [RUN.HINT_ORDER_EVENT]
        # a hint: nothing booked, nothing signed
        assert r.calls == [] and r.ex.orders() == before
        ev = r.session._wake_order_events[-1]
        assert tuple(ev) == (vid, "EXECUTION_TYPE_FILL")
        assert ev.seq == 1 and ev.conn == b.stream.conn_id
        assert b.counts["forwarded"] == 1

    def test_the_fill_is_booked_by_the_steps_poll_not_by_the_event(
            self, tmp_path, monkeypatch):
        r = Rig(tmp_path, monkeypatch, QUIET)
        b = bridge(r.session)

        def fill():
            vid = list(r.venue.by_oid)[0]
            r.venue.fill(vid)
            b.stream.ingest(upd(vid, state="ORDER_STATE_FILLED", leaves=0))
        r.at(12.3, fill)
        r.trade()
        (first,) = r.early_steps()[:1]
        assert first["wake"]["hint"] == [RUN.HINT_ORDER_EVENT]
        assert 12.3 <= first["t_in_window_s"] < 12.3 + 2 * SLICE + 1e-6
        assert r.booked_at() == first["t_in_window_s"]
        assert r.summary()["private_order_stream"]["events_forwarded"] >= 1

    def test_an_event_with_nothing_resting_starts_nothing(self, tmp_path,
                                                          monkeypatch):
        r = Rig(tmp_path, monkeypatch, QUIET,
                venue_kw={"preflight": "FAILED"})
        b = bridge(r.session)
        r.at(50.0, lambda: b.stream.ingest(upd("v1")))
        r.trade()
        assert r.venue.sent == [] and r.early_steps() == []
        assert b.counts["dropped_unowned"] == 1


# ======================================================================
# 4. DUPLICATES, GAPS, RECONNECTS -> THE EXISTING HINT PATH
# ======================================================================
class TestDedupGapReconnect:

    def test_a_repeated_execution_is_not_a_second_hint(self, tmp_path,
                                                       monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        for at in (6.3, 6.4, 6.5, 11.2, 11.3):
            r.at(at, lambda: b.stream.ingest(upd(vid, xid="e7")))
        fl = wait(r)
        assert r.t() < 7.0
        fl = wait(r)
        assert r.t() == pytest.approx(15.0)               # no second
        assert fl["steps"] == 1 and fl["duplicates"] == 4
        assert fl["hints"] == {RUN.HINT_ORDER_EVENT: 1}
        assert b.counts["duplicates"] == 4

    def test_a_new_execution_is_a_new_hint(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        r.at(6.3, lambda: b.stream.ingest(upd(vid, xid="e1")))
        wait(r)
        r.at(r.t() + 6.0, lambda: b.stream.ingest(upd(vid, xid="e2")))
        fl = wait(r)
        assert fl["steps"] == 2 and fl["duplicates"] == 0
        assert RUN.HINT_STREAM_GAP not in fl["hints"]

    def test_a_queue_overflow_is_a_gap(self, tmp_path, monkeypatch):
        monkeypatch.setattr(OS, "QUEUE_MAX", 3)
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        r.at(5.2, lambda: b.stream.ingest(upd(vid, xid="a")))
        fl = wait(r)
        assert fl["early"]["why"] == [RUN.HINT_ORDER_EVENT]

        def burst():
            for i in range(6):                 # 3 queued, 3 lost
                b.stream.ingest(upd("other-%d" % i, xid="x%d" % i))
        r.at(r.t() + 5.5, burst)
        r.at(r.t() + 6.0, lambda: b.stream.ingest(upd(vid, xid="b")))
        fl = wait(r)
        assert b.counts["queue_overflow"] == 3
        assert RUN.HINT_STREAM_GAP in fl["early"]["why"]
        assert r.calls == []

    def test_events_ignored_while_untrustworthy_are_a_gap_afterwards(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        r.at(5.2, lambda: b.stream.ingest(upd(vid, xid="a")))
        wait(r)

        def bad_then_good():
            b.stream.ingest(INVALID)              # proofs discarded
            b.stream.ingest(upd(vid, xid="b"))    # ignored
            b.stream.ingest(snap([row(vid)]))     # trustworthy again
            b.stream.ingest(upd(vid, xid="c"))
        r.at(r.t() + 6.0, bad_then_good)
        fl = wait(r)
        assert b.counts["ignored_unhealthy"] == 1
        assert RUN.HINT_STREAM_GAP in fl["early"]["why"]

    def test_an_event_on_a_new_connection_is_a_reconnect(self, tmp_path,
                                                         monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        r.at(5.2, lambda: b.stream.ingest(upd(vid, xid="a")))
        wait(r)

        def again():
            b.stream.note_disconnected("x")
            b.stream.note_connected()
            b.stream.ingest(snap([row(vid)]))
            b.stream.ingest(upd(vid, xid="a"))   # new connection: not a dup
        r.at(r.t() + 6.0, again)
        fl = wait(r)
        assert RUN.HINT_STREAM_RECONNECT in fl["early"]["why"]
        assert fl["duplicates"] == 0

    def test_a_reconnect_with_no_event_still_asks_for_a_reconciliation(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        r.at(5.2, lambda: b.stream.ingest(upd(vid, xid="a")))
        wait(r)

        def again():
            b.stream.note_disconnected("x")
            b.stream.note_connected()
            b.stream.ingest(snap([row(vid)]))
        r.at(r.t() + 6.0, again)
        fl = wait(r)
        assert fl["early"] is not None
        assert RUN.HINT_STREAM_RECONNECT in fl["early"]["why"]
        assert b.counts["reconnect_hints"] == 1
        assert tuple(r.session._wake_order_events[-1]) == (
            vid, "STREAM_RECONNECT")
        assert r.calls == []

    def test_while_reconnecting_nothing_is_said(self, tmp_path,
                                                monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        r.at(6.0, lambda: b.stream.note_disconnected("x"))
        r.at(7.0, lambda: b.stream.note_connected())      # no snapshot yet
        fl = wait(r)
        assert r.t() == pytest.approx(10.0) and fl["steps"] == 0
        assert not vars(r.session).get("_wake_order_events")


# ======================================================================
# 5. IDS THE LEDGER DOES NOT OWN NEVER REACH THE SESSION
# ======================================================================
class TestUnownedDropped:

    def test_another_lanes_order_events_are_dropped(self, tmp_path,
                                                    monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(8.0, OWN_PX)])
        b = bridge(r.session)
        for i, at in enumerate((6.1, 6.3, 6.5)):
            r.at(at, lambda i=i: b.stream.ingest(
                upd("sports-%d" % i, xid="s%d" % i)))
        fl = wait(r)
        st = r.session._wake
        assert b.counts["dropped_unowned"] == 3
        assert b.counts["forwarded"] == 0
        assert not vars(r.session).get("_wake_order_events")
        # the window is NOT latched as it would be by a foreign event: the
        # print at 8.0 still starts the step early
        assert st["foreign_event"] is False
        assert fl["early"]["why"] == [RUN.HINT_PRINT]
        assert 8.0 <= r.t() < 8.0 + 2 * SLICE + 1e-6

    def test_unowned_events_do_not_make_gaps(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        r.at(5.2, lambda: b.stream.ingest(upd(vid, xid="a")))
        wait(r)

        def mixed():
            for i in range(5):
                b.stream.ingest(upd("sports-%d" % i, xid="s%d" % i))
            b.stream.ingest(upd(vid, xid="b"))
        r.at(r.t() + 6.0, mixed)
        fl = wait(r)
        assert fl["early"]["why"] == [RUN.HINT_ORDER_EVENT]
        assert RUN.HINT_STREAM_GAP not in fl["hints"]

    def test_an_unreadable_ledger_drops_the_event(self, tmp_path,
                                                  monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)

        def boom(_v):
            raise RuntimeError("ledger")
        r.ex.owns_venue_order_id = boom
        r.at(6.3, lambda: b.stream.ingest(upd(vid)))
        fl = wait(r)
        assert r.t() == pytest.approx(10.0) and fl["steps"] == 0
        assert b.counts["dropped_unowned"] == 1


# ======================================================================
# 6. AN UNTRUSTWORTHY STREAM IS THE STREAM OFF
# ======================================================================
def _invalid_only(b, r):
    """What the 29 Nov check saw: handshake accepted, then nothing but
    invalid_message, no snapshot. Even an update is ignored."""
    b.stream.note_connected()
    for at in (1.0, 6.0, 11.0, 16.0, 21.0, 26.0, 60.0, 120.0):
        r.at(at, lambda: b.stream.ingest(dict(INVALID)))
    r.at(12.5, lambda: b.stream.ingest(upd(list(r.venue.by_oid)[0])))


def _no_snapshot(b, r):
    b.stream.note_connected()
    r.at(12.5, lambda: b.stream.ingest(upd(list(r.venue.by_oid)[0])))
    r.at(40.0, lambda: setattr(b.clock, "t", b.clock.t + 100.0))
    r.at(60.0, lambda: b.stream.ingest(upd(list(r.venue.by_oid)[0],
                                           xid="e2")))


def _never_connected(b, r):
    r.at(12.5, lambda: b.stream.ingest(upd(list(r.venue.by_oid)[0])))


def _silent(b, r):
    """A complete snapshot, then nothing at all: no event, no frame."""
    b.stream.note_connected()
    b.stream.ingest(snap())
    r.at(30.0, lambda: setattr(b.clock, "t", b.clock.t + 500.0))


def _stale_then_event(b, r):
    b.stream.note_connected()
    b.stream.ingest(snap())
    r.at(10.0, lambda: setattr(b.clock, "t", b.clock.t + 500.0))
    r.at(12.5, lambda: b.stream.ingest(upd(list(r.venue.by_oid)[0])))


def _dropped(b, r):
    b.stream.note_connected()
    b.stream.ingest(snap())
    r.at(10.0, lambda: b.stream.note_disconnected("gone"))
    r.at(12.5, lambda: b.stream.ingest(upd(list(r.venue.by_oid)[0])))


class TestUntrustworthyStreamIsStreamOff:

    @pytest.mark.parametrize("script, state", [
        (_invalid_only, "REJECTED_BY_VENUE"),
        (_no_snapshot, "NO_SNAPSHOT_WITHIN_30s"),
        (_never_connected, "NOT_CONNECTED"),
        (_silent, "SILENT"),
        (_stale_then_event, "SNAPSHOT_STALE"),
        (_dropped, "NOT_CONNECTED"),
    ], ids=["invalid_message", "no_snapshot", "never_connected", "silent",
            "stale_then_event", "dropped"])
    @pytest.mark.parametrize("timeline", [QUIET, busy()],
                             ids=["quiet", "busy"])
    def test_the_window_is_the_window_without_the_stream(
            self, tmp_path, monkeypatch, script, state, timeline):
        def run(path, with_stream):
            r = Rig(path, monkeypatch, timeline, prints=storm(every=0.7))
            r.fill_first(12.3)
            b = None
            if with_stream:
                b = bridge(r.session, healthy=False)
                script(b, r)
            return r.trade(), b
        off, _ = run(tmp_path / "off", False)
        on, b = run(tmp_path / "on", True)
        assert no_stream_key(fingerprint(on)) == fingerprint(off)
        assert off.session.events and off.early_steps()   # prints still hint
        assert b.counts["forwarded"] == 0
        assert not vars(on.session).get("_wake_order_events")
        st = on.summary()["private_order_stream"]
        assert st["wire_ok"] is False and st["wire_state"] == state
        assert st["effect"] == "AS_STREAM_OFF:%s" % state

    def test_silence_is_not_no_fills(self, tmp_path, monkeypatch):
        """A healthy-looking stream that never mentions the fill: the fill
        is still booked by the reconciliation step, on time."""
        def run(path, with_stream):
            r = Rig(path, monkeypatch, QUIET)
            r.fill_first(12.3, print_delay=None)
            if with_stream:
                bridge(r.session)
            return r.trade()
        off, on = run(tmp_path / "off", False), run(tmp_path / "on", True)
        assert on.booked_at() == off.booked_at() == pytest.approx(15.0)
        assert no_stream_key(fingerprint(on)) == fingerprint(off)

    def test_a_drain_that_fails_changes_nothing(self, tmp_path,
                                                monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)

        def boom(*a, **k):
            raise RuntimeError("x")
        r.session.note_order_event = boom
        r.at(6.3, lambda: b.stream.ingest(upd(vid)))
        fl = wait(r)
        assert r.t() == pytest.approx(10.0) and fl["steps"] == 0
        assert b.counts["drain_errors"] == 1


# ======================================================================
# 7. THREADS: SOCKET THREAD -> QUEUE -> LOOP THREAD
# ======================================================================
class FakeWs:
    """A websocket that plays scripted frames, then stays quiet."""

    def __init__(self, frames, sent):
        self.frames, self.sent = list(frames), sent

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def ping(self):
        import asyncio
        fut = asyncio.get_running_loop().create_future()
        fut.set_result(None)
        return fut

    async def recv(self):
        import asyncio
        if self.frames:
            return json.dumps(self.frames.pop(0))
        await asyncio.sleep(3600)


def fake_websockets(monkeypatch, frames):
    sent, connects = [], []

    def connect(url, **kw):
        connects.append((url, kw))
        return FakeWs(frames if len(connects) == 1 else [], sent)
    monkeypatch.setitem(sys.modules, "websockets",
                        types.SimpleNamespace(connect=connect))
    monkeypatch.setattr(PWS, "ws_headers",
                        lambda now_ms=None: {"X-Test": "1"})
    return sent, connects


def until(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


class TestThreads:

    def test_the_socket_thread_only_queues_and_the_loop_thread_hands_over(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s = r.session
        vid = vid_of(r)
        sent, connects = fake_websockets(monkeypatch, [
            snap([row(vid)]), upd("sports-1", xid="s1"),
            upd(vid, xid="e1")])
        lines = []
        b = OS.Bridge(emit=lambda k, d: lines.append((k, dict(d))))
        b.attach(s)
        loop_thread = threading.current_thread()
        seen = {"queue": set(), "owns": set(), "note": set()}
        on_ev, owns, note = (b.on_order_event, r.ex.owns_venue_order_id,
                             s.note_order_event)

        def w_on_ev(oid):
            seen["queue"].add(threading.current_thread())
            return on_ev(oid)

        def w_owns(v):
            seen["owns"].add(threading.current_thread())
            return owns(v)

        def w_note(*a, **k):
            seen["note"].add(threading.current_thread())
            return note(*a, **k)
        b.stream.on_event = w_on_ev
        r.ex.owns_venue_order_id = w_owns
        s.note_order_event = w_note
        before = (r.ex.orders(), list(r.calls))
        b.start()
        try:
            assert until(lambda: b.counts["events"] >= 2)
            # queued by the socket thread; the session has seen NOTHING and
            # the ledger has not been asked anything
            assert not vars(s).get("_wake_order_events")
            assert seen["owns"] == set() and seen["note"] == set()
            assert (r.ex.orders(), list(r.calls)) == before
            # the loop thread's next slice hands the owned one over
            fl = wait(r)
        finally:
            b.stream.stop()
            b.stream._thread.join(timeout=5)
        assert not b.stream._thread.is_alive()
        assert seen["queue"] and loop_thread not in seen["queue"]
        assert seen["owns"] == {loop_thread} == seen["note"]
        assert [tuple(e) for e in s._wake_order_events] == [
            (vid, "EXECUTION_TYPE_FILL")]
        assert fl["early"]["why"] == [RUN.HINT_ORDER_EVENT]
        assert b.counts["dropped_unowned"] == 1
        # one connection, and the only frames sent are subscribes
        assert len(connects) == 1 and connects[0][0] == PWS.WS_URL
        assert sent and all(set(f) == {"subscribe"} for f in sent)
        assert r.calls == []
        st = b.status()
        assert st["connected"] is False            # stopped
        assert st["frame_types"]["order_snapshot"] == 1
        assert st["frame_types"]["order_update"] == 2

    def test_events_from_many_threads_never_overlap_a_step(
            self, tmp_path, monkeypatch):
        r = Rig(tmp_path, monkeypatch, busy(), flag="ON",
                env={RUN.OWN_FILL_MAX_STEPS_ENV: "60"})
        b = bridge(r.session)
        loop_thread = threading.current_thread()
        seen = set()
        step = r.ex.step

        def watched(**kw):
            seen.add(threading.current_thread())
            return step(**kw)
        r.ex.step = watched
        stop = threading.Event()

        def hammer(i):
            n = 0
            while not stop.is_set() and n < 3000:
                b.stream.ingest(upd("v%d" % (1 + n % 3),
                                    xid="t%d-%d" % (i, n)))
                n += 1
        threads = [threading.Thread(target=hammer, args=(i,))
                   for i in range(4)]
        for t in threads:
            t.start()
        try:
            r.trade()
        finally:
            stop.set()
            for t in threads:
                t.join()
        assert seen == {loop_thread} and r.in_step == 0
        ts = r.step_times()
        assert ts == sorted(ts) and len(ts) == len(set(ts))
        coids = [x["client_order_id"] for x in r.venue.sent]
        assert len(coids) == len(set(coids))
        assert b.counts["drain_errors"] == 0


# ======================================================================
# 8. THE REQUEST BUDGET IS UNCHANGED
# ======================================================================
class TestRequestBudget:

    @pytest.mark.parametrize("fills, every", [
        ((), 0.3), ((12.3,), 0.3), ((12.3, 33.1, 61.7), 0.1)],
        ids=["no_fill", "one_fill", "three_fills_dense"])
    @pytest.mark.parametrize("event_wakeup", [None, "ON"])
    def test_steps_and_signed_reads_do_not_rise(self, tmp_path, monkeypatch,
                                                fills, every, event_wakeup):
        def run(path, with_stream):
            r = Rig(path, monkeypatch, busy() if event_wakeup else QUIET,
                    flag=event_wakeup,
                    env={RUN.OWN_FILL_MAX_STEPS_ENV: "60"})
            for i, t in enumerate(fills):
                r.at(t, lambda r=r, i=i: (
                    len(r.venue.by_oid) > i
                    and r.venue.fill(list(r.venue.by_oid)[i])))
            if with_stream:
                b = bridge(r.session)
                t, n = 5.3, 0
                while t < 290.0:               # an event storm, all ours
                    r.at(round(t, 3), lambda n=n: [
                        b.stream.ingest(upd(v, xid="x%d" % n))
                        for v in list(r.venue.by_oid)])
                    t += every
                    n += 1
            return r.trade()
        off, on = run(tmp_path / "off", False), run(tmp_path / "on", True)
        n_off = len(off.steps("RECONCILE") if event_wakeup else off.steps())
        n_on = len(on.steps("RECONCILE"))
        assert on.early_steps(), "the storm produced no early step"
        # an early step REPLACES a due step: never more steps in a window
        assert n_on <= n_off
        bound = X.live_order_bound()
        assert on.n("order") <= n_on * bound
        assert on.n("open_orders") == on.n("submit") == on.n("positions")
        if not fills:
            assert on.n("order") <= off.n("order")
            assert on.sent() == off.sent()[:len(on.sent())]

    def test_every_signed_call_is_made_inside_a_step(self, tmp_path,
                                                     monkeypatch):
        r = Rig(tmp_path, monkeypatch, QUIET,
                env={RUN.OWN_FILL_MAX_STEPS_ENV: "60"})
        b = bridge(r.session)
        t, n = 5.3, 0
        while t < 290.0:
            r.at(round(t, 3), lambda n=n: [
                b.stream.ingest(upd(v, xid="x%d" % n))
                for v in list(r.venue.by_oid)])
            t += 0.1
            n += 1
        r.trade()
        steps = set(r.step_times()) | {
            e["t_in_window_s"] for e in r.kinds("L5_BTC5M_BLOCKED")}
        assert {round(t, 2) for t, _k in r.calls
                if t < 290.0} <= {round(t, 2) for t in steps}

    def test_the_bridge_holds_no_transport_and_makes_no_request(self):
        """Nothing in the module can reach the venue's REST API."""
        src = (pathlib.Path(OS.__file__)).read_text()
        for word in ("urllib", "requests", "http.client", "urlopen",
                     "submit", "cancel("):
            assert word not in src


# ======================================================================
# 9. HEALTH LINE AND SHADOW (DISARMED) VALIDATION
# ======================================================================
SECRET_ID = "0x9f8e7d6c5b4a39281706f5e4d3c2b1a0"
KEYISH = "pmk_live_4f9a8b7c6d5e4f3a2b1c"


class TestHealthAndShadow:

    def test_shadow_wins_and_needs_no_own_fill_wake(self):
        assert OS.mode({OS.SHADOW_ENV: "ON"})["mode"] == OS.MODE_SHADOW
        assert OS.mode({OS.SHADOW_ENV: "ON", OS.STREAM_ENV: "ON",
                        RUN.OWN_FILL_WAKE_ENV: "ON"})["mode"] == \
            OS.MODE_SHADOW
        assert OS.mode({OS.SHADOW_ENV: "on"})["mode"] == OS.MODE_OFF

    def test_shadow_never_reaches_a_session(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = bridge(mode=OS.MODE_SHADOW)
        b.attach(r.session)                       # refused in SHADOW
        assert "_order_stream" not in vars(r.session)
        vid = vid_of(r)
        r.at(6.3, lambda: b.stream.ingest(upd(vid)))
        fl = wait(r)
        assert r.t() == pytest.approx(10.0) and fl["steps"] == 0
        assert not vars(r.session).get("_wake_order_events")
        assert b.counts["ignored_shadow"] == 1
        assert b.drain(r.session) == 0
        assert b.status()["effect"] == "SHADOW_LOG_ONLY"

    def test_a_healthy_shadow_run_is_recognisable(self):
        b = bridge(mode=OS.MODE_SHADOW, healthy=False)
        b.stream.note_connected()
        st = b.tick()
        assert st["connected"] and not st["snapshot_received"]
        assert st["wire_state"] == "WAITING_FOR_SNAPSHOT"
        b.stream.ingest(snap([row("o1")]))
        b.stream.ingest({"heartbeat": {}})
        b.stream.ingest(upd("o1"))
        st = b.tick(force=True)
        assert st["wire_ok"] is True and st["wire_state"] == "HEALTHY"
        assert st["snapshot_received"] is True and st["events"] == 1
        assert st["error_frames"] == 0 and st["reconnects"] == 0
        assert st["last_event_age_s"] == 0.0
        assert st["frame_types"] == {"order_snapshot": 1, "heartbeat": 1,
                                     "order_update": 1}
        for k in ("connected", "snapshot_received", "events",
                  "error_frames", "last_event_age_s", "reconnects"):
            assert k in st
        assert b.lines[-1][0] == OS.KIND_STATUS

    def test_the_29_nov_failure_is_recognisable_and_redacted(self):
        b = bridge(mode=OS.MODE_SHADOW, healthy=False)
        b.stream.note_connected()
        bad = {"error": "invalid_message", "requestId": SECRET_ID,
               "detail": "key %s order %s" % (KEYISH, SECRET_ID),
               "apiKey": "short"}
        for _ in range(13):
            b.stream.ingest(dict(bad))
        st = b.tick()
        assert st["wire_ok"] is False
        assert st["wire_state"] == "REJECTED_BY_VENUE"
        assert st["snapshot_received"] is False
        assert st["error_frames"] == 13
        assert st["frame_types"] == {"error": 13}
        errs = [d for k, d in b.lines if k == OS.KIND_ERROR_FRAME]
        assert len(errs) == 1                       # distinct text, once
        assert "invalid_message" in errs[0]["frame"]
        assert list(st["error_frame_texts"].values()) == [13]
        dump = json.dumps(b.lines)
        assert SECRET_ID not in dump and KEYISH not in dump
        assert "short" not in dump                  # a key-named field
        assert "invalid_message" in dump

    def test_the_clients_own_log_lines_are_redacted(self):
        b = bridge(mode=OS.MODE_SHADOW, healthy=False)
        b.log("private_ws_reconnect", backoff_s=1.0,
              err="InvalidStatus: 401 for key %s" % KEYISH)
        b.log("private_ws_subscribe_sent", conn_id=3, frame=json.dumps(
            {"subscribe": {"requestId": "pws-0123456789",
                           "subscriptionType": PWS.SUB_ORDER}}))
        dump = json.dumps(b.lines)
        assert KEYISH not in dump and "pws-0123456789" not in dump
        assert "401" in dump and PWS.SUB_ORDER in dump
        assert b.lines[-1][1]["conn_id"] == 3

    def test_redaction_keeps_words_and_drops_id_shaped_values(self):
        got = OS.redact({"error": "invalid_message", "orderId": "abc",
                         "msg": "order %s rejected" % SECRET_ID,
                         "n": 7, "rows": [{"id": "x1"}, "ORDER_STATE_NEW"]})
        assert got == {"error": "invalid_message", "orderId": "<redacted>",
                       "msg": "order <redacted> rejected", "n": 7,
                       "rows": [{"id": "<redacted>"}, "ORDER_STATE_NEW"]}

    def test_the_status_line_is_rate_limited_and_never_raises(self):
        b = bridge()
        assert b.tick() is not None
        assert b.tick() is None
        b.clock.t += OS.STATUS_EVERY_S
        assert b.tick() is not None
        b.stream.status = lambda: 1 / 0
        b.clock.t += OS.STATUS_EVERY_S
        st = b.tick()
        assert st["wire_state"] == "NOT_CONNECTED"
        assert sum(1 for k, _d in b.lines if k == OS.KIND_STATUS) == 3

    @pytest.mark.parametrize("do, state", [
        (lambda b: None, "NOT_CONNECTED"),
        (lambda b: b.stream.note_connected(), "WAITING_FOR_SNAPSHOT"),
        (lambda b: (b.stream.note_connected(),
                    b.stream.ingest(dict(INVALID))),
         "ERROR_FRAMES_NO_SNAPSHOT"),
        (lambda b: (b.stream.note_connected(),
                    setattr(b.clock, "t", b.clock.t + 31),
                    b.stream.note_alive()), "NO_SNAPSHOT_WITHIN_30s"),
        (lambda b: (b.stream.note_connected(), b.stream.ingest(snap()),
                    setattr(b.clock, "t", b.clock.t + 11)), "SILENT"),
        (lambda b: (b.stream.note_connected(), b.stream.ingest(snap()),
                    setattr(b.clock, "t", b.clock.t + 46),
                    b.stream.note_alive()), "SNAPSHOT_STALE"),
        (lambda b: (b.stream.note_connected(), b.stream.ingest(snap())),
         "HEALTHY"),
    ])
    def test_each_state_is_named(self, do, state):
        b = bridge(healthy=False)
        do(b)
        st = b.status()
        assert st["wire_state"] == state
        assert st["wire_ok"] is (state == "HEALTHY")
        assert st["effect"] == ("HINTS_ACTIVE" if state == "HEALTHY"
                                else "AS_STREAM_OFF:%s" % state)
        assert bool(b.stream.healthy()) is (state == "HEALTHY")

    def test_the_runner_ticks_the_active_bridge_only(self, tmp_path,
                                                     monkeypatch):
        b = bridge()
        monkeypatch.setattr(OS, "ACTIVE", b)
        r = Rig(tmp_path, monkeypatch, QUIET)
        OS.attach(r.session)
        assert vars(r.session)["_order_stream"] is b
        r.trade()
        assert any(k == OS.KIND_STATUS for k, _d in b.lines)
        OS.detach(r.session)
        assert "_order_stream" not in vars(r.session)
        assert b.status()["session_attached"] is False


# ======================================================================
# 10. A FLEET OPENS ONE PRIVATE CONNECTION, NOT ONE PER CHILD
# ======================================================================
class TestFleet:

    def test_only_the_btc5m_child_keeps_the_stream_switches(
            self, monkeypatch):
        from src import l5_5m_fleet as FLEET
        from src import l5_origin as ORIGIN
        assert set(FLEET.PRIVATE_ORDER_STREAM_ENVS) == {OS.STREAM_ENV,
                                                        OS.SHADOW_ENV}
        monkeypatch.setenv(OS.STREAM_ENV, "ON")
        monkeypatch.setenv(OS.SHADOW_ENV, "ON")
        monkeypatch.setenv(RUN.OWN_FILL_WAKE_ENV, "ON")
        children = [s for s in ORIGIN.STRATEGY_SERIES
                    if s in FLEET.REG.BY_STRATEGY]
        assert ORIGIN.BTC5M in children and len(children) > 1
        keep = 0
        for s in children:
            env = FLEET.child_env(s, "/tmp/x", children)
            has = [k for k in FLEET.PRIVATE_ORDER_STREAM_ENVS if k in env]
            if s == ORIGIN.BTC5M:
                assert len(has) == 2
                keep += 1
            else:
                assert has == []
            # own-fill wake itself is every lane's own business
            assert env[RUN.OWN_FILL_WAKE_ENV] == "ON"
        assert keep == 1
