"""PREPARED NEXT WINDOW: the book, the bounded retry, the handoff, and the
shared read limiter under two threads. Offline; simulated clock except the
two tests that need real threads."""
from __future__ import annotations

import inspect
import random
import threading
import time

import pytest

from src import l5_btc5m_runner as RUN
from src import l5_pmus_transport as T
from tests.test_l5_btc5m_runner import WS

M = "cpc-btc-updown-5m-" + WS.strftime("%Y-%m-%d-%H%Mz").lower()
OPEN = WS.timestamp()


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for k in (RUN.PREOPEN_ENV, RUN.PREPARED_PREFLIGHT_ENV):
        monkeypatch.delenv(k, raising=False)
    RUN.PREPARED.clear()
    yield
    RUN.PREPARED.clear()


class Sim:
    """A simulated clock whose sleep can run a hook (the 'main thread')."""

    def __init__(self, t0):
        self.now, self.slept, self.on_sleep = t0, [], None

    def clock(self):
        return self.now

    def sleep(self, s):
        self.slept.append(s)
        self.now += s
        if self.on_sleep is not None:
            self.on_sleep()


class Tr:
    def __init__(self, result="FAILED", hook=None):
        self.calls, self.result, self.hook = 0, result, hook

    def preflight(self):
        self.calls += 1
        if self.hook is not None:
            self.hook(self)
        if isinstance(self.result, BaseException):
            raise self.result
        return {"preflight": self.result}


# ------------------------------------------------------------ switch off
def test_switch_unset_is_off_and_nothing_is_prepared():
    assert RUN.prepared_preflight_on() is False
    assert RUN.take_prepared(M) == {"pf": None}        # as before
    assert RUN.PREPARED == {}


def test_a_legacy_record_is_taken_as_before():
    t = object()
    RUN.PREPARED["x"] = {"transport": t, "pf": {"preflight": "PASSED"},
                         "t_pf": 100.0}
    got = RUN.take_prepared("x", clock=lambda: 101.0)
    assert got["transport"] is t and got["pf"] == {"preflight": "PASSED"}
    assert "x" not in RUN.PREPARED


# ------------------------------------------------------- 1: the book
def test_the_prepared_transport_receives_the_authenticated_book():
    book = object()

    class Plain:
        pass
    t = RUN.prepared_transport_factory(book, build=lambda m: Plain())(M)
    assert t.ws_book is book


def test_no_book_leaves_the_transport_as_built():
    class Plain:
        pass
    t = RUN.prepared_transport_factory(None, build=lambda m: Plain())(M)
    assert "ws_book" not in vars(t)


def test_the_default_build_is_the_sessions_transport(monkeypatch):
    seen = {}

    class Fake:
        def __init__(self, **kw):
            seen.update(kw)
    monkeypatch.setattr(T, "PmusTransport", Fake)
    book = object()
    t = RUN.prepared_transport_factory(book)(M)
    assert seen == {"market_slug": M, "series": RUN.X.STRATEGY}
    assert t.ws_book is book


def test_the_runner_builds_the_prepared_transport_with_the_auth_book():
    src = inspect.getsource(RUN)
    assert src.count("prepared_transport_factory(auth_book)") == 1
    # and the only bare PmusTransport construction left is the Session's own
    # and the factory's default
    assert "lambda m: T.PmusTransport(" not in src


# ------------------------------------------------- 1: bounded retry
def test_backoff_schedule():
    assert [RUN.prepare_backoff_s(n) for n in range(1, 9)] == [
        0.25, 0.25, 0.5, 1.0, 2.0, 2.0, 2.0, 2.0]


def test_a_failing_prepared_preflight_is_capped_and_backs_off():
    sim, t = Sim(OPEN), Tr("FAILED")
    rec = RUN.prepare_window(M, lambda m: t, clock=sim.clock, sleep=sim.sleep)
    assert t.calls == rec["attempts"] == RUN.PREPARE_MAX_ATTEMPTS == 8
    assert rec["pf"] is None and rec["gave_up"] == "MAX_ATTEMPTS"
    assert sim.slept == [0.25, 0.25, 0.5, 1.0, 2.0, 2.0, 2.0, 2.0]
    # the old cadence would have made 80 attempts in the same 20 s
    assert sim.now - OPEN < RUN.PREOPEN_FAST_S


def test_a_raising_prepared_preflight_is_capped_too():
    sim, t = Sim(OPEN), Tr(ConnectionError("x"))
    rec = RUN.prepare_window(M, lambda m: t, clock=sim.clock, sleep=sim.sleep)
    assert t.calls == RUN.PREPARE_MAX_ATTEMPTS and rec["pf"] is None
    assert "error" not in rec


