"""L5_BTC5M_OWN_FILL_WAKE_REPAY: no long wait after an early step, and still
not one more step.

Without it (the own-fill wake as first written) a reconciliation step taken
x seconds early is followed by a wait of STEP_S + x: up to about 2 x STEP_S
with an order resting and nothing reading it. With it the wait from the end
of one reconciliation step to the start of the next is at most
STEP_S + OWN_FILL_REPAY_S, and the window has no more steps than with every
flag off.

Deterministic and offline, on the rig of tests/test_l5_btc5m_own_fill_wake.
EVERY TIME HERE IS LOCAL SYNTHETIC: a simulated clock, steps that take no
time unless a test charges an ASSUMED round trip. Nothing is a venue
measurement.

WORST-CASE RECONCILIATION AGE (the longest wait between two consecutive
loop iterations, each of which reads every open order of ours), proved for:
no hints; consecutive hints (prints, and private-stream events); a pending
cancel / an uncertain order; a stream reconnect; a halt.
"""
from __future__ import annotations

import datetime as dt

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_order_stream as OS
from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_event_wakeup import QUIET, WS_T, busy, fingerprint
from tests.test_l5_btc5m_own_fill_wake import (
    OWN_PX, SLICE, STOP, Rig, resting, storm)
from tests.test_l5_btc5m_private_order_stream import (
    bridge, row, snap, upd, vid_of)

STEP = RUN.STEP_S
REPAY = RUN.OWN_FILL_REPAY_S
BOUND = STEP + REPAY
EPS = 1e-6
ENVS = (RUN.OWN_FILL_WAKE_ENV, RUN.OWN_FILL_MAX_STEPS_ENV,
        RUN.OWN_FILL_REPAY_ENV, OS.STREAM_ENV, OS.SHADOW_ENV)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    monkeypatch.setattr(OS, "ACTIVE", None)
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)


def rig(path, monkeypatch, timeline=None, *, repay="ON", **kw):
    env = dict(kw.pop("env", None) or {})
    env.setdefault(RUN.OWN_FILL_MAX_STEPS_ENV, "60")
    if repay is not None:
        env[RUN.OWN_FILL_REPAY_ENV] = repay
    else:
        monkeypatch.delenv(RUN.OWN_FILL_REPAY_ENV, raising=False)
    return Rig(path, monkeypatch, timeline or QUIET, env=env, **kw)


def iterations(r):
    """When the loop body ran: steps and blocked iterations."""
    return sorted(set(r.step_times()) | {blocked_t(e)
                                         for e in r.kinds("L5_BTC5M_BLOCKED")})


def blocked_t(e):
    return round(dt.datetime.fromisoformat(e["utc"]).timestamp() - WS_T, 3)


def waits(r):
    ts = iterations(r)
    return [round(b - a, 6) for a, b in zip(ts, ts[1:])]


def wait(r, stop=STOP):
    assert RUN.wake_wait(r.session, stop, None, {"ok": True}) is None
    return r.session._wake["fill"]


def resting_repay(tmp_path, monkeypatch, **kw):
    monkeypatch.setenv(RUN.OWN_FILL_REPAY_ENV, "ON")
    r = resting(tmp_path, monkeypatch, **kw)
    monkeypatch.setenv(RUN.OWN_FILL_REPAY_ENV, "ON")
    RUN.wake_begin(r.session)
    assert r.session._wake["fill"]["cfg"].get("repay") is True
    return r


