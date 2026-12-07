"""L5_BTC5M_EVENT_WAKEUP: local decision wakes between reconciliation steps.

Deterministic and offline: the scripted venue, ledger, authorization and
session of tests/test_l5_btc5m_runner.py, an EXACT simulated clock, and a
fake authenticated feed whose book is a pure function of that clock. Nothing
here is evidence about the real venue or about latency; it proves the loop's
STRUCTURE:

  * flag off: the loop is the original loop (same sleeps, same requests,
    same records);
  * the reconciliation step keeps its cadence and is the only step that
    polls our orders;
  * many book updates make one wake, never more often than the minimum
    interval;
  * an early wake decides only when no order of ours is open and no order
    update is unreconciled, and otherwise sends nothing;
  * a halt set between ticks is honoured at the next wake.
"""
from __future__ import annotations

import collections
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_live_authorization as AUTH
from tests import test_l5_btc5m_runner as TR
from tests.test_l5_btc5m_runner import M, WS

UTC = dt.timezone.utc
WS_T = WS.timestamp()
GOOD = ("0.60", "0.62")
ONE_SIDED = (None, "0.62")
SIGNED = ("order", "open_orders", "positions", "submit", "cancel")


class ExactClock:
    """Advances by exactly what is slept, and runs scripted callbacks when
    their time is reached (between sleeps, like another thread would)."""

    def __init__(self, t):
        self.t = float(t)
        self.sleeps = []
        self.at = []                      # [(t_in_window, fn)]

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(round(float(s), 6))
        self.t += float(s) if s > 0 else 1e-3
        for item in sorted(self.at, key=lambda x: x[0]):
            if self.t - WS_T >= item[0]:
                self.at.remove(item)
                item[1]()


class Feed:
    """The authenticated socket's book for M, a pure function of the clock.

    `timeline` is [(t_in_window, (bid, ask))]; the quote in force is the last
    entry at or before now and `book_updates` counts the entries so far, so
    reading it changes nothing (unlike the shared rig's mirror)."""

    def __init__(self, clock, timeline):
        self.clock, self.timeline = clock, sorted(timeline)
        self.reads = 0

    def quote(self):
        t = self.clock() - WS_T
        seen = [q for at, q in self.timeline if at <= t]
        return (seen[-1] if seen else self.timeline[0][1]), len(seen)

    def snapshot(self, slug):
        self.reads += 1
        (bid, ask), n = self.quote()
        return {"bid": bid, "ask": ask, "bid_shares": "1000",
                "ask_shares": "1000", "book_updates": str(n),
                "stream_age_s": "0.05", "market_state": "MARKET_STATE_OPEN",
                "source": "authenticated_ws"}

    def public(self, _t=None):
        (bid, ask), _n = self.quote()
        return {"bid": None if bid is None else D(bid),
                "ask": None if ask is None else D(ask), "age_s": 0.1}


def busy(first=GOOD, other=("0.60", "0.62"), start=0.05, stop=290.0,
         every=0.1):
    """A book that updates every `every` seconds (sizes churn; `other` may
    also move the price)."""
    out, t, i = [(-100.0, first)], start, 0
    while t < stop:
        out.append((round(t, 3), other if i % 2 else first))
        t, i = t + every, i + 1
    return out


class Rig(TR.Rig):
    """The shared session rig on an exact clock and the fake feed, with every
    venue call counted and time-stamped."""

    def __init__(self, tmp_path, monkeypatch, timeline, *, flag="ON",
                 env=None, **kw):
        for k in (RUN.EVENT_WAKEUP_ENV, RUN.WAKE_MIN_INTERVAL_ENV,
                  RUN.WAKE_FALLBACK_ENV, RUN.WAKE_MAX_EARLY_ENV):
            monkeypatch.delenv(k, raising=False)
        tmp_path.mkdir(parents=True, exist_ok=True)
        super().__init__(tmp_path, monkeypatch, **kw)
        if flag is not None:
            monkeypatch.setenv(RUN.EVENT_WAKEUP_ENV, flag)
        for k, v in (env or {}).items():
            monkeypatch.setenv(k, v)
        self.clock = ExactClock(self.clock.t)
        self.venue.clock = self.clock
        self.session.clock, self.session.sleep = self.clock, self.clock.sleep
        self.feed = Feed(self.clock, timeline)
        self.book = self.feed.public
        self.venue.ws_book = self.feed
        self.calls = []                   # (t_in_window, name)
        for name in SIGNED:
            self._count(name)
        self.halt_calls, self.risk_calls = [], []
        halt, risk = self.session.halt_fn, self.session.risk_fn

        def halt_fn():
            self.halt_calls.append(self.t())
            return halt()

        def risk_fn(now, own):
            self.risk_calls.append(self.t())
            return risk(now, own)
        self.session.halt_fn, self.session.risk_fn = halt_fn, risk_fn
        self.in_step = 0
        step = self.ex.step

        def one_at_a_time(**kwargs):
            assert self.in_step == 0, "two decisions at once"
            self.in_step += 1
            try:
                return step(**kwargs)
            finally:
                self.in_step -= 1
        self.ex.step = one_at_a_time

    def t(self):
        return round(self.clock() - WS_T, 3)

    def _count(self, name):
        real = getattr(self.venue, name)

        def counted(*a, **k):
            self.calls.append((self.t(), name))
            return real(*a, **k)
        setattr(self.venue, name, counted)

    def n(self, name):
        return sum(1 for _t, k in self.calls if k == name)

    def times(self, name):
        return [t for t, k in self.calls if k == name]

    def trade(self):
        self.session.start()
        self.session.trade()
        return self

    def steps(self, kind=None):
        out = self.kinds("L5_BTC5M_STEP")
        if kind is None:
            return out
        return [e for e in out if (e.get("wake") or {}).get("kind") == kind]

    def early(self):
        return [e for e in self.kinds("L5_BTC5M_STEP")
                if (e.get("wake") or {}).get("decide") is True]

    def summary(self):
        return self.kinds("L5_BTC5M_WAKE_SUMMARY")[-1]

    def sent(self):
        return [(s["side"], str(s["price"]), str(s["qty"]))
                for s in self.venue.sent]


