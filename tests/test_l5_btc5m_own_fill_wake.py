"""L5_BTC5M_OWN_FILL_WAKE: a fill HINT starts the reconciliation step early.

Deterministic and offline: the rig of tests/test_l5_btc5m_event_wakeup.py
(scripted venue, real executor and ledger, EXACT simulated clock) plus a fake
feed that also carries public trade prints and a connection count.

NOTHING HERE IS A VENUE MEASUREMENT. The timings printed by
`TestLocalSyntheticLatency` are LOCAL SYNTHETIC: a simulated clock, a print
that reaches the process when the test says so, and request round trips of
an ASSUMED fixed length. They show what the loop's structure does with a
hint; they say nothing about how soon the venue publishes a print after a
fill, about real round-trip times, or about scheduling on the host.

What is proved about the STRUCTURE:

  * flags off: the loop is the original loop;
  * a hint books nothing: only the step's own signed poll changes inventory;
  * every piece of evidence is used once (prints, order-stream sequence
    numbers), and many hints make at most one early step per interval;
  * a skipped sequence number, a new stream connection, a feed reconnect and
    a rolled print buffer each ask for a reconciliation;
  * doubt about any open order drops the hint, reads the halts and leaves
    the step at its deadline;
  * an early step replaces the step that was due, so a window never has
    more steps -- or more signed order reads -- than with the flag off.
"""
from __future__ import annotations

import statistics
import threading
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_event_wakeup as EW
from tests.test_l5_btc5m_event_wakeup import (
    GOOD, QUIET, WS_T, busy, fingerprint, original_loop, public_record)
from tests.test_l5_btc5m_runner import M

SLICE = RUN.WAKE_SLICE_S
OWN_PX = "0.58"          # where the rig's first order (UP) rests: bid - 2c
ENVS = (RUN.OWN_FILL_WAKE_ENV, RUN.OWN_FILL_MAX_STEPS_ENV)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)


class PrintFeed(EW.Feed):
    """The fake authenticated feed, plus what the real one also holds: a
    rolling list of public trade prints and a connection count."""

    def __init__(self, clock, timeline, prints=()):
        super().__init__(clock, timeline)
        self.prints = sorted(prints)          # [(t_in_window, px)]
        self.connected, self.connects = True, 1
        self.keep = RUN.OWN_FILL_PRINT_BUFFER
        self.trade_reads = 0

    def trades(self, slug):
        self.trade_reads += 1
        t = self.clock() - WS_T
        rows = [{"t": WS_T + at, "px": px, "qty": "1", "trade_time": None}
                for at, px in self.prints if at <= t]
        return rows[-self.keep:]


class Rig(EW.Rig):
    """EVENT WAKEUP off unless asked; OWN-FILL WAKE on unless asked."""

    def __init__(self, tmp_path, monkeypatch, timeline=None, *, own="ON",
                 flag=None, prints=(), env=None, **kw):
        for k in ENVS:
            monkeypatch.delenv(k, raising=False)
        super().__init__(tmp_path, monkeypatch, timeline or QUIET,
                         flag=flag, env=env, **kw)
        if own is not None:
            monkeypatch.setenv(RUN.OWN_FILL_WAKE_ENV, own)
        self.feed = PrintFeed(self.clock, timeline or QUIET, prints)
        self.book = self.feed.public
        self.venue.ws_book = self.feed

    def at(self, t, fn):
        self.clock.at.append((t, fn))
        return self

    def fill_first(self, t, px=OWN_PX, print_delay=0.0, order=0):
        """The venue fills our order `order` at `t`; the public print of it
        reaches the feed `print_delay` later (None: it never does)."""
        def fill():
            vid = list(self.venue.by_oid)[order]
            self.venue.fill(vid)
            self.filled_at = self.t()
        self.at(t, fill)
        if print_delay is not None:
            self.feed.prints = sorted(self.feed.prints
                                      + [(t + print_delay, px)])
        return self

    def early_steps(self):
        return [e for e in self.steps()
                if (e.get("wake") or {}).get("early") is True]

    def own(self):
        return self.summary()["own_fill_wake"]

    def step_times(self):
        return [e["t_in_window_s"] for e in self.steps()]

    def booked_at(self, vid="v1"):
        for e in self.steps():
            if any(f[-1] == vid for f in e.get("fills") or ()):
                return e["t_in_window_s"]
        return None


def storm(px=OWN_PX, start=5.3, stop=290.0, every=0.3):
    out, t = [], start
    while t < stop:
        out.append((round(t, 3), px))
        t += every
    return out