# ======================================================================
# 1. THE SWITCH
# ======================================================================
class TestSwitch:

    @pytest.mark.parametrize("v", [None, "", "on", "1", "true", "OFF"])
    def test_only_the_exact_spelling(self, monkeypatch, v):
        monkeypatch.setenv(RUN.OWN_FILL_WAKE_ENV, "ON")
        if v is not None:
            monkeypatch.setenv(RUN.OWN_FILL_REPAY_ENV, v)
        assert RUN.own_fill_repay_on() is False
        assert "repay" not in RUN.own_fill_config()
        monkeypatch.setenv(RUN.OWN_FILL_REPAY_ENV, "ON")
        assert RUN.own_fill_repay_on() is True
        assert RUN.own_fill_config()["repay"] is True

    def test_it_does_nothing_without_own_fill_wake(self, tmp_path,
                                                   monkeypatch):
        monkeypatch.setenv(RUN.OWN_FILL_REPAY_ENV, "ON")
        assert RUN.own_fill_repay_on() is False
        on = Rig(tmp_path / "a", monkeypatch, QUIET, own=None,
                 prints=storm(), env={RUN.OWN_FILL_REPAY_ENV: "ON"}).trade()
        off = Rig(tmp_path / "b", monkeypatch, QUIET, own=None,
                  prints=storm()).trade()
        assert fingerprint(on) == fingerprint(off)

    def test_the_constants(self):
        assert REPAY == 0.5 and RUN.OWN_FILL_MAX_DEBT_S == STEP
        assert BOUND < 2 * STEP


# ======================================================================
# 2. NO HINTS: THE ORIGINAL CADENCE, EXACTLY
# ======================================================================
class TestNoHints:

    @pytest.mark.parametrize("timeline", [QUIET, busy()],
                             ids=["quiet", "busy"])
    def test_nothing_owed_nothing_changes(self, tmp_path, monkeypatch,
                                          timeline):
        on = rig(tmp_path / "on", monkeypatch, timeline).trade()
        base = rig(tmp_path / "base", monkeypatch, timeline,
                   repay=None).trade()
        off = Rig(tmp_path / "off", monkeypatch, timeline, own=None).trade()
        assert on.early_steps() == []
        assert on.step_times() == base.step_times() == off.step_times()
        assert max(waits(on)) == pytest.approx(STEP)
        assert on.calls == base.calls == off.calls
        assert on.venue.sent == off.venue.sent
        assert on.own()["max_owed_s"] == 0 == on.own()["owed_at_end_s"]

    def test_a_fill_with_no_hint_is_booked_at_the_due_step(self, tmp_path,
                                                           monkeypatch):
        on = rig(tmp_path / "on", monkeypatch)
        on.fill_first(12.3, print_delay=None).trade()
        assert on.booked_at() == pytest.approx(15.0)
        assert max(waits(on)) == pytest.approx(STEP)