def strip(e):
    """A record without the clock's float noise."""
    return {k: v for k, v in e.items() if k not in ("utc",)}


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)


LATE = [(-100.0, ONE_SIDED), (7.35, GOOD)]     # no order possible before 7.35
QUIET = [(-100.0, GOOD)]                       # the book never changes


def original_loop(monkeypatch):
    """Put the ORIGINAL statements back where the wake calls now stand, so a
    flag-off run can be compared with the loop as it was before the flag."""
    monkeypatch.setattr(RUN, "wake_begin", lambda sess: None)
    monkeypatch.setattr(RUN, "wake_public_book",
                        lambda sess, wk, read: RUN.read_book(sess.book_fn,
                                                             sess.market))
    monkeypatch.setattr(RUN, "wake_log_fields", lambda sess, wk: {})
    monkeypatch.setattr(RUN, "wake_end", lambda sess: None)

    def wait(sess, stop_at, prev=None, g=None):
        sess.sleep(max(0.0, min(RUN.STEP_S, stop_at - sess.clock())))
        return None
    monkeypatch.setattr(RUN, "wake_wait", wait)


def fingerprint(r):
    return {"sleeps": list(r.clock.sleeps), "calls": list(r.calls),
            "sent": list(r.venue.sent), "cancelled": list(r.venue.cancelled),
            "halt": list(r.halt_calls), "risk": list(r.risk_calls),
            "feed_reads": r.feed.reads,
            "events": [dict(e) for e in r.session.events],
            "ledger": r.ex.orders()}


# ======================================================================
# 1. FLAG OFF: THE ORIGINAL LOOP
# ======================================================================
class TestFlagOffIsTheOriginalLoop:

    @pytest.mark.parametrize("timeline", [busy(), LATE, QUIET,
                                          busy(other=("0.61", "0.63"))],
                             ids=["busy", "late", "quiet", "moving"])
    @pytest.mark.parametrize("flag", [None, "", "on", "1", "true", "YES",
                                      "OFF"])
    def test_flag_off_baseline_parity(self, tmp_path, monkeypatch, timeline,
                                      flag):
        got = fingerprint(Rig(tmp_path / "branch", monkeypatch, timeline,
                              flag=flag).trade())
        with monkeypatch.context() as mp:
            original_loop(mp)
            want = fingerprint(Rig(tmp_path / "original", mp, timeline,
                                   flag=flag).trade())
        assert got == want
        assert got["events"], "nothing was compared"
        assert not any("wake" in e for e in got["events"])
        assert not any(e["kind"].startswith("L5_BTC5M_WAKE")
                       for e in got["events"])
        # one whole-step sleep per step, never a slice
        assert RUN.WAKE_SLICE_S not in got["sleeps"]

    def test_flag_off_blocked_window_parity(self, tmp_path, monkeypatch):
        def halt():
            return {"ok": False, "reason": "TEST"}
        got = fingerprint(Rig(tmp_path / "branch", monkeypatch, busy(),
                              flag=None, halt=halt).trade())
        with monkeypatch.context() as mp:
            original_loop(mp)
            want = fingerprint(Rig(tmp_path / "original", mp, busy(),
                                   flag=None, halt=halt).trade())
        assert got == want

    def test_only_the_exact_spelling_enables_it(self, monkeypatch):
        for v, on in (("ON", True), (" ON ", True), ("on", False),
                      ("1", False), ("", False), ("ENABLED", False)):
            monkeypatch.setenv(RUN.EVENT_WAKEUP_ENV, v)
            assert RUN.event_wakeup_on() is on
        monkeypatch.delenv(RUN.EVENT_WAKEUP_ENV)
        assert RUN.event_wakeup_on() is False