def test_the_time_bound_still_applies():
    sim, t = Sim(OPEN), Tr("FAILED")
    rec = RUN.prepare_window(M, lambda m: t, clock=sim.clock, sleep=sim.sleep,
                             until_s=0.6, max_attempts=1000)
    assert t.calls == 3 and "gave_up" not in rec        # t = 0, 0.25, 0.5


def test_a_pass_stops_at_once():
    sim = Sim(OPEN - 1.0)
    t = Tr(hook=lambda tr: setattr(
        tr, "result", "PASSED" if sim.now >= OPEN + 0.5 else "FAILED"))
    rec = RUN.prepare_window(M, lambda m: t, clock=sim.clock, sleep=sim.sleep)
    assert rec["pf"] == {"preflight": "PASSED"} and t.calls == 3
    assert rec["taken"] is False and rec["busy"] is False


# ------------------------------------------------------ 2: the handoff
def test_a_taken_transport_is_never_preflighted_again():
    sim, t, got = Sim(OPEN), Tr("FAILED"), {}

    def main_takes():
        if t.calls == 2 and not got:
            got.update(RUN.take_prepared(M, clock=sim.clock))
    sim.on_sleep = main_takes
    rec = RUN.prepare_window(M, lambda m: t, clock=sim.clock, sleep=sim.sleep)
    assert got["transport"] is t and got["pf"] is None
    assert t.calls == 2 and rec["attempts"] == 2 and rec["taken"] is True


def test_taken_before_the_open_means_no_preflight_at_all():
    sim, t, got = Sim(OPEN - 2.0), Tr("PASSED"), {}
    sim.on_sleep = lambda: got or got.update(
        RUN.take_prepared(M, clock=sim.clock))
    rec = RUN.prepare_window(M, lambda m: t, clock=sim.clock, sleep=sim.sleep)
    assert got["transport"] is t
    assert t.calls == 0 and rec["pf"] is None


def test_taken_before_the_transport_exists_it_is_not_recorded():
    sim, t, got = Sim(OPEN), Tr("PASSED"), {}

    def make(m):
        got.update(RUN.take_prepared(M, clock=sim.clock))
        return t
    rec = RUN.prepare_window(M, make, clock=sim.clock, sleep=sim.sleep)
    assert got["transport"] is None and rec["transport"] is None
    assert t.calls == 0


def test_taken_mid_preflight_the_transport_is_not_handed_over():
    sim, got = Sim(OPEN), {}
    t = Tr("PASSED", hook=lambda tr: got.update(
        RUN.take_prepared(M, clock=sim.clock)))
    rec = RUN.prepare_window(M, lambda m: t, clock=sim.clock, sleep=sim.sleep)
    # the Session builds its own; the in-flight result is thrown away
    assert got["transport"] is None and got["pf"] is None
    assert got["in_flight"] is True
    assert t.calls == 1 and rec["pf"] is None and rec["t_pf"] is None
    assert M not in RUN.PREPARED


def test_handoff_with_real_threads():
    started, release = threading.Event(), threading.Event()

    class Slow:
        calls = 0

        def preflight(self):
            Slow.calls += 1
            started.set()
            assert release.wait(10)
            return {"preflight": "FAILED"}
    t = Slow()
    now = [OPEN]
    th = threading.Thread(
        target=RUN.prepare_window, daemon=True,
        args=(M, lambda m: t),
        kwargs={"clock": lambda: now[0], "sleep": lambda s: None})
    th.start()
    assert started.wait(10)
    t0 = time.monotonic()
    got = RUN.take_prepared(M, clock=lambda: now[0])    # must not block
    assert time.monotonic() - t0 < 1.0
    assert got["transport"] is None and got["in_flight"] is True
    release.set()
    th.join(10)
    assert not th.is_alive() and Slow.calls == 1


def test_a_passed_record_taken_after_the_thread_finished_is_handed_over():
    sim, t = Sim(OPEN), Tr("PASSED")
    RUN.prepare_window(M, lambda m: t, clock=sim.clock, sleep=sim.sleep)
    got = RUN.take_prepared(M, clock=lambda: OPEN + 1)
    assert got["transport"] is t and got["pf"] == {"preflight": "PASSED"}
    assert got["taken"] is True and "in_flight" not in got