# ======================================================================
# 3. THE GAP, WITH AND WITHOUT REPAY
# ======================================================================
class TestTheGapIsClosed:

    def test_one_early_step(self, tmp_path, monkeypatch):
        base = rig(tmp_path / "base", monkeypatch, repay=None)
        base.fill_first(12.3).trade()
        on = rig(tmp_path / "on", monkeypatch).fill_first(12.3).trade()
        t = on.booked_at()
        assert 12.3 <= t <= 12.3 + SLICE + EPS and t == base.booked_at()
        # without REPAY the next step is the grid's: 20 s, 7.6 s later
        tb = base.step_times()
        assert tb[tb.index(t) + 1] == pytest.approx(20.0)
        assert max(waits(base)) == pytest.approx(20.0 - t)
        assert max(waits(base)) > BOUND + 2.0
        # with REPAY it is STEP_S + OWN_FILL_REPAY_S later, and so on
        # until the 15 - t pulled forward has been repaid
        ts = on.step_times()
        i = ts.index(t)
        assert ts[i + 1] == pytest.approx(t + BOUND)
        assert max(waits(on)) <= BOUND + EPS
        assert on.own()["max_wait_between_steps_s"] <= BOUND + EPS
        assert on.own()["max_owed_s"] == pytest.approx(15.0 - t)
        assert on.own()["owed_at_end_s"] == 0
        # repaid: the steps are back on the original grid
        assert ts[-1] == base.step_times()[-1]
        assert len(ts) == len(base.step_times())

    def test_the_wait_after_an_early_step_that_took_time(self, tmp_path,
                                                         monkeypatch):
        r = resting_repay(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        fl = wait(r)
        t = r.t()
        assert t < 7.0 and fl["early"] is not None
        r.clock.t += 0.25                     # the early step takes 0.25 s
        fl = wait(r)
        assert r.t() == pytest.approx(t + 0.25 + BOUND)
        assert fl["debt"] == pytest.approx(10.0 - t - REPAY)
        # each later wait repays another OWN_FILL_REPAY_S, then none
        owed = fl["debt"]
        while owed > EPS:
            t0 = r.t()
            fl = wait(r)
            assert r.t() - t0 == pytest.approx(STEP + min(REPAY, owed))
            owed = fl["debt"]
        t0 = r.t()
        wait(r)
        assert r.t() - t0 == pytest.approx(STEP)


# ======================================================================
# 4. CONSECUTIVE HINTS
# ======================================================================
def stream_storm(r, every, start=5.3, stop=290.0):
    b = bridge(r.session)
    t, n = start, 0
    while t < stop:
        r.at(round(t, 3), lambda n=n: [
            b.stream.ingest(upd(v, xid="x%d" % n))
            for v in list(r.venue.by_oid)])
        t += every
        n += 1
    return b


class TestConsecutiveHints:

    @pytest.mark.parametrize("source", ["prints", "stream"])
    @pytest.mark.parametrize("every", [0.1, 0.3, 0.7, 2.3, 6.1])
    @pytest.mark.parametrize("event_wakeup", [None, "ON"])
    def test_worst_wait_and_step_count(self, tmp_path, monkeypatch, source,
                                       every, event_wakeup):
        tl = busy() if event_wakeup else QUIET
        off = Rig(tmp_path / "off", monkeypatch, tl, own=None,
                  flag=event_wakeup).trade()
        on = rig(tmp_path / "on", monkeypatch, tl, flag=event_wakeup,
                 prints=storm(every=every) if source == "prints" else ())
        if source == "stream":
            stream_storm(on, every)
        on.trade()
        assert on.early_steps(), "no early step: nothing was tested"
        recon = (on.steps("RECONCILE") if event_wakeup else on.steps())
        ts = [e["t_in_window_s"] for e in recon]
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        # THE BOUND: never more than STEP_S + OWN_FILL_REPAY_S
        assert max(gaps) <= BOUND + EPS
        assert on.own()["max_wait_between_steps_s"] <= BOUND + EPS
        # never more owed than the cap, and nothing owed at the stop
        assert on.own()["max_owed_s"] <= RUN.OWN_FILL_MAX_DEBT_S + EPS
        assert on.own()["owed_at_end_s"] == 0
        # THE BUDGET: not one more step than with every flag off, and one
        # signed read per open order per step
        n_off = len(off.steps("RECONCILE") if event_wakeup else off.steps())
        assert len(recon) <= n_off
        assert on.n("order") <= len(recon) * X.live_order_bound()
        assert on.n("open_orders") == on.n("submit") == on.n("positions")
        # every signed call inside a loop iteration: a hint sends nothing
        if not event_wakeup:
            its = {round(t, 2) for t in iterations(on)}
            assert {round(t, 2) for t, _k in on.calls if t < 290.0} <= its

    def test_the_same_window_without_repay_waits_longer(self, tmp_path,
                                                        monkeypatch):
        base = rig(tmp_path / "base", monkeypatch, repay=None,
                   prints=storm(every=6.1)).trade()
        on = rig(tmp_path / "on", monkeypatch,
                 prints=storm(every=6.1)).trade()
        assert max(waits(base)) > BOUND + 0.5
        assert max(waits(on)) <= BOUND + EPS

    def test_what_moving_the_steps_does_to_clock_driven_requotes(
            self, tmp_path, monkeypatch, capsys):
        """STATED, NOT HIDDEN. Nothing fills, so every run makes the same
        decisions -- at the steps it has. REPAY keeps the step COUNT but
        runs steps up to OWN_FILL_MAX_DEBT_S earlier while something is
        owed, and the controller requotes an order past its age limit at
        the first step that sees it. In this simulation that fits at most
        ONE more requote into the window than with the flag off; the orders
        themselves are the same orders in the same sequence."""
        off = Rig(tmp_path / "off", monkeypatch, QUIET, own=None,
                  prints=storm()).trade()
        base = rig(tmp_path / "base", monkeypatch, repay=None,
                   prints=storm()).trade()
        on = rig(tmp_path / "on", monkeypatch, prints=storm()).trade()
        assert len(on.steps()) <= len(off.steps())
        k = min(len(on.sent()), len(off.sent()))
        assert on.sent()[:k] == off.sent()[:k]
        assert len(on.sent()) <= len(off.sent()) + 1
        assert len(base.sent()) <= len(off.sent())
        with capsys.disabled():
            print("\nLOCAL SYNTHETIC no-fill print storm, one window: "
                  "steps off=%d wake=%d wake+repay=%d | submits off=%d "
                  "wake=%d wake+repay=%d | order reads off=%d wake=%d "
                  "wake+repay=%d | longest wait off=%.1f wake=%.1f "
                  "wake+repay=%.1f s" % (
                      len(off.steps()), len(base.steps()), len(on.steps()),
                      off.n("submit"), base.n("submit"), on.n("submit"),
                      off.n("order"), base.n("order"), on.n("order"),
                      max(waits(off)), max(waits(base)), max(waits(on))))


# ======================================================================
# 5. PENDING CANCEL / UNCERTAIN INVENTORY
# ======================================================================
class TestDoubt:

    def _owing(self, tmp_path, monkeypatch):
        """One early step taken, so time is owed; then a second hint."""
        r = resting_repay(tmp_path, monkeypatch,
                          prints=[(6.3, OWN_PX), (8.5, OWN_PX)])
        fl = wait(r)
        assert fl["early"] is not None and r.t() < 7.0
        return r, r.t()

    def _held(self, r, t1, why):
        r.calls.clear()
        fl = wait(r)
        # the hint was dropped, the halts were read, nothing was signed,
        # and the step ran at its deadline: STEP_S + OWN_FILL_REPAY_S on
        assert fl["steps"] == 1 and fl["held"].get(why) == 1
        assert r.t() == pytest.approx(t1 + BOUND)
        assert r.calls == [] and r.halt_calls

    def test_a_pending_cancel(self, tmp_path, monkeypatch):
        r, t1 = self._owing(tmp_path, monkeypatch)
        (coid, row_), = r.ex.live_orders().items()
        r.venue.lag[row_["venue_order_id"]] = 99
        res = r.ex._cancel(coid, r.session._now(), [])
        assert res["sent"] and not res["terminal"]
        self._held(r, t1, "CANCEL_PENDING")

    def test_an_uncertain_order(self, tmp_path, monkeypatch):
        r, t1 = self._owing(tmp_path, monkeypatch)
        (coid, _row), = r.ex.live_orders().items()
        r.ex._ledger["orders"][coid]["state"] = X.UNCERTAIN
        self._held(r, t1, "ORDER_STATE_UNKNOWN")

    def test_a_halted_ledger(self, tmp_path, monkeypatch):
        r, t1 = self._owing(tmp_path, monkeypatch)
        (coid, row_), = r.ex.live_orders().items()
        r.venue.read_error[row_["venue_order_id"]] = 1
        assert r.ex.poll()["uncertain"] == [coid]
        self._held(r, t1, "LEDGER_HALTED")

    def test_doubt_with_nothing_owed_is_the_original_wait(self, tmp_path,
                                                          monkeypatch):
        r = resting_repay(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        (coid, _row), = r.ex.live_orders().items()
        r.ex._ledger["orders"][coid]["state"] = X.UNCERTAIN
        fl = wait(r)
        assert r.t() == pytest.approx(10.0) and fl["steps"] == 0
        assert fl["debt"] == 0

    def test_a_whole_window_with_an_order_that_stays_uncertain(
            self, tmp_path, monkeypatch):
        on = rig(tmp_path / "on", monkeypatch, prints=storm(every=0.7))
        off = Rig(tmp_path / "off", monkeypatch, QUIET, own=None)

        def doubt(r):
            def go():
                for row_ in r.ex._ledger["orders"].values():
                    if row_.get("venue_order_id"):
                        r.venue.read_error[row_["venue_order_id"]] = 10 ** 6
            return go
        on.at(40.0, doubt(on))
        off.at(40.0, doubt(off))
        on.trade()
        off.trade()
        assert max(waits(on)) <= BOUND + EPS
        assert len(iterations(on)) <= len(iterations(off))
        # no early step once the ledger has halted itself on the doubt
        assert all(e["t_in_window_s"] < 40.0 + BOUND
                   for e in on.early_steps())


# ======================================================================
# 6. STREAM RECONNECT
# ======================================================================
class TestStreamReconnect:

    def test_a_reconnect_is_an_early_step_then_one_bounded_wait(
            self, tmp_path, monkeypatch):
        r = resting_repay(tmp_path, monkeypatch)
        b = bridge(r.session)
        vid = vid_of(r)
        r.at(6.3, lambda: b.stream.ingest(upd(vid, xid="a")))
        fl = wait(r)
        t1 = r.t()
        assert fl["early"]["why"] == [RUN.HINT_ORDER_EVENT]

        def again():
            b.stream.note_disconnected("x")
            b.stream.note_connected()
            b.stream.ingest(snap([row(vid)]))
        r.at(t1 + 3.0, again)
        fl = wait(r)
        t2 = r.t()
        assert RUN.HINT_STREAM_RECONNECT in fl["early"]["why"]
        assert t2 - t1 <= BOUND + EPS
        fl = wait(r)
        assert r.t() - t2 == pytest.approx(BOUND)
        assert fl["debt"] <= RUN.OWN_FILL_MAX_DEBT_S + EPS
        assert r.calls == []

    def test_a_stream_that_keeps_reconnecting(self, tmp_path, monkeypatch):
        off = Rig(tmp_path / "off", monkeypatch, QUIET, own=None).trade()
        on = rig(tmp_path / "on", monkeypatch)
        b = bridge(on.session)

        def flap():
            b.stream.note_disconnected("x")
            b.stream.note_connected()
            b.stream.ingest(snap([row(v) for v in on.venue.by_oid]))
        t = 7.0
        while t < 290.0:
            on.at(t, flap)
            t += 3.7
        on.trade()
        assert b.counts["reconnect_hints"] > 5
        assert max(waits(on)) <= BOUND + EPS
        assert len(on.steps()) <= len(off.steps())
        assert on.own()["owed_at_end_s"] == 0

    def test_a_stream_that_goes_away_is_the_cadence(self, tmp_path,
                                                    monkeypatch):
        on = rig(tmp_path / "on", monkeypatch)
        b = bridge(on.session)
        on.at(8.0, lambda: b.stream.note_disconnected("gone"))
        on.fill_first(12.3, print_delay=None)
        on.trade()
        assert on.booked_at() == pytest.approx(15.0)
        assert max(waits(on)) == pytest.approx(STEP)


# ======================================================================
# 7. HALT
# ======================================================================
class TestHalt:

    def test_a_halt_while_time_is_owed(self, tmp_path, monkeypatch):
        state = {"ok": True}
        on = rig(tmp_path / "on", monkeypatch, prints=storm(every=0.7),
                 halt=lambda: dict(state))
        off = Rig(tmp_path / "off", monkeypatch, QUIET, own=None,
                  halt=lambda: dict(state))
        on.at(31.0, lambda: state.update(ok=False, reason="TEST"))
        on.trade()
        assert on.kinds("L5_BTC5M_BLOCKED")
        state.clear()
        state.update(ok=True)
        off.at(31.0, lambda: state.update(ok=False, reason="TEST"))
        off.trade()
        # the loop keeps coming round at most STEP_S + OWN_FILL_REPAY_S
        # apart, halted or not, and no more often than the original
        assert max(waits(on)) <= BOUND + EPS
        assert len(iterations(on)) <= len(iterations(off))
        # the halt was acted on no later than the original loop's next
        # iteration would have been, and nothing was placed after it
        first_blocked = min(blocked_t(e)
                            for e in on.kinds("L5_BTC5M_BLOCKED"))
        assert first_blocked <= 31.0 + BOUND
        assert all(t <= first_blocked for t in on.times("submit"))
        assert not [e for e in on.early_steps()
                    if e["t_in_window_s"] > first_blocked]

    def test_a_dropped_hint_reads_the_halt_at_once(self, tmp_path,
                                                   monkeypatch):
        r = resting_repay(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        s = r.session
        (coid, _row), = r.ex.live_orders().items()
        r.ex._ledger["orders"][coid]["state"] = X.UNCERTAIN
        halt = s.halt_fn
        s.halt_fn = lambda: (halt(), {"ok": False, "reason": "TEST"})[1]
        wk = RUN.wake_wait(s, STOP, None, {"ok": True})
        assert wk["kind"] == RUN.WAKE_HALT and r.t() < 7.5


# ======================================================================
# 8. THE END OF THE WINDOW, AND SLOW STEPS
# ======================================================================
#: ASSUMED round trips, charged to the simulated clock per venue call.
RTT = {"order": 0.08, "open_orders": 0.06, "positions": 0.06,
       "submit": 0.12, "cancel": 0.10}


def with_rtt(r, scale=1.0):
    for name, cost in RTT.items():
        real = getattr(r.venue, name)

        def slow(*a, _real=real, _cost=cost * scale, **k):
            out = _real(*a, **k)
            r.clock.t += _cost
            return out
        setattr(r.venue, name, slow)
    return r


class TestWindowEnd:

    def test_no_early_step_that_could_not_be_repaid(self, tmp_path,
                                                    monkeypatch):
        r = resting_repay(tmp_path, monkeypatch, prints=[(6.3, OWN_PX)])
        stop = WS_T + 40.0           # 3.7 s owed needs 12 intervals: no
        fl = wait(r, stop)
        assert r.t() == pytest.approx(10.0) and fl["steps"] == 0
        assert fl["held"] == {"TOO_LATE_TO_REPAY": 1}
        assert r.halt_calls                      # the halts were read

    def test_no_more_owed_than_the_cap(self, tmp_path, monkeypatch):
        r = resting_repay(tmp_path, monkeypatch,
                          prints=[(6.3, OWN_PX), (7.9, OWN_PX)])
        fl = wait(r)
        t1 = r.t()
        owed = fl["debt"] + (10.0 - t1)          # booked at the next wait
        fl = wait(r)
        # the second hint waited until taking it owed no more than the cap
        assert fl["early"] is not None
        pull = fl["early"]["pulled_forward_s"]
        assert owed - REPAY + pull <= RUN.OWN_FILL_MAX_DEBT_S + 1e-3
        assert r.t() - t1 <= BOUND + EPS

    @pytest.mark.parametrize("scale", [1.0, 4.0])
    def test_steps_that_take_time(self, tmp_path, monkeypatch, scale):
        """ASSUMED round trips (local synthetic). The wait from the END of
        a step to the START of the next stays inside the bound, and the
        window has no more steps than the flag-off window with the same
        round trips."""
        off = with_rtt(Rig(tmp_path / "off", monkeypatch, QUIET, own=None),
                       scale)
        off.fill_first(12.3, print_delay=None).trade()
        on = with_rtt(rig(tmp_path / "on", monkeypatch,
                          prints=storm(every=0.7)), scale)
        on.fill_first(12.3).trade()
        assert on.early_steps()
        assert len(on.steps()) <= len(off.steps())
        assert on.own()["max_wait_between_steps_s"] <= BOUND + EPS
        assert on.own()["owed_at_end_s"] == 0

    def test_if_a_debt_reaches_the_stop_no_step_is_added(self, tmp_path,
                                                         monkeypatch):
        """The stated exception: a debt still owed at the stop (here forced
        by hand) lengthens the LAST wait by at most that debt; it never
        buys an extra step."""
        r = resting_repay(tmp_path, monkeypatch)
        fl = r.session._wake["fill"]
        fl["debt"] = 3.0
        stop = WS_T + 12.0             # the original loop: one more step
        r.clock.t = WS_T + 5.0
        assert RUN.wake_wait(r.session, stop, None, {"ok": True}) is None
        # 5 + 3 owed + STEP_S is not before the stop: no further step
        assert r.t() == pytest.approx(12.0)
        assert r.session._wake["deadline_is_step"] is False
        assert r.t() - 5.0 <= STEP + 3.0 + EPS