# ======================================================================
# 2. REQUEST AND SUBMISSION BUDGETS UNDER A BUSY BOOK
# ======================================================================
class TestRateBudgets:

    @pytest.mark.parametrize("timeline", [busy(),
                                          busy(other=("0.61", "0.63"))],
                             ids=["sizes_churn", "price_moves"])
    def test_busy_book_signed_requests_and_submissions_unchanged(
            self, tmp_path, monkeypatch, timeline):
        off = Rig(tmp_path / "off", monkeypatch, timeline, flag=None).trade()
        on = Rig(tmp_path / "on", monkeypatch, timeline).trade()
        assert on.summary()["book_events"] > 1000        # it WAS busy
        assert on.summary()["wakes"] > 100               # and it did wake
        # every signed venue call: same kind, same time, same order
        assert on.calls == off.calls
        assert on.venue.sent == off.venue.sent and off.venue.sent
        assert on.venue.cancelled == off.venue.cancelled
        # the account-risk service is asked exactly as often
        assert on.risk_calls == off.risk_calls
        # and the orders the ledger holds are the same orders
        assert on.ex.orders() == off.ex.orders()

    def test_reconciliation_steps_keep_their_times(self, tmp_path,
                                                   monkeypatch):
        for i, timeline in enumerate((busy(), LATE)):
            off = Rig(tmp_path / ("off%d" % i), monkeypatch, timeline,
                      flag=None).trade()
            on = Rig(tmp_path / ("on%d" % i), monkeypatch, timeline).trade()
            assert ([e["t_in_window_s"] for e in on.steps("RECONCILE")]
                    == [e["t_in_window_s"] for e in off.steps()])
            assert on.summary()["reconciliation_steps"] == len(off.steps())

    def test_our_orders_are_polled_only_by_the_reconciliation_step(
            self, tmp_path, monkeypatch):
        on = Rig(tmp_path, monkeypatch, LATE).trade()
        assert len(on.early()) == 1
        recon = {e["t_in_window_s"] for e in on.steps("RECONCILE")}
        early = {e["t_in_window_s"] for e in on.early()}
        polls = set(round(t, 2) for t in on.times("order"))
        assert polls and polls <= recon and not (polls & early)
        # the early decision's venue calls are the placement's own, no more
        t = on.early()[0]["t_in_window_s"]
        assert [k for at, k in on.calls if round(at, 2) == t] == [
            "open_orders", "positions", "submit"]

    def test_the_account_risk_gate_is_read_once_per_decision(self, tmp_path,
                                                             monkeypatch):
        on = Rig(tmp_path, monkeypatch, busy(),
                 venue_kw={"preflight": "FAILED"}).trade()
        assert len(on.risk_calls) == len(on.steps())
        assert len(on.early()) == RUN.WAKE_MAX_EARLY_DEFAULT

    def test_the_per_window_order_cap_still_binds(self, tmp_path,
                                                  monkeypatch):
        """An early decision goes through the same `_place`: with the
        window's order cap at 1, one order and no more, early or not."""
        on = Rig(tmp_path, monkeypatch, LATE,
                 env={X.WINDOW_ORDER_CAP_ENV: "1"}).trade()
        assert len(on.venue.sent) == 1
        assert on.times("submit")[0] < 10.0