def resting(tmp_path, monkeypatch, **kw):
    """A started session with ONE order of ours resting at t = 5 s and the
    wake state as the loop holds it just after a reconciliation step."""
    r = Rig(tmp_path, monkeypatch, **kw)
    r.session.start()
    r.clock.t = WS_T + 5.0
    s = r.session
    RUN.wake_begin(s)
    assert s.gates()["ok"]
    s.ex.step(market=M, book=RUN.step_book(
        public_record(s), {"bid_shares": "1000", "ask_shares": "1000"}),
        t_in_window_s=5.0, p_up="0.75", p_source="VENUE_INDEX",
        loss_room_usd="5.00", exposure_ceiling_usd="5.00")
    assert len(r.ex.live_orders()) == 1
    r.calls.clear()
    r.halt_calls.clear()
    return r


STOP = WS_T + 200.0


def full_step(r):
    """The executor step as the loop would run it now."""
    s = r.session
    return s.ex.step(market=M, book=RUN.step_book(
        public_record(s), {"bid_shares": "1000", "ask_shares": "1000"}),
        t_in_window_s=r.t(), p_up="0.75", p_source="VENUE_INDEX",
        loss_room_usd="5.00", exposure_ceiling_usd="5.00")


# ======================================================================
# 1. FLAGS OFF: THE ORIGINAL LOOP
# ======================================================================
class TestFlagOffParity:

    @pytest.mark.parametrize("own", [None, "", "on", "1", "true", "YES",
                                     "OFF", "ON1"])
    def test_flag_off_is_the_original_loop_even_with_fills_and_prints(
            self, tmp_path, monkeypatch, own):
        def run(path, mp):
            r = Rig(path, mp, QUIET, own=own, prints=storm())
            r.fill_first(12.3)
            r.at(20.0, lambda: r.session.note_order_event("v1", "FILL",
                                                          seq=7, conn="a"))
            return r.trade()
        got = run(tmp_path / "branch", monkeypatch)
        with monkeypatch.context() as mp:
            original_loop(mp)
            want = run(tmp_path / "original", mp)
        assert fingerprint(got) == fingerprint(want)
        assert got.session.events and got.venue.sent
        assert not any("wake" in e for e in got.session.events)
        assert not any(e["kind"].startswith("L5_BTC5M_WAKE")
                       for e in got.session.events)
        assert SLICE not in got.clock.sleeps
        # the prints were never even looked at
        assert got.feed.trade_reads == 0

    def test_event_wakeup_alone_is_untouched_by_the_new_code(
            self, tmp_path, monkeypatch):
        """EVENT WAKEUP on, OWN-FILL WAKE off: no hint is collected, no step
        is early, and the summary and STEP lines carry nothing new."""
        r = Rig(tmp_path, monkeypatch, busy(), own=None, flag="ON",
                prints=storm())
        r.fill_first(12.3)
        r.trade()
        assert r.feed.trade_reads == 0
        assert "own_fill_wake" not in r.summary()
        assert all(e["wake"] == {"kind": "RECONCILE"}
                   for e in r.steps("RECONCILE"))
        assert r.booked_at() == 15.0                    # the due step
        assert r.session._wake is None

    def test_only_the_exact_spelling_enables_it(self, monkeypatch):
        for v, on in (("ON", True), (" ON ", True), ("on", False),
                      ("1", False), ("", False), ("ENABLED", False)):
            monkeypatch.setenv(RUN.OWN_FILL_WAKE_ENV, v)
            assert RUN.own_fill_wake_on() is on
        monkeypatch.delenv(RUN.OWN_FILL_WAKE_ENV)
        assert RUN.own_fill_wake_on() is False

    def test_the_cap_cannot_exceed_the_steps_in_a_window(self, monkeypatch):
        for raw, want in ((None, 20), ("5", 5), ("0", 0), ("9999", 60),
                          ("-3", 20), ("x", 20)):
            if raw is None:
                monkeypatch.delenv(RUN.OWN_FILL_MAX_STEPS_ENV, raising=False)
            else:
                monkeypatch.setenv(RUN.OWN_FILL_MAX_STEPS_ENV, raw)
            assert RUN.own_fill_config()["max_early_steps"] == want
        assert RUN.own_fill_config()["min_gap_s"] >= 1.0