# ------------------------------------------------------- 3: the limiter
class OldLimiter(T.RateLimiter):
    """`before` exactly as it was before the lock (b186bc40a)."""

    def before(self, *, write):
        now = self._now()
        self.counts["demanded"] += 1
        if now < self.cool_until:
            self.counts["refused_in_cooloff"] += 1
            raise T.VenueThrottled("cool-off")
        self._refill()
        if write:
            self.tokens = max(0.0, self.tokens - 1.0)
            self.counts["requests"] += 1
            return
        if self.tokens < 1.0:
            wait = (1.0 - self.tokens) / self.rps if self.rps > 0 else 0.0
            self.counts["throttled_waits"] += 1
            self.total_wait_s += wait
            self.max_wait_s = max(self.max_wait_s, wait)
            self._sleep(wait)
            self._refill()
        self.tokens = max(0.0, self.tokens - 1.0)
        self.counts["requests"] += 1


@pytest.mark.parametrize("seed", range(5))
@pytest.mark.parametrize("sleep_advances", [True, False])
def test_single_thread_behaviour_is_identical(seed, sleep_advances):
    def build(cls):
        st = {"t": 1000.0, "sleeps": [], "now_calls": 0}

        def now():
            st["now_calls"] += 1
            return st["t"]

        def sleep(s):
            st["sleeps"].append(s)
            if sleep_advances:
                st["t"] += s
        return cls(rps=1.5, burst=4.0, now_fn=now, sleep_fn=sleep), st
    (a, sa), (b, sb) = build(OldLimiter), build(T.RateLimiter)
    rng = random.Random(seed)
    for _ in range(400):
        op, dt_ = rng.random(), rng.choice([0.0, 0.01, 0.3, 1.0, 5.0])
        sa["t"] += dt_
        sb["t"] += dt_
        outs = []
        for lim in (a, b):
            try:
                if op < 0.55:
                    outs.append(lim.before(write=False))
                elif op < 0.75:
                    outs.append(lim.before(write=True))
                elif op < 0.9:
                    outs.append(lim.on_success())
                else:
                    outs.append(lim.on_429())
            except T.VenueThrottled:
                outs.append("THROTTLED")
        assert outs[0] == outs[1]
        assert sa == sb
        for k in ("tokens", "last_t", "cool_until", "consecutive_429",
                  "first_429_t", "counts", "total_wait_s", "max_wait_s",
                  "last_recovery_s"):
            assert getattr(a, k) == getattr(b, k), k
    ma, mb = a.metrics(), b.metrics()
    assert ma == mb


def test_two_threads_never_over_issue_reads():
    rps, burst, each = 200.0, 2.0, 150
    lim = T.RateLimiter(rps=rps, burst=burst)
    t0 = time.monotonic()

    def reader():
        for _ in range(each):
            lim.before(write=False)
    th = [threading.Thread(target=reader, daemon=True) for _ in range(2)]
    for w in th:
        w.start()
    for w in th:
        w.join(60)
    took = time.monotonic() - t0
    assert lim.counts["requests"] == lim.counts["demanded"] == 2 * each
    # 300 grants cannot leave faster than burst + rps * elapsed. Two
    # unsynchronised readers would each sleep for the SAME token and
    # finish in about half this time.
    assert 2 * each <= burst + rps * took + 1.0, took
    assert lim.tokens >= 0.0


def test_counters_are_exact_under_two_threads():
    lim = T.RateLimiter(rps=1e9, burst=1e9)

    def worker():
        for i in range(5000):
            lim.before(write=bool(i % 2))
            lim.on_success()
    th = [threading.Thread(target=worker, daemon=True) for _ in range(2)]
    for w in th:
        w.start()
    for w in th:
        w.join(60)
    assert lim.counts["requests"] == lim.counts["demanded"] == 10000


def test_a_write_does_not_wait_behind_a_waiting_read():
    sleeping, release = threading.Event(), threading.Event()

    def sleep(_s):
        sleeping.set()
        assert release.wait(10)
    lim = T.RateLimiter(rps=0.001, burst=1.0, sleep_fn=sleep)
    lim.before(write=False)                       # the one token
    r = threading.Thread(target=lambda: lim.before(write=False), daemon=True)
    r.start()
    assert sleeping.wait(10)                      # the reader is waiting
    done = threading.Event()
    w = threading.Thread(
        target=lambda: (lim.before(write=True), done.set()), daemon=True)
    w.start()
    assert done.wait(5), "a write queued behind a read"
    assert lim.metrics()["requests"] == 2         # and metrics do not block
    release.set()
    r.join(10)
    assert lim.counts["requests"] == 3