# ======================================================================
# 3. COALESCING
# ======================================================================
class TestCoalescing:

    def test_many_book_updates_make_one_decision(self, tmp_path,
                                                 monkeypatch):
        on = Rig(tmp_path, monkeypatch, busy(),
                 venue_kw={"preflight": "FAILED"},
                 env={RUN.WAKE_MAX_EARLY_ENV: "60"}).trade()
        s = on.summary()
        assert s["book_events"] > 10 * s["wakes"] > 0
        assert all(e["wake"]["coalesced_book_updates"] >= 9
                   for e in on.early())
        assert s["max_book_events_in_one_wake"] >= 10

    def test_no_two_decisions_closer_than_the_minimum_interval(
            self, tmp_path, monkeypatch):
        on = Rig(tmp_path, monkeypatch, busy(),
                 venue_kw={"preflight": "FAILED"},
                 env={RUN.WAKE_MAX_EARLY_ENV: "60"}).trade()
        steps = on.steps()
        assert len(on.early()) > 20
        for a, b in zip(steps, steps[1:]):
            if b["wake"]["kind"] != "RECONCILE":
                # an early wake is never sooner than 1 s after ANY step
                assert b["t_in_window_s"] - a["t_in_window_s"] >= 1.0 - 1e-6
        # between two reconciliation steps: at most floor(5 / 1) - 1 early
        per = collections.Counter(
            int((e["t_in_window_s"] - steps[0]["t_in_window_s"]) // 5)
            for e in on.early())
        assert max(per.values()) <= 4

    def test_a_slower_minimum_interval_is_honoured(self, tmp_path,
                                                   monkeypatch):
        on = Rig(tmp_path, monkeypatch, busy(),
                 venue_kw={"preflight": "FAILED"},
                 env={RUN.WAKE_MIN_INTERVAL_ENV: "2.5",
                      RUN.WAKE_MAX_EARLY_ENV: "60"}).trade()
        steps = on.steps()
        assert on.early()
        for a, b in zip(steps, steps[1:]):
            if b["wake"]["kind"] != "RECONCILE":
                assert b["t_in_window_s"] - a["t_in_window_s"] >= 2.5 - 1e-6

    def test_early_decisions_per_window_are_capped(self, tmp_path,
                                                   monkeypatch):
        on = Rig(tmp_path, monkeypatch, busy(),
                 venue_kw={"preflight": "FAILED"},
                 env={RUN.WAKE_MAX_EARLY_ENV: "3"}).trade()
        assert len(on.early()) == 3
        assert on.summary()["held"]["EARLY_STEP_CAP"] > 0

    @pytest.mark.parametrize("env,key,want", [
        ({}, "min_interval_s", 1.0),
        ({RUN.WAKE_MIN_INTERVAL_ENV: "0.05"}, "min_interval_s", 1.0),
        ({RUN.WAKE_MIN_INTERVAL_ENV: "-3"}, "min_interval_s", 1.0),
        ({RUN.WAKE_MIN_INTERVAL_ENV: "nan"}, "min_interval_s", 1.0),
        ({RUN.WAKE_MIN_INTERVAL_ENV: "fast"}, "min_interval_s", 1.0),
        ({RUN.WAKE_MIN_INTERVAL_ENV: "2"}, "min_interval_s", 2.0),
        ({RUN.WAKE_MIN_INTERVAL_ENV: "inf"}, "min_interval_s", float("inf")),
        ({RUN.WAKE_FALLBACK_ENV: "inf"}, "fallback_s", None),
        ({RUN.WAKE_FALLBACK_ENV: "nan"}, "fallback_s", None),
        ({}, "fallback_s", None),
        ({RUN.WAKE_FALLBACK_ENV: "0.1"}, "fallback_s", 1.0),
        ({RUN.WAKE_FALLBACK_ENV: "2"}, "fallback_s", 2.0),
        ({RUN.WAKE_FALLBACK_ENV: "9"}, "fallback_s", None),
        ({RUN.WAKE_FALLBACK_ENV: "x"}, "fallback_s", None),
        ({RUN.WAKE_FALLBACK_ENV: "1", RUN.WAKE_MIN_INTERVAL_ENV: "3"},
         "fallback_s", 3.0),
        ({}, "max_early_steps", RUN.WAKE_MAX_EARLY_DEFAULT),
        ({RUN.WAKE_MAX_EARLY_ENV: "100000"}, "max_early_steps",
         RUN.WAKE_MAX_EARLY_CEILING),
        ({RUN.WAKE_MAX_EARLY_ENV: "-1"}, "max_early_steps",
         RUN.WAKE_MAX_EARLY_DEFAULT),
        ({RUN.WAKE_MAX_EARLY_ENV: "0"}, "max_early_steps", 0),
    ])
    def test_wake_bounds_cannot_be_configured_faster(self, monkeypatch, env,
                                                     key, want):
        for k in (RUN.WAKE_MIN_INTERVAL_ENV, RUN.WAKE_FALLBACK_ENV,
                  RUN.WAKE_MAX_EARLY_ENV):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        assert RUN.wake_config()[key] == want
        assert RUN.wake_config()["reconcile_step_s"] == RUN.STEP_S == 5.0


# ======================================================================
# 4. AN EARLY DECISION, AND NO DUPLICATES
# ======================================================================
class TestEarlyDecision:

    def test_a_book_change_is_decided_before_the_next_tick(self, tmp_path,
                                                           monkeypatch):
        off = Rig(tmp_path / "off", monkeypatch, LATE, flag=None).trade()
        on = Rig(tmp_path / "on", monkeypatch, LATE).trade()
        assert off.times("submit")[0] == 10.0            # the next tick
        t = on.times("submit")[0]
        # change at 7.35: seen at the next slice, never later than
        # change + minimum interval + one slice
        assert 7.35 <= t <= 7.35 + RUN.WAKE_SLICE_S + 1e-6
        assert t <= 7.35 + 1.0 + RUN.WAKE_SLICE_S
        # the SAME order, through the same gates
        assert on.sent()[0] == off.sent()[0]
        w = on.early()[0]["wake"]
        assert w["kind"] == RUN.WAKE_BOOK and w["decide"] is True
        assert 0 <= w["public_record_age_s"] <= RUN.STEP_S

    def test_no_duplicate_submission_on_repeated_wake_events(self, tmp_path,
                                                             monkeypatch):
        # one qualifying change at 7.35, then the book churns for the rest
        # of the window and order updates keep arriving
        timeline = LATE + [(t, GOOD) for t, _q in busy(start=7.45)[1:]]
        r = Rig(tmp_path, monkeypatch, timeline)
        for at in (7.6, 7.9, 8.4, 8.8, 9.3, 9.7):
            r.clock.at.append((at, lambda: r.session.note_order_event(
                "v1", "ORDER_UPDATE")))
        r.trade()
        assert r.times("submit")[0] < 7.5
        # nothing else is sent before the reconciliation step at 10 s, and
        # nothing there either: the order is resting
        assert [t for t in r.times("submit") if t < 25.0] == [
            r.times("submit")[0]]
        coids = [s["client_order_id"] for s in r.venue.sent]
        assert len(coids) == len(set(coids))
        assert len(r.early()) == 1
        held = r.summary()["held"]
        assert held.get("OWN_ORDERS_OPEN", 0) + held.get(
            "ORDER_EVENT_NOT_RECONCILED", 0) > 100
        # never more live orders than the executor's own bound
        assert len(r.ex.live_orders()) <= X.live_order_bound()

    def test_decisions_are_strictly_serialized(self, tmp_path, monkeypatch):
        # the rig's executor asserts it is never entered twice at once
        r = Rig(tmp_path, monkeypatch, busy(),
                venue_kw={"preflight": "FAILED"},
                env={RUN.WAKE_MAX_EARLY_ENV: "60"}).trade()
        assert r.in_step == 0 and len(r.early()) > 20
        ts = [e["t_in_window_s"] for e in r.steps()]
        assert ts == sorted(ts) and len(ts) == len(set(ts))

    def test_no_public_record_no_early_decision(self, tmp_path, monkeypatch):
        r = Rig(tmp_path, monkeypatch, busy(),
                venue_kw={"preflight": "FAILED"})

        def boom(_m):
            raise TimeoutError("public record")
        r.session.book_fn = boom
        r.trade()
        assert r.early() == []
        assert r.summary()["held"]["NO_PUBLIC_RECORD"] > 0


# ======================================================================
# 5. FAIL CLOSED ON INVENTORY THAT IS NOT RECONCILED
# ======================================================================
def public_record(s):
    """The reconciliation step's own read of the public market record."""
    return RUN.wake_public_book(s, None,
                                lambda: RUN.read_book(s.book_fn, M))


def resting(tmp_path, monkeypatch, timeline=None, **kw):
    """A started session with ONE order of ours resting, at t = 5 s, and the
    wake state as the loop holds it just after a reconciliation step."""
    r = Rig(tmp_path, monkeypatch, timeline or busy(), **kw)
    r.session.start()
    r.clock.t = WS_T + 5.0
    s = r.session
    RUN.wake_begin(s)
    g = s.gates()
    assert g["ok"]
    s.ex.step(market=M, book=RUN.step_book(
        public_record(s), {"bid_shares": "1000",
                                    "ask_shares": "1000"}),
        t_in_window_s=5.0, p_up="0.75", p_source="VENUE_INDEX",
        loss_room_usd="5.00", exposure_ceiling_usd="5.00")
    assert len(r.ex.live_orders()) == 1
    r.calls.clear()
    return r


class TestFailClosedOnUncertainInventory:

    def test_cancel_race_fill_arrives_for_an_order_with_a_pending_cancel(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s, stop_at = r.session, WS_T + 200.0
        (coid, row), = r.ex.live_orders().items()
        vid = row["venue_order_id"]
        # our cancel is sent; the venue has not confirmed it
        r.venue.lag[vid] = 99
        res = r.ex._cancel(coid, s._now(), [])
        assert res["sent"] and not res["terminal"]
        assert r.ex.live_orders()[coid]["cancel_requested"] is True
        r.calls.clear()
        # ... and the order FILLS before the cancel lands; the update
        # reaches us at 6.3 s, on a busy book
        def fill():
            r.venue.fill(vid)
            s.note_order_event(vid, "FILL")
        r.clock.at.append((6.3, fill))
        wk = RUN.wake_wait(s, stop_at, None, {"ok": True})
        # the whole interval passed: no early decision, and NOTHING signed
        assert wk is None and r.t() == pytest.approx(10.0)
        assert r.calls == []
        held = s._wake["skips"]
        # held before the update (cancel pending) and after it (update not
        # reconciled): every wake, for one reason or the other
        assert held.get("CANCEL_PENDING", 0) >= 1
        assert held.get("ORDER_EVENT_NOT_RECONCILED", 0) >= 1
        assert sum(held.values()) == s._wake["wakes"] >= 3
        assert set(held) == {"CANCEL_PENDING", "ORDER_EVENT_NOT_RECONCILED"}
        assert r.ex.inventory(M)["UP"]["qty"] == 0       # not yet booked
        # the reconciliation step books the fill, once
        rep = r.ex.step(market=M, book=RUN.step_book(
            public_record(s), {}), t_in_window_s=10.0)
        assert [f["venue_order_id"] for f in rep["fills"]] == [vid]
        assert r.ex.inventory(M)["UP"]["qty"] == D(row["qty"])
        assert r.ex.poll()["fills"] == []                # booked once

    def test_an_update_the_ledger_cannot_place_stops_early_decisions(
            self, tmp_path, monkeypatch):
        """Flat, and an update arrives for an order id the ledger does not
        hold. The book then turns good at 7.35 s: no early order. The
        reconciliation step at 10 s decides, as it always did."""
        r = Rig(tmp_path, monkeypatch, LATE)
        r.clock.at.append((6.0, lambda: r.session.note_order_event(
            "v1", "FILL")))          # 'v1' is not in the ledger yet
        r.trade()
        assert r.early() == []
        assert r.times("submit")[0] == 10.0              # the baseline tick
        assert r.summary()["held"] == {
            "ORDER_EVENT_FOR_UNKNOWN_ORDER": 2}          # 6.0 s and 7.35 s

    def test_an_update_for_an_unknown_order_holds_the_whole_window(
            self, tmp_path, monkeypatch):
        r = Rig(tmp_path, monkeypatch, busy(),
                venue_kw={"preflight": "FAILED"})
        r.clock.at.append((80.0, lambda: r.session.note_order_event(
            "not-ours", "FILL")))
        r.trade()
        assert r.early() and all(e["t_in_window_s"] < 80.2
                                 for e in r.early())
        assert r.summary()["held"]["ORDER_EVENT_FOR_UNKNOWN_ORDER"] > 100

    def test_an_owned_order_update_clears_at_the_next_reconciliation(
            self, tmp_path, monkeypatch):
        r = resting(tmp_path, monkeypatch)
        s, stop_at = r.session, WS_T + 200.0
        (coid, row), = r.ex.live_orders().items()
        vid = row["venue_order_id"]
        r.clock.at.append((6.3, lambda: (r.venue.fill(vid),
                                         s.note_order_event(vid, "FILL"))))
        assert RUN.wake_wait(s, stop_at, None, {"ok": True}) is None
        assert s._wake["skips"].get("OWN_ORDERS_OPEN", 0) + s._wake[
            "skips"].get("ORDER_EVENT_NOT_RECONCILED", 0) >= 3
        # the reconciliation step (its poll) books it ...
        r.ex.step(market=M, book={"bid": None, "ask": None},
                  t_in_window_s=10.0)
        assert r.ex.live_orders() == {}
        assert RUN.wake_authoritative(s) == (False,
                                           "ORDER_EVENT_NOT_RECONCILED")
        # ... and only once that step has ENDED is inventory authoritative
        wk = RUN.wake_wait(s, stop_at, None, {"ok": True})
        assert wk is not None and wk["decide"] is True
        assert RUN.wake_authoritative(s) == (True, None)

    @pytest.mark.parametrize("case,why", [
        ("uncertain", "ORDER_STATE_UNKNOWN"),
        ("cancel_pending", "CANCEL_PENDING"),
        ("open", "OWN_ORDERS_OPEN"),
        ("halted", "LEDGER_HALTED"),
        ("unreadable", "LEDGER_UNREADABLE"),
        ("not_a_mapping", "LEDGER_UNREADABLE"),
        ("other_market_open", "OWN_ORDERS_OPEN"),
    ])
    def test_fail_closed_on_uncertain_inventory(self, tmp_path, monkeypatch,
                                                case, why):
        r = Rig(tmp_path, monkeypatch, busy(),
                venue_kw={"preflight": "FAILED"})
        r.session.start()
        s = r.session
        RUN.wake_begin(s)
        assert RUN.wake_authoritative(s) == (True, None)

        class Ledger:
            halted_reason = "ORDER_UNCERTAIN:x" if case == "halted" else None

            def live_orders(self):
                if case == "unreadable":
                    raise OSError("ledger")
                if case == "not_a_mapping":
                    return None
                if case == "halted":
                    return {}
                row = {"market": M, "state": X.LIVE}
                if case == "uncertain":
                    row["state"] = X.UNCERTAIN
                if case == "cancel_pending":
                    row["cancel_requested"] = True
                if case == "other_market_open":
                    row["market"] = "cpc-btc-updown-5m-2026-11-11-1155z"
                return {"c1": row}

            def owns_venue_order_id(self, _v):
                return False

            def step(self, **_k):
                raise AssertionError("an early decision was taken")

            def end_of_window(self, _m):
                raise AssertionError("no halt: nothing to cancel")
        real, s.ex = s.ex, Ledger()
        s._wake["public"], s._wake["public_t"] = {"bid": None}, r.clock()
        try:
            assert RUN.wake_authoritative(s) == (False, why)
            # a whole interval of book updates: woken, and held every time
            assert RUN.wake_wait(s, r.clock() + 60.0, None,
                                 {"ok": True}) is None
            assert s._wake["skips"] == {why: s._wake["wakes"]}
            assert s._wake["wakes"] >= 3 and s._wake["early_steps"] == 0
        finally:
            s.ex = real
        assert r.calls == []


# ======================================================================
# 6. HALT RESPONSIVENESS
# ======================================================================
class TestHaltResponsiveness:

    @staticmethod
    def halting(at):
        state = {"clock": None}

        def halt():
            if state["clock"]() - WS_T >= at:
                return {"ok": False, "reason": "TEST_HALT"}
            return {"ok": True}
        return state, halt

    def run(self, tmp_path, monkeypatch, timeline, flag, at=6.2, env=None):
        state, halt = self.halting(at)
        r = Rig(tmp_path, monkeypatch, timeline, flag=flag, halt=halt,
                env=env)
        state["clock"] = r.clock
        return r.trade()

    def test_halt_set_between_ticks_is_honoured_at_the_next_wake(
            self, tmp_path, monkeypatch):
        off = self.run(tmp_path / "off", monkeypatch, busy(), None)
        on = self.run(tmp_path / "on", monkeypatch, busy(), "ON")
        # an order was resting when the halt was set at 6.2 s
        assert off.times("submit") == on.times("submit") == [0.0]
        assert off.times("cancel") == [10.0]             # the next tick
        t = on.times("cancel")[0]
        assert 6.2 <= t <= 6.2 + 1.0 + 2 * RUN.WAKE_SLICE_S
        assert on.ex.live_orders() == {}
        first = on.kinds("L5_BTC5M_BLOCKED")[0]
        assert first["reason"] == "SHARED_HALT:TEST_HALT"
        assert first["cancelled"] == ["v1"]
        w = on.kinds("L5_BTC5M_WAKE")[0]
        assert w["wake"] == RUN.WAKE_HALT and w["held"] == "OWN_ORDERS_OPEN"
        # nothing is placed after the halt, on either
        assert on.venue.sent == off.venue.sent

    def test_a_halt_is_never_honoured_later_than_before(self, tmp_path,
                                                        monkeypatch):
        """A quiet book wakes nothing: the reconciliation step, on its
        unchanged cadence, is then the halt check, exactly as before."""
        off = self.run(tmp_path / "off", monkeypatch, QUIET, None)
        on = self.run(tmp_path / "on", monkeypatch, QUIET, "ON")
        assert on.times("cancel") == off.times("cancel") == [10.0]
        assert ([b["utc"] for b in on.kinds("L5_BTC5M_BLOCKED")]
                == [b["utc"] for b in off.kinds("L5_BTC5M_BLOCKED")])

    def test_the_optional_fallback_wake_finds_a_halt_on_a_quiet_book(
            self, tmp_path, monkeypatch):
        on = self.run(tmp_path, monkeypatch, QUIET, "ON",
                      env={RUN.WAKE_FALLBACK_ENV: "1"})
        t = on.times("cancel")[0]
        assert 6.2 <= t <= 6.2 + 1.0 + 2 * RUN.WAKE_SLICE_S
        assert on.kinds("L5_BTC5M_WAKE")[0]["trigger"] == RUN.WAKE_FALLBACK

    def test_the_halt_is_read_on_every_wake(self, tmp_path, monkeypatch):
        on = Rig(tmp_path, monkeypatch, busy()).trade()
        s = on.summary()
        # one read per reconciliation step, one per wake (none decided)
        assert s["early_decisions"] == 0 and s["wakes"] > 100
        assert len(on.halt_calls) == s["reconciliation_steps"] + s["wakes"]

    def test_a_standing_halt_is_acted_on_once_per_interval(self, tmp_path,
                                                           monkeypatch):
        off = self.run(tmp_path / "off", monkeypatch, busy(), None)
        on = self.run(tmp_path / "on", monkeypatch, busy(), "ON")
        # ONE early cancelling pass (at ~6.3 s). After it nothing of ours
        # rests, so a later wake cancels nothing: it is either held, or an
        # early pass through `gates`, which refuses and is recorded
        assert on.summary()["halt_wakes"] == 1
        assert on.n("cancel") == off.n("cancel") == 1
        # the same signed calls in the same order; only the cancel is sooner
        assert [k for _t, k in on.calls] == [k for _t, k in off.calls]
        extra = (len(on.kinds("L5_BTC5M_BLOCKED"))
                 - len(off.kinds("L5_BTC5M_BLOCKED")))
        assert 1 <= extra <= 1 + RUN.WAKE_MAX_EARLY_DEFAULT
        assert on.steps()[-1]["t_in_window_s"] <= 5.0    # no step after it

    def test_the_operator_halt_is_honoured_at_the_next_wake(self, tmp_path,
                                                            monkeypatch):
        r = Rig(tmp_path, monkeypatch, busy())
        r.clock.at.append((6.2, lambda: monkeypatch.setenv(
            AUTH.LIVE_HALT_ENV, "1")))
        r.trade()
        assert 6.2 <= r.times("cancel")[0] <= 7.4
        assert r.kinds("L5_BTC5M_BLOCKED")[0]["reason"] == "OPERATOR_HALT"
        assert r.times("submit") == [0.0]

    def test_an_unreadable_halt_record_is_a_halt(self, tmp_path,
                                                 monkeypatch):
        r = resting(tmp_path, monkeypatch)

        def boom():
            raise ConnectionError("halt store")
        r.session.halt_fn = boom
        assert RUN.wake_halted(r.session).startswith("SHARED_HALT:UNREADABLE")
        wk = RUN.wake_wait(r.session, WS_T + 200.0, None, {"ok": True})
        assert wk == {"kind": RUN.WAKE_HALT, "decide": False,
                      "trigger": RUN.WAKE_BOOK, "held": "OWN_ORDERS_OPEN"}

    def test_a_halt_wake_never_decides_even_if_the_halt_clears(
            self, tmp_path, monkeypatch):
        """Halted when the wake read it, clear when `gates` reads it a
        moment later: the body is skipped; no step, no poll, no order."""
        flips = {"n": 0}

        def halt():
            flips["n"] += 1
            # the wake's own read at ~6.3 s is the only refusing one
            return ({"ok": False, "reason": "BLIP"} if flips["n"] == 3
                    else {"ok": True})
        r = Rig(tmp_path, monkeypatch, busy(stop=6.6), halt=halt).trade()
        assert [w["wake"] for w in r.kinds("L5_BTC5M_WAKE")] == [
            RUN.WAKE_HALT]
        assert r.kinds("L5_BTC5M_BLOCKED") == []
        assert r.early() == []
        # every order read still sits on a reconciliation step
        recon = {e["t_in_window_s"] for e in r.steps("RECONCILE")}
        assert set(round(t, 2) for t in r.times("order")) <= recon


# ======================================================================
# 7. THE FALLBACK IS BOUNDED, AND IS THE OLD CADENCE
# ======================================================================
class TestBoundedFallback:

    def test_a_quiet_book_steps_exactly_as_before(self, tmp_path,
                                                  monkeypatch):
        off = Rig(tmp_path / "off", monkeypatch, QUIET, flag=None).trade()
        on = Rig(tmp_path / "on", monkeypatch, QUIET).trade()
        assert on.summary()["wakes"] == 0
        assert on.calls == off.calls and on.venue.sent == off.venue.sent
        assert on.halt_calls == off.halt_calls
        assert on.risk_calls == off.risk_calls
        assert ([strip(e) for e in on.steps()]
                == [dict(strip(e), wake={"kind": "RECONCILE"})
                    for e in off.steps()])

    def test_no_step_is_ever_later_than_one_cadence_after_the_last(
            self, tmp_path, monkeypatch):
        for i, (timeline, kw) in enumerate((
                (QUIET, {}), (busy(), {}), (LATE, {}),
                (busy(), {"venue_kw": {"preflight": "FAILED"}}))):
            on = Rig(tmp_path / str(i), monkeypatch, timeline, **kw).trade()
            ts = [e["t_in_window_s"] for e in on.steps()]
            assert max(b - a for a, b in zip(ts, ts[1:])) <= RUN.STEP_S + 1e-6

    def test_the_local_fallback_wake_decides_without_a_book_event(
            self, tmp_path, monkeypatch):
        on = Rig(tmp_path, monkeypatch, QUIET,
                 venue_kw={"preflight": "FAILED"},
                 env={RUN.WAKE_FALLBACK_ENV: "2",
                      RUN.WAKE_MAX_EARLY_ENV: "60"}).trade()
        assert on.early() and all(e["wake"]["kind"] == RUN.WAKE_FALLBACK
                                  for e in on.early())
        steps = on.steps()
        for a, b in zip(steps, steps[1:]):
            if b["wake"]["kind"] != "RECONCILE":
                assert b["t_in_window_s"] - a["t_in_window_s"] >= 2.0 - 1e-6
        assert on.calls == []                            # nothing signed