# ======================================================================
# 2. A HINT STARTS THE RECONCILIATION STEP; IT IS NOT INVENTORY
# ======================================================================
class TestHintStartsTheStep:

    def test_a_print_at_our_price_pulls_the_step_forward(self, tmp_path,
                                                         monkeypatch):
        off = Rig(tmp_path / "off", monkeypatch, own=None).fill_first(
            12.3).trade()
        on = Rig(tmp_path / "on", monkeypatch).fill_first(12.3).trade()
        assert off.booked_at() == 15.0
        t = on.booked_at()
        assert 12.3 <= t <= 12.3 + SLICE + 1e-6
        e, = [x for x in on.early_steps() if x["t_in_window_s"] == t]
        assert e["wake"]["hint"] == [RUN.HINT_PRINT]
        assert e["wake"]["pulled_forward_s"] == pytest.approx(15.0 - t)
        # the SAME completion order, through the same step, just sooner
        assert on.sent()[:2] == off.sent()[:2]
        assert on.times("submit")[1] == t and off.times("submit")[1] == 15.0
        # the early step REPLACED the step due at 15 s: the next is at 20 s
        ts = on.step_times()
        assert ts[:5] == [0.0, 5.0, 10.0, t, 20.0]
        # and it was the whole step: halts and account risk read at it
        assert t in on.halt_calls and t in on.risk_calls

    def test_a_hint_without_a_fill_books_nothing(self, tmp_path,
                                                 monkeypatch):
        """A print at our price that was NOT our fill: the step runs early,
        its poll reads the order, inventory is unchanged, nothing is sent."""
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        s = r.session
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        assert r.t() == pytest.approx(6.3, abs=SLICE + 1e-6)
        assert r.calls == []                     # the hint itself: no call
        assert r.ex.inventory(M)["UP"]["qty"] == 0
        rep = full_step(r)
        assert rep["fills"] == [] and rep["placed"] == []
        assert r.ex.inventory(M)["UP"]["qty"] == 0
        assert [k for _t, k in r.calls] == ["order"]

    def test_inventory_changes_only_in_the_steps_poll(self, tmp_path,
                                                      monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        s = r.session
        vid = next(iter(r.ex.live_orders().values()))["venue_order_id"]
        r.at(6.3, lambda: r.venue.fill(vid))
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        # woken by the hint, and STILL not booked
        assert r.ex.inventory(M)["UP"]["qty"] == 0 and r.calls == []
        rep = full_step(r)
        assert [f["venue_order_id"] for f in rep["fills"]] == [vid]
        assert r.ex.inventory(M)["UP"]["qty"] > 0
        assert r.ex.poll()["fills"] == []                # booked once

    @pytest.mark.parametrize("px,hint", [("0.58", True), ("0.57", True),
                                         ("0.59", False), ("0.60", False)])
    def test_only_prints_at_or_through_our_price_are_hints(
            self, tmp_path, monkeypatch, px, hint):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, px)])
        RUN.wake_wait(r.session, STOP, None, {"ok": True})
        assert (r.t() < 7.0) is hint
        assert (r.t() == pytest.approx(10.0)) is (not hint)

    def test_a_down_order_is_hinted_by_prints_at_its_complement(
            self, tmp_path, monkeypatch):
        on = Rig(tmp_path, monkeypatch).fill_first(12.3)
        # v2 is the DOWN completion at 0.38: it rests as an offer at 0.62
        on.feed.prints += [(23.3, "0.61"), (27.3, "0.62")]
        on.trade()
        assert on.sent()[1][:2] == ("DOWN", "0.38")
        ts = [e["t_in_window_s"] for e in on.early_steps()]
        assert not any(23.0 < t < 24.0 for t in ts)      # 0.61: below it
        assert any(27.3 <= t <= 27.3 + SLICE + 1e-6 for t in ts)

    def test_the_top_of_book_leaving_our_price_is_a_hint_once(
            self, tmp_path, monkeypatch):
        # the bid drops below our 0.58 at 6.3 s and stays there
        r = resting(tmp_path, monkeypatch,
                    timeline=[(-100.0, GOOD), (6.3, ("0.55", "0.62"))])
        s = r.session
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        assert r.t() == pytest.approx(6.3, abs=SLICE + 1e-6)
        assert s._wake["fill"]["early"]["why"] == [RUN.HINT_BOOK]
        # that step runs (order still resting): the same book is not a
        # second hint for the same order
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        assert s._wake["fill"]["steps"] == 1
        assert s._wake["fill"]["hints"] == {RUN.HINT_BOOK: 1}

    def test_an_owned_order_update_is_a_hint(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s = r.session
        vid = next(iter(r.ex.live_orders().values()))["venue_order_id"]
        r.at(6.3, lambda: s.note_order_event(vid, "FILL"))
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        assert r.t() == pytest.approx(6.3, abs=SLICE + 1e-6)
        assert s._wake["fill"]["early"]["why"] == [RUN.HINT_ORDER_EVENT]
        assert r.calls == []

    def test_no_open_order_no_hint(self, tmp_path, monkeypatch):
        """Flat: prints, reconnects and gaps start nothing early."""
        r = Rig(tmp_path, monkeypatch, prints=storm(start=0.3),
                venue_kw={"preflight": "FAILED"})
        r.at(100.0, lambda: setattr(r.feed, "connects", 2))
        r.trade()
        assert r.venue.sent == [] and r.early_steps() == []
        assert r.own()["early_reconciliation_steps"] == 0
        assert r.own()["hints"][RUN.HINT_FEED_RECONNECT] == 1


# ======================================================================
# 3. DEDUPLICATION
# ======================================================================
class TestDeduplication:

    def test_a_print_is_used_once(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        s = r.session
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        t1 = r.t()
        assert t1 < 7.0
        # the print is still in the feed's buffer for the rest of the run
        assert len(r.feed.trades(M)) == 1
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        # no second early step: the next ran at its (replaced) deadline
        assert r.t() == pytest.approx(15.0)
        assert s._wake["fill"]["steps"] == 1
        assert s._wake["fill"]["hints"] == {RUN.HINT_PRINT: 1}

    def test_two_prints_at_the_same_instant_are_both_seen_once(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch,
                    prints=[(6.3, "0.70"), (6.3, "0.70"), (6.3, "0.70")])
        s = r.session
        st = s._wake
        RUN.wake_wait(s, STOP, None, {"ok": True})        # nothing at 0.70
        assert r.t() == pytest.approx(10.0)
        assert (st["fill"]["mark_t"], st["fill"]["mark_n"]) == (
            WS_T + 6.3, 3)
        # a fourth print with the SAME receipt time, at our price
        r.feed.prints.append((6.3, OWN_PX))
        RUN.wake_wait(s, STOP, None, {"ok": True})
        assert st["fill"]["hints"] == {RUN.HINT_PRINT: 1}

    def test_repeated_order_updates_with_one_sequence_number(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s = r.session
        vid = next(iter(r.ex.live_orders().values()))["venue_order_id"]
        for at in (6.3, 6.4, 6.5, 11.2, 11.3):
            r.at(at, lambda: s.note_order_event(vid, "FILL", seq=41,
                                                conn="c1"))
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        assert r.t() < 7.0                               # the first one
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        assert r.t() == pytest.approx(15.0)              # no second
        fl = s._wake["fill"]
        assert fl["steps"] == 1 and fl["duplicates"] == 4
        assert fl["hints"] == {RUN.HINT_ORDER_EVENT: 1}

    def test_a_storm_of_hints_is_one_early_step_per_interval(
            self, tmp_path, monkeypatch):
        r = Rig(tmp_path, monkeypatch, prints=storm(every=0.1),
                env={RUN.OWN_FILL_MAX_STEPS_ENV: "60"}).trade()
        ts = r.step_times()
        assert len(r.early_steps()) > 20
        # never two steps closer than the minimum gap ...
        assert min(b - a for a, b in zip(ts, ts[1:])) >= (
            RUN.OWN_FILL_MIN_GAP_S - 1e-6)
        # ... and never more than one step in any STEP_S interval grid slot
        # beyond what the original loop has: step k is not before (k-1)*5
        assert all(t >= (i - 1) * RUN.STEP_S - 1e-6
                   for i, t in enumerate(ts))
        coids = [x["client_order_id"] for x in r.venue.sent]
        assert len(coids) == len(set(coids))
        assert len(r.ex.live_orders()) <= X.live_order_bound()


# ======================================================================
# 4. SEQUENCE GAPS AND RECONNECTS ASK FOR A RECONCILIATION
# ======================================================================
class TestGapsAndReconnects:

    def _wait(self, r):
        assert RUN.wake_wait(r.session, STOP, None, {"ok": True}) is None
        return r.session._wake["fill"]

    def test_a_skipped_sequence_number(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s = r.session
        vid = next(iter(r.ex.live_orders().values()))["venue_order_id"]
        r.at(5.2, lambda: s.note_order_event(vid, "ORDER_UPDATE", seq=1,
                                             conn="c1"))
        fl = self._wait(r)
        assert fl["early"]["why"] == [RUN.HINT_ORDER_EVENT]
        r.at(r.t() - 0.0 + 6.0, lambda: s.note_order_event(
            vid, "ORDER_UPDATE", seq=4, conn="c1"))       # 2 and 3 missing
        fl = self._wait(r)
        assert RUN.HINT_STREAM_GAP in fl["early"]["why"]
        assert fl["hints"][RUN.HINT_STREAM_GAP] == 1
        assert r.calls == []

    def test_an_unreadable_sequence_number_is_a_gap(self, tmp_path,
                                                    monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s = r.session
        vid = next(iter(r.ex.live_orders().values()))["venue_order_id"]
        r.at(6.3, lambda: s.note_order_event(vid, "FILL", seq="?",
                                             conn="c1"))
        fl = self._wait(r)
        assert fl["early"]["why"] == [RUN.HINT_STREAM_GAP]
        assert r.t() < 7.0

    def test_a_new_stream_connection(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s = r.session
        vid = next(iter(r.ex.live_orders().values()))["venue_order_id"]
        r.at(5.2, lambda: s.note_order_event(vid, "ORDER_UPDATE", seq=9,
                                             conn="c1"))
        self._wait(r)
        # a new connection restarts its numbering: 1 is NOT a duplicate
        r.at(r.t() + 6.0, lambda: s.note_order_event(
            vid, "ORDER_UPDATE", seq=1, conn="c2"))
        fl = self._wait(r)
        assert fl["early"]["why"] == [RUN.HINT_STREAM_RECONNECT,
                                      RUN.HINT_ORDER_EVENT]
        assert fl["duplicates"] == 0

    def test_the_feed_reconnecting(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        r.at(6.3, lambda: setattr(r.feed, "connects", 2))
        fl = self._wait(r)
        assert r.t() == pytest.approx(6.3, abs=SLICE + 1e-6)
        assert fl["early"]["why"] == [RUN.HINT_FEED_RECONNECT]

    def test_the_feed_dropping_and_coming_back(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        r.at(5.5, lambda: setattr(r.feed, "connected", False))
        r.at(7.5, lambda: setattr(r.feed, "connected", True))
        fl = self._wait(r)
        # down: no hint, nothing early. Back: a reconciliation is asked for
        assert r.t() == pytest.approx(7.5, abs=SLICE + 1e-6)
        assert fl["early"]["why"] == [RUN.HINT_FEED_RECONNECT]

    def test_while_the_feed_is_down_the_cadence_is_the_reconciliation(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        r.feed.connected = False
        r.feed.trades = lambda slug: (_ for _ in ()).throw(OSError("down"))
        r.session._wake["fill"]["was_connected"] = False
        self._wait(r)
        assert r.t() == pytest.approx(10.0)              # the due step
        assert r.session._wake["fill"]["steps"] == 0

    def test_prints_lost_from_the_rolling_buffer(self, tmp_path,
                                                 monkeypatch):
        """The buffer is full and holds nothing we have seen: prints were
        lost between two looks. None is at our price; a reconciliation is
        asked for all the same."""
        r = resting(tmp_path, monkeypatch, prints=[(5.0, "0.70")])
        r.feed.keep = 5
        monkeypatch.setattr(RUN, "OWN_FILL_PRINT_BUFFER", 5)
        r.session._wake["fill"]["mark_t"] = WS_T + 5.0
        r.session._wake["fill"]["mark_n"] = 1
        r.feed.prints += [(6.30 + i / 1000.0, "0.70") for i in range(8)]
        fl = self._wait(r)
        assert r.t() < 7.0
        assert fl["early"]["why"] == [RUN.HINT_PRINT_GAP]


# ======================================================================
# 5. FAIL CLOSED ON ANY DOUBT ABOUT AN OPEN ORDER
# ======================================================================
class TestFailClosed:

    def _held(self, r, why):
        s = r.session
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        fl = s._wake["fill"]
        # the step ran at its deadline, not early
        assert r.t() == pytest.approx(10.0)
        assert fl["steps"] == 0 and fl["early"] is None
        assert fl["held"] == {why: 1}
        # NOTHING signed was sent by the hint ...
        assert r.calls == []
        # ... and the halts WERE read at the wake that dropped it
        assert len(r.halt_calls) == 1 and 6.3 <= r.halt_calls[0] <= 7.4

    def test_an_uncertain_order(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        (coid, row), = r.ex.live_orders().items()
        # its read fails: the ledger marks it UNCERTAIN and halts
        r.venue.read_error[row["venue_order_id"]] = 1
        assert r.ex.poll()["uncertain"] == [coid]
        assert r.ex.live_orders()[coid]["state"] == X.UNCERTAIN
        r.calls.clear()
        self._held(r, "LEDGER_HALTED")

    def test_an_uncertain_order_on_an_unhalted_ledger(self, tmp_path,
                                                     monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        (coid, _row), = r.ex.live_orders().items()
        r.ex._ledger["orders"][coid]["state"] = X.UNCERTAIN
        self._held(r, "ORDER_STATE_UNKNOWN")

    def test_an_order_with_no_venue_id(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        (coid, _row), = r.ex.live_orders().items()
        r.ex._ledger["orders"][coid]["venue_order_id"] = None
        self._held(r, "ORDER_STATE_UNKNOWN")

    def test_a_pending_cancel(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        (coid, row), = r.ex.live_orders().items()
        r.venue.lag[row["venue_order_id"]] = 99
        res = r.ex._cancel(coid, r.session._now(), [])
        assert res["sent"] and not res["terminal"]
        r.calls.clear()
        self._held(r, "CANCEL_PENDING")

    def test_an_unreadable_ledger(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])

        def boom():
            raise RuntimeError("ledger")
        r.ex.live_orders = boom
        self._held(r, "LEDGER_UNREADABLE")

    def test_an_update_for_an_order_the_ledger_does_not_own(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(8.0, OWN_PX)])
        s = r.session
        r.at(6.3, lambda: s.note_order_event("not-ours", "FILL"))
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        assert r.t() == pytest.approx(10.0)
        fl = s._wake["fill"]
        assert fl["steps"] == 0 and r.calls == []
        assert set(fl["held"]) == {"ORDER_EVENT_FOR_UNKNOWN_ORDER"}
        assert r.halt_calls                               # halts were read
        # ... and it holds for the rest of the window
        r.feed.prints.append((11.0, OWN_PX))
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        assert r.t() == pytest.approx(15.0) and fl["steps"] == 0

    def test_a_halt_found_when_a_hint_is_dropped_cancels_at_once(
            self, tmp_path, monkeypatch):
        """Hint dropped (cancel pending elsewhere is simulated by a halted
        gate): the halt read at that wake finds the shared halt engaged and
        the loop's own blocked branch is run now, not at the deadline."""
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        s = r.session
        (coid, _row), = r.ex.live_orders().items()
        r.ex._ledger["orders"][coid]["state"] = X.UNCERTAIN
        halt = s.halt_fn
        s.halt_fn = lambda: (halt(), {"ok": False, "reason": "TEST"})[1]
        wk = RUN.wake_wait(s, STOP, None, {"ok": True})
        assert wk == {"kind": RUN.WAKE_HALT, "decide": False,
                      "trigger": "FILL_HINT_HELD",
                      "held": "ORDER_STATE_UNKNOWN"}
        assert r.t() < 7.5

    def test_an_engaged_halt_blocks_the_early_step_itself(self, tmp_path,
                                                          monkeypatch):
        """The hint is taken; the step it starts is the ordinary step, whose
        gates read the halt first: our order is cancelled, nothing placed."""
        state = {"ok": True}
        r = Rig(tmp_path, monkeypatch, prints=[(12.3, OWN_PX)],
                halt=lambda: dict(state))
        r.at(11.0, lambda: state.update(ok=False, reason="TEST"))
        r.trade()
        assert r.kinds("L5_BTC5M_BLOCKED")
        assert [c[0] for c in r.venue.cancelled] == ["v1"]
        assert r.times("cancel")[0] == pytest.approx(12.3, abs=SLICE + 1e-6)
        assert len(r.venue.sent) == 1


# ======================================================================
# 6. SERIALIZATION: ONE LOOP THREAD, ONE DECISION AT A TIME
# ======================================================================
class TestSerialization:

    def test_steps_never_overlap_under_hints_from_other_threads(
            self, tmp_path, monkeypatch):
        r = Rig(tmp_path, monkeypatch, busy(), flag="ON",
                prints=storm(every=0.2),
                env={RUN.OWN_FILL_MAX_STEPS_ENV: "60"})
        loop_thread = threading.current_thread()
        seen_threads = set()
        step = r.ex.step

        def watched(**kw):
            seen_threads.add(threading.current_thread())
            return step(**kw)
        r.ex.step = watched           # inside the rig's one-at-a-time guard
        stop = threading.Event()

        def hammer(i):
            n = 0
            while not stop.is_set() and n < 4000:
                r.session.note_order_event("v%d" % (1 + n % 3), "FILL",
                                           seq=n, conn="t%d" % i)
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
        assert seen_threads == {loop_thread}
        assert r.in_step == 0
        ts = r.step_times()
        assert ts == sorted(ts) and len(ts) == len(set(ts))
        coids = [x["client_order_id"] for x in r.venue.sent]
        assert len(coids) == len(set(coids))

    def test_the_hook_only_appends(self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s = r.session
        before = (r.ex.orders(), r.t(), list(r.calls))
        s.note_order_event("v1", "FILL", seq=3, conn="c")
        assert (r.ex.orders(), r.t(), list(r.calls)) == before
        ev = s._wake_order_events[-1]
        assert tuple(ev) == ("v1", "FILL") and (ev.seq, ev.conn) == (3, "c")


# ======================================================================
# 7. THE REQUEST BUDGET
# ======================================================================
def signed(r, name="order"):
    return r.n(name)


class TestRequestBudget:

    def test_the_next_step_is_where_it_would_have_been(self, tmp_path,
                                                       monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        s = r.session
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        t = r.t()
        assert t < 7.0 and s._wake["deadline"] == pytest.approx(WS_T + 10.0)
        r.clock.t += 0.25                    # the early step takes 0.25 s
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        # due at 10 + 0.25 + 5: where the step after the replaced one would
        # have been had that one run at 10 s and taken as long
        assert r.t() == pytest.approx(15.25)
        assert s._wake["fill"]["steps"] == 1

    def test_no_second_early_step_inside_the_interval_already_used(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX),
                                                   (7.6, OWN_PX),
                                                   (9.0, OWN_PX)])
        s = r.session
        RUN.wake_wait(s, STOP, None, {"ok": True})
        r.clock.t += 0.25
        assert RUN.wake_wait(s, STOP, None, {"ok": True}) is None
        # the hints at 7.6 and 9.0 waited until the replaced step's own
        # time (10 s + its 0.25 s) had passed: one step, not two
        assert 10.25 <= r.t() <= 10.25 + SLICE + 1e-6
        assert s._wake["fill"]["steps"] == 2
        assert s._wake["fill"]["early"]["hint_age_s"] > 2.5

    def test_a_hint_after_the_replaced_deadline_may_use_the_next_interval(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX),
                                                   (9.0, OWN_PX),
                                                   (12.0, OWN_PX)])
        s = r.session
        RUN.wake_wait(s, STOP, None, {"ok": True})
        RUN.wake_wait(s, STOP, None, {"ok": True})
        # 9.0 was held until the replaced deadline (10 s) had passed
        assert r.t() == pytest.approx(10.0, abs=SLICE + 1e-6)
        RUN.wake_wait(s, STOP, None, {"ok": True})
        assert r.t() == pytest.approx(15.0, abs=SLICE + 1e-6)
        assert s._wake["fill"]["steps"] == 3

    def test_never_sooner_than_the_minimum_gap_after_a_step(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(5.2, OWN_PX)])
        RUN.wake_wait(r.session, STOP, None, {"ok": True})
        assert r.t() == pytest.approx(5.0 + RUN.OWN_FILL_MIN_GAP_S,
                                      abs=SLICE + 1e-6)

    def test_no_early_step_in_the_windows_last_interval(self, tmp_path,
                                                        monkeypatch):
        r = resting(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        s = r.session
        stop_at = WS_T + 9.0          # the original loop runs no more steps
        assert RUN.wake_wait(s, stop_at, None, {"ok": True}) is None
        assert r.t() == pytest.approx(9.0)
        assert s._wake["fill"]["held"] == {"LAST_INTERVAL": 1}

    @pytest.mark.parametrize("cap", ["0", "3"])
    def test_the_per_window_cap(self, tmp_path, monkeypatch, cap):
        r = Rig(tmp_path, monkeypatch, prints=storm(),
                env={RUN.OWN_FILL_MAX_STEPS_ENV: cap}).trade()
        assert len(r.early_steps()) == int(cap)
        assert r.own()["early_reconciliation_steps"] == int(cap)
        assert r.own()["hints_dropped"].get("FILL_STEP_CAP", 0) > 0

    @pytest.mark.parametrize("name,prints,fills,cap", [
        ("storm_never_fills", storm(), (), "60"),
        ("storm_default_cap", storm(), (), None),
        ("dense_storm", storm(every=0.1), (), "60"),
        ("one_fill", [], (12.3,), None),
        ("fills_and_storm", storm(every=0.7), (12.3, 33.1, 61.7), "60"),
    ])
    @pytest.mark.parametrize("event_wakeup", [None, "ON"])
    def test_signed_reads_per_window_do_not_rise(
            self, tmp_path, monkeypatch, name, prints, fills, cap,
            event_wakeup, capsys):
        def run(path, own):
            r = Rig(path, monkeypatch, busy() if event_wakeup else QUIET,
                    own=own, flag=event_wakeup, prints=prints,
                    env=({RUN.OWN_FILL_MAX_STEPS_ENV: cap} if cap else None))
            for i, t in enumerate(fills):
                r.at(t, lambda r=r, i=i: (
                    len(r.venue.by_oid) > i
                    and r.venue.fill(list(r.venue.by_oid)[i])))
                r.feed.prints = sorted(r.feed.prints + [(t, OWN_PX)])
            return r.trade()
        off = run(tmp_path / "off", None)
        on = run(tmp_path / "on", "ON")
        n_off = len([e for e in off.steps("RECONCILE")] if event_wakeup
                    else off.steps())
        n_on = len(on.steps("RECONCILE"))
        # an early step REPLACES a due step: never more steps in a window
        assert n_on <= n_off
        assert on.summary()["reconciliation_steps"] <= (
            off.summary()["reconciliation_steps"] if event_wakeup else n_off)
        # one signed order read per open order per step, and no more: the
        # reads can exceed the flag-off count only by orders that exist
        # sooner, never by extra polling passes
        bound = X.live_order_bound()
        assert signed(on) <= n_on * bound
        # account reads accompany submissions only (never a hint)
        assert on.n("open_orders") == on.n("submit") == on.n("positions")
        with capsys.disabled():
            print("\nLOCAL SYNTHETIC signed requests per 5-minute window "
                  "[%s, event_wakeup=%s]: " % (name, event_wakeup)
                  + "  ".join("%s off=%d on=%d" % (
                      k, off.n(k), on.n(k)) for k in EW.SIGNED)
                  + "  steps off=%d on=%d early=%d" % (
                      n_off, n_on, len(on.early_steps())))
        if not fills:
            # nothing ever fills, so both runs make the same decisions:
            # the signed ORDER READS are then not allowed to rise at all
            assert signed(on) <= signed(off)
            assert on.sent() == off.sent()[:len(on.sent())]

    def test_a_hint_itself_sends_nothing(self, tmp_path, monkeypatch):
        """Every signed call in a storm window is made inside a step."""
        r = Rig(tmp_path, monkeypatch, prints=storm(every=0.1),
                env={RUN.OWN_FILL_MAX_STEPS_ENV: "60"}).trade()
        steps = set(r.step_times()) | {
            e["t_in_window_s"] for e in r.kinds("L5_BTC5M_BLOCKED")}
        assert {round(t, 2) for t, _k in r.calls
                if t < 290.0} <= {round(t, 2) for t in steps}


# ======================================================================
# 8. LOCAL SYNTHETIC LATENCY (simulated clock; NOT a venue measurement)
# ======================================================================
#: ASSUMED round trips, charged to the simulated clock per venue call.
RTT = {"order": 0.08, "open_orders": 0.06, "positions": 0.06,
       "submit": 0.12, "cancel": 0.10}


def with_rtt(r):
    for name, cost in RTT.items():
        real = getattr(r.venue, name)

        def slow(*a, _real=real, _cost=cost, **k):
            out = _real(*a, **k)
            r.clock.t += _cost
            return out
        setattr(r.venue, name, slow)
    return r


def dist(xs):
    xs = sorted(xs)
    q = lambda f: xs[min(len(xs) - 1, int(f * len(xs)))]   # noqa: E731
    return "n=%d min=%.2f median=%.2f p90=%.2f max=%.2f mean=%.2f" % (
        len(xs), xs[0], q(0.5), q(0.9), xs[-1], statistics.mean(xs))


class TestLocalSyntheticLatency:

    @pytest.mark.parametrize("print_delay", [0.0, 0.25, None],
                             ids=["print_at_fill", "print_250ms_after",
                                  "no_print"])
    def test_fill_to_decision_and_decision_to_send(self, tmp_path,
                                                   monkeypatch,
                                                   print_delay, capsys):
        """One resting order, filled at 40 different moments of an interval.
        fill -> decision: from the venue filling it to the START of the step
        whose signed poll books it. decision -> send: from that start to the
        completion order's submit RETURNING (poll + account reads + submit
        at the assumed round trips)."""
        out = {"off": ([], []), "on": ([], [])}
        offsets = [round(10.3 + 0.125 * i, 3) for i in range(40)]
        for i, at in enumerate(offsets):
            for own, key in ((None, "off"), ("ON", "on")):
                r = with_rtt(Rig(tmp_path / ("%s%d" % (key, i)),
                                 monkeypatch, own=own))
                r.fill_first(at, print_delay=print_delay).trade()
                t_dec = r.booked_at()
                assert t_dec is not None
                sends = [t for t in r.times("submit") if t >= t_dec]
                assert sends, "the fill did not lead to a completion"
                out[key][0].append(t_dec - at)
                out[key][1].append(sends[0] + RTT["submit"] - t_dec)
        f_off, f_on = out["off"][0], out["on"][0]
        with capsys.disabled():
            print("\nLOCAL SYNTHETIC (simulated clock, assumed round trips "
                  "%s; NOT a venue measurement) [%s]" % (
                      RTT, "print %s s after the fill" % print_delay
                      if print_delay is not None else "no print"))
            for key in ("off", "on"):
                print("  flag %-3s fill->decision  %s" % (
                    key, dist(out[key][0])))
                print("  flag %-3s decision->send  %s" % (
                    key, dist(out[key][1])))
        if print_delay is None:
            # no hint reaches the process: exactly the flag-off behaviour
            assert f_on == f_off
            return
        # with a hint: bounded by its arrival + the minimum gap + a slice
        lim = (print_delay + RUN.OWN_FILL_MIN_GAP_S + SLICE
               + max(RTT.values()) + 1e-6)
        assert max(f_on) <= lim
        assert statistics.median(f_on) <= print_delay + 2 * SLICE + 0.1
        assert statistics.mean(f_on) < statistics.mean(f_off)
        # the same step makes the decision either way: the send is not
        # slower for having started early
        assert max(out["on"][1]) <= max(out["off"][1]) + 1e-6
