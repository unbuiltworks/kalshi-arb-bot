"""C6 EXECUTION LATENCY (2026-12-13), every flag default OFF.

On the REAL executor (`_winwin_step` -> `_winwin_set_step`, `_place`,
`_cancel`, durable ledger, shared reservation); only the venue is a double.
Offline; not venue evidence; a quoted price is not a fill."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from src import l5_shared_reservation as RESV
from tests import test_l5_btc5m_execution as T5
from tests.test_l5_btc5m_execution import armed, clean_env, rig  # noqa: F401

M = T5.MARKET
UP, DN = WW.UP, WW.DOWN
TWO = json.dumps({"phased": 2, "two_sided_open": True})
FLAGS = (LAT.MEASURE_ENV, LAT.EVENT_LOOP_ENV, LAT.SAME_CYCLE_ENV,
         LAT.REPRICE_MIN_TICKS_ENV, LAT.EVENT_LOOP_MIN_INTERVAL_ENV,
         LAT.EVENT_LOOP_HEARTBEAT_ENV)


@pytest.fixture(autouse=True)
def no_flags(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def ww(monkeypatch, armed):                                  # noqa: F811
    monkeypatch.setenv(WW.ENV, "ON")
    monkeypatch.setenv(WW.PARAMS_ENV, TWO)


@pytest.fixture
def calls(rig):                                              # noqa: F811
    """Record the order of venue calls: cancel / read / submit."""
    log = []
    v = rig.venue
    c0, o0, s0 = v.cancel, v.order, v.submit

    def cancel(oid, market_slug=None):
        log.append(("cancel", oid))
        return c0(oid, market_slug=market_slug)

    def order(oid):
        got = o0(oid)
        log.append(("read", oid, got["state"]))
        return dict(got, lastTransactTime="2026-01-01T00:00:00Z")

    def submit(intent):
        out = s0(intent)
        log.append(("submit", intent["side"], str(intent["price"])))
        return out
    v.__dict__.update(cancel=cancel, order=order, submit=submit)
    return log


def step(rig, bid, ask, t):                                  # noqa: F811
    report = {"placed": [], "refused": [], "cancelled": [], "fills": [],
              "exposure": {}}
    ex = rig.ex
    report["fills"].extend(ex.poll()["fills"])
    ex._save_or_halt()
    ex.sync_reservation()
    ex._step_book = {"bid": bid, "ask": ask, "age_s": 0.1}
    ex._winwin_step(M, rig.now, t, report)
    ex._save_or_halt()
    ex.sync_reservation()
    rig.tick(2)
    return report, report["winwin"]


def opened_and_down_filled(rig):                             # noqa: F811
    step(rig, "0.30", "0.32", 30.0)
    assert [(s["side"], D(s["price"])) for s in rig.venue.sent] == [
        (UP, D("0.26")), (DN, D("0.64"))]
    rig.venue.fill("v2")


def live_per_side(rig):                                      # noqa: F811
    out = {}
    for r in rig.ex.live_orders().values():
        out[r["side"]] = out.get(r["side"], 0) + 1
    return out


# ------------------------------------------------------- flags off

def test_all_flags_default_off():
    assert not LAT.measure_on() and not LAT.event_loop_on()
    assert not LAT.same_cycle_on() and LAT.reprice_min_ticks() == 0
    assert LAT.step_fields({"winwin": {"why": "X"}}) == {}


def test_flag_off_replacement_still_waits_one_step(rig, ww, calls):  # noqa: F811
    opened_and_down_filled(rig)
    rep, tr = step(rig, "0.30", "0.32", 60.0)
    assert len(rig.venue.sent) == 2 and "same_cycle_replace" not in tr
    assert "latency" not in rep
    step(rig, "0.30", "0.32", 62.0)
    assert D(rig.venue.sent[-1]["price"]) == D("0.28")


# ------------------------------------------------------- same-cycle replace

def test_same_cycle_replace_after_confirmed_cancel(
        rig, ww, calls, monkeypatch):                        # noqa: F811
    monkeypatch.setenv(LAT.SAME_CYCLE_ENV, "ON")
    opened_and_down_filled(rig)
    n = len(calls)
    rep, tr = step(rig, "0.30", "0.32", 60.0)
    s = rig.venue.sent[-1]
    assert len(rig.venue.sent) == 3
    assert (s["side"], D(s["price"]), s["post_only"]) == (UP, D("0.28"), True)
    seq = calls[n:]
    # cancel by exact id, re-read terminal, THEN the replacement submit
    i_c = seq.index(("cancel", "v1"))
    i_r = next(i for i, c in enumerate(seq) if c[0] == "read" and c[1] == "v1"
               and "CANCEL" in c[2] and i > i_c)
    i_s = next(i for i, c in enumerate(seq) if c[0] == "submit")
    assert i_c < i_r < i_s
    assert tr["same_cycle_replace"]["first_pass"]["cancelled"] == ["v1"] or \
        tr["same_cycle_replace"]["first_pass"]["cancelled"]
    assert live_per_side(rig) == {UP: 1}
    # nothing more is sent on the next step: the set is complete
    step(rig, "0.30", "0.32", 62.0)
    assert len(rig.venue.sent) == 3


def test_unconfirmed_cancel_places_nothing(rig, ww, calls, monkeypatch):  # noqa: F811
    monkeypatch.setenv(LAT.SAME_CYCLE_ENV, "ON")
    opened_and_down_filled(rig)
    rig.venue.lag["v1"] = 10
    rep, tr = step(rig, "0.30", "0.32", 60.0)
    assert len(rig.venue.sent) == 2 and rep["placed"] == []
    assert "same_cycle_replace" not in tr
    agg = RESV.aggregate()
    assert D(agg["by_lane"][X.STRATEGY]) >= D("0.5") * D("0.26")


def test_fill_found_by_cancel_reread_waits(rig, ww, calls, monkeypatch):  # noqa: F811
    monkeypatch.setenv(LAT.SAME_CYCLE_ENV, "ON")
    opened_and_down_filled(rig)
    rig.venue.fill_on_cancel.add("v1")
    rep, tr = step(rig, "0.30", "0.32", 60.0)
    assert len(rig.venue.sent) == 2 and "same_cycle_replace" not in tr


def test_same_cycle_reenters_once_and_obeys_risk(rig, ww, calls, monkeypatch):  # noqa: F811
    monkeypatch.setenv(LAT.SAME_CYCLE_ENV, "ON")
    opened_and_down_filled(rig)
    # another lane takes what is left of the shared budget: the
    # replacement is refused by `_place`, in the same cycle as well
    usd = D("9.60")
    while not RESV.reserve(lane="OTHER", key="o", usd=str(usd),
                           now=rig.now)["ok"]:
        usd -= D("0.01")
        assert usd > 0
    rep, tr = step(rig, "0.30", "0.32", 60.0)
    assert len(rig.venue.sent) == 2
    assert not any(r["side"] == UP for r in rig.ex.live_orders().values())


# ------------------------------------------------------- measurement

def test_measured_fields(rig, ww, calls, monkeypatch):      # noqa: F811
    monkeypatch.setenv(LAT.SAME_CYCLE_ENV, "ON")
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    clock = iter(1767225600.0 + 0.1 * i for i in range(10000))
    monkeypatch.setattr(LAT, "wall", lambda: next(clock))
    opened_and_down_filled(rig)
    LAT.begin_step(rig.ex, M)
    rep, tr = step(rig, "0.30", "0.32", 60.0)       # poll books the DN fill
    rec = LAT.end_step(rig.ex)
    assert rec["label"] == "MEASURED"
    assert rec["cancels_confirmed"] == 1 and rec["same_cycle_replace"] == 1
    assert len(rec["cancel_confirm_to_replace_submit_s"]) == 1
    assert 0 <= rec["cancel_confirm_to_replace_submit_s"][0] < 1
    assert len(rec["decision_to_ack_s"]) == 1
    # the DN fill was booked by the poll before the step began here, so
    # it is timed at the re-entry decision against the venue's fill time
    assert rec["fill_to_decision_s"] and rec["fill_to_decision_s"][0] > 0
    f = LAT.step_fields({"latency": rec, "winwin": tr})
    assert f["latency"]["label"] == "MEASURED"
    assert "same_cycle_replace" in f["c6_winwin"]
    json.dumps(f)


def test_full_step_carries_latency(rig, monkeypatch, armed):  # noqa: F811
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    rep = rig.step()
    assert rep["latency"]["label"] == "MEASURED"
    assert rep["latency"]["decisions"] == 1
    monkeypatch.delenv(LAT.MEASURE_ENV)
    assert "latency" not in rig.step()


# ------------------------------------------------------- churn guard

def test_reprice_guard_pure():
    k = LAT.keep_instead_of_reprice
    assert k("0.26", "0.5", "0.27", "0.5", 2)
    assert not k("0.26", "0.5", "0.28", "0.5", 2)
    assert not k("0.26", "0.5", "0.25", "0.5", 2)        # lower: reprice
    assert not k("0.26", "0.6", "0.27", "0.5", 2)        # more qty
    assert not k("0.26", "0.5", "0.27", "0.5", 0)


def burst(rig, n=12, t0=62.0):                               # noqa: F811
    """After the DN leg filled, the UP completion rests at the bid 0.27;
    the bid then flickers 0.28 / 0.27 every half second."""
    for i in range(n):
        bid, ask = ("0.28", "0.30") if i % 2 == 0 else ("0.27", "0.29")
        step(rig, bid, ask, t0 + i * 0.5)


def completion_resting(rig, monkeypatch):                    # noqa: F811
    monkeypatch.setenv(LAT.SAME_CYCLE_ENV, "ON")
    opened_and_down_filled(rig)
    step(rig, "0.27", "0.29", 60.0)
    assert D(rig.venue.sent[-1]["price"]) == D("0.27")


def test_book_burst_no_extra_submits_or_cancels(rig, ww, calls, monkeypatch):  # noqa: F811
    completion_resting(rig, monkeypatch)
    monkeypatch.setenv(LAT.REPRICE_MIN_TICKS_ENV, "2")
    sent, canc = len(rig.venue.sent), len(rig.venue.cancelled)
    burst(rig)
    assert len(rig.venue.sent) == sent and len(rig.venue.cancelled) == canc
    assert all(n <= 1 for n in live_per_side(rig).values())


def test_book_burst_without_guard_churns(rig, ww, calls, monkeypatch):  # noqa: F811
    """The control: the same burst with the guard off does reprice."""
    completion_resting(rig, monkeypatch)
    canc = len(rig.venue.cancelled)
    burst(rig)
    assert len(rig.venue.cancelled) > canc
    assert all(n <= 1 for n in live_per_side(rig).values())


def test_guard_never_keeps_a_dearer_order(rig, ww, calls, monkeypatch):  # noqa: F811
    completion_resting(rig, monkeypatch)
    monkeypatch.setenv(LAT.REPRICE_MIN_TICKS_ENV, "5")
    canc = len(rig.venue.cancelled)
    step(rig, "0.26", "0.28", 62.0)          # wanted price falls: reprice
    assert len(rig.venue.cancelled) == canc + 1
    assert D(rig.venue.sent[-1]["price"]) == D("0.26")


# ------------------------------------------------------- event loop

class Book:
    def __init__(self):
        self.bid, self.ask, self.n = "0.30", "0.32", 0

    def snapshot(self, market):
        return {"bid": self.bid, "ask": self.ask, "book_updates": self.n,
                "bid_shares": self.n}


class Ex:
    def __init__(self):
        self.live = {}
        self.calls = 0

    def live_orders(self):
        return dict(self.live)

    def owns_venue_order_id(self, vid):
        return vid == "mine"

    def __getattr__(self, name):
        raise AssertionError("event wait reached for ex.%s" % name)


class T:
    def __init__(self, book):
        self.ws_book = book


class Sess:
    market = M

    def __init__(self, on_tick=None):
        self.t = T(Book())
        self.ex = Ex()
        self.now = 1000.0
        self.on_tick = on_tick
        self._iter_t0 = self.now

    def clock(self):
        return self.now

    def sleep(self, s):
        self.now += max(s, 0.0)
        if self.on_tick:
            self.on_tick(self)


def test_event_loop_bounded_heartbeat(monkeypatch):
    s = Sess()
    LAT.event_wait(s, 2000.0)
    assert s.now - 1000.0 == pytest.approx(LAT.HEARTBEAT_DEFAULT_S, abs=0.06)
    assert s._evloop["last"]["reason"] == LAT.WAKE_HEARTBEAT


def test_size_only_book_updates_do_not_wake():
    def tick(sess):
        sess.t.ws_book.n += 1
    s = Sess(tick)
    LAT.event_wait(s, 2000.0)
    assert s._evloop["last"]["reason"] == LAT.WAKE_HEARTBEAT


def test_book_burst_is_rate_limited(monkeypatch):
    """A price change every slice: decisions are at most one per minimum
    interval."""
    def tick(sess):
        b = sess.t.ws_book
        b.bid = "0.31" if b.bid == "0.30" else "0.30"
    s = Sess(tick)
    starts = []
    while s.now < 1010.0:
        s._iter_t0 = s.now
        starts.append(s.now)
        LAT.event_wait(s, 1010.0)
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert min(gaps) >= LAT.MIN_INTERVAL_DEFAULT_S - 1e-9
    assert len(starts) <= 10 / LAT.MIN_INTERVAL_DEFAULT_S + 1
    assert s._evloop["wakes"].get(LAT.WAKE_BOOK)


def test_owned_hint_wakes_sooner_foreign_does_not():
    s = Sess()
    s._iter_t0 = s.now
    LAT.event_wait(s, 2000.0)                       # initialise
    s._iter_t0 = s.now
    t0 = s.now
    s._wake_order_events = [("other", "FILL")]
    LAT.event_wait(s, 2000.0)
    assert s._evloop["last"]["reason"] == LAT.WAKE_HEARTBEAT
    s._iter_t0 = s.now
    t0 = s.now
    s._wake_order_events.append(("mine", "FILL"))
    LAT.event_wait(s, 2000.0)
    assert s._evloop["last"]["reason"] == LAT.WAKE_ORDER_HINT
    assert s.now - t0 == pytest.approx(LAT.MIN_INTERVAL_DEFAULT_S, abs=0.06)
    # a hint books nothing: the ledger double was only read
    assert s.ex.live == {}


def test_cancel_pending_wakes_for_reread():
    s = Sess()
    s.ex.live = {"c": {"cancel_requested": True, "state": "LIVE"}}
    LAT.event_wait(s, 2000.0)
    assert s._evloop["last"]["reason"] == LAT.WAKE_CANCEL_PENDING


def test_config_bounds(monkeypatch):
    monkeypatch.setenv(LAT.EVENT_LOOP_MIN_INTERVAL_ENV, "0.01")
    monkeypatch.setenv(LAT.EVENT_LOOP_HEARTBEAT_ENV, "99")
    c = LAT.event_loop_config(5.0)
    assert c["min_interval_s"] == LAT.MIN_INTERVAL_FLOOR_S
    assert c["heartbeat_s"] == 5.0


def test_runner_wake_wait_routes_only_with_flag(monkeypatch):
    s = Sess()
    s._wake = None
    RUN.wake_wait(s, 2000.0)
    assert s.now - 1000.0 == pytest.approx(RUN.STEP_S)
    assert not hasattr(s, "_evloop")
    monkeypatch.setenv(LAT.EVENT_LOOP_ENV, "ON")
    s2 = Sess()
    assert RUN.wake_wait(s2, 2000.0) is None
    assert s2._evloop["last"]["reason"] == LAT.WAKE_HEARTBEAT


# ------------------------------------------------------- the real session

def _session_steps(tmp_path, monkeypatch, capsys):
    from tests import test_l5_btc5m_ac_steplog as AS
    AS._SEEN.clear()
    try:
        rig = AS.run_session(tmp_path, monkeypatch)
        return rig, AS.printed(capsys, "L5_BTC5M_STEP")
    finally:
        AS._SEEN.clear()


def test_session_flags_off_step_line_unchanged(tmp_path, monkeypatch, capsys):
    _rig, steps = _session_steps(tmp_path, monkeypatch, capsys)
    assert steps
    for s in steps:
        assert not {"latency", "c6_winwin", "event_loop"} & set(s)


def test_session_measured_and_event_loop(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    monkeypatch.setenv(LAT.EVENT_LOOP_ENV, "ON")
    _rig, steps_on = _session_steps(tmp_path / "on", monkeypatch, capsys)
    assert steps_on
    for s in steps_on:
        assert s["latency"]["label"] == "MEASURED"
        assert s["latency"]["decisions"] >= 1
    assert any("event_loop" in s for s in steps_on)
    assert any(x for s in steps_on for x in s["latency"]["decision_to_ack_s"])



# ------------------------------------------------------- engine hook

def _hook_rig(rig, monkeypatch, fn, on=True):               # noqa: F811
    if on:
        monkeypatch.setenv(LAT.ENGINE_HOOK_ENV, "ON")
    rig.step(bid="0.30", ask="0.32", t=30.0)
    assert len(rig.venue.sent) == 2
    rig.ex.set_resting_hook(fn)
    rig.tick(1)


def _cancel_side(side, seen=None):
    def fn(view):
        if seen is not None:
            seen.append(view)
        return {"cancel": [o["client_order_id"] for o in view["orders"]
                           if o["side"] == side]}
    return fn


def test_hook_not_called_with_flag_off(rig, ww, calls, monkeypatch):  # noqa: F811
    seen = []
    _hook_rig(rig, monkeypatch, _cancel_side(UP, seen), on=False)
    rep = rig.step(bid="0.30", ask="0.32", t=31.0)
    assert seen == [] and "engine_hook" not in rep
    assert rig.venue.cancelled == []


def test_hook_cancel_exact_id_confirmed_then_same_cycle_replacement(
        rig, ww, calls, monkeypatch):                        # noqa: F811
    seen = []
    _hook_rig(rig, monkeypatch, _cancel_side(UP, seen))
    n = len(calls)
    rep = rig.step(bid="0.30", ask="0.32", t=31.0)
    assert seen and all("venue_order_id" not in o for o in seen[0]["orders"])
    assert rep["engine_hook"]["cancelled"][0]["terminal"] is True
    seq = calls[n:]
    i_c = seq.index(("cancel", "v1"))
    i_r = next(i for i, c in enumerate(seq) if i > i_c and c[0] == "read"
               and c[1] == "v1" and "CANCEL" in c[2])
    subs = [i for i, c in enumerate(seq) if c[0] == "submit"]
    # the replacement is placed in the same step, after the confirmation
    assert subs and subs[0] > i_r and seq[subs[0]][1] == UP
    assert live_per_side(rig) == {UP: 1, DN: 1}


def test_hook_cannot_cancel_foreign_or_unknown(rig, ww, calls, monkeypatch):  # noqa: F811
    _hook_rig(rig, monkeypatch, lambda v: {"cancel": ["nope", 7, None]})
    rep = rig.step(bid="0.30", ask="0.32", t=31.0)
    assert rig.venue.cancelled == []
    assert rep["engine_hook"]["refused"] == ["NOT_OWN_OPEN_ORDER"] * 3


def test_hook_error_does_nothing(rig, ww, calls, monkeypatch):  # noqa: F811
    def boom(view):
        raise RuntimeError("x")
    _hook_rig(rig, monkeypatch, boom)
    rep = rig.step(bid="0.30", ask="0.32", t=31.0)
    assert rep["engine_hook"]["error"] == "RuntimeError"
    assert rig.venue.cancelled == []


def test_hook_measured_intervals_and_fill_in_flight(
        rig, ww, calls, monkeypatch):                        # noqa: F811
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    clock = iter(1767225600.0 + 0.1 * i for i in range(100000))
    monkeypatch.setattr(LAT, "wall", lambda: next(clock))
    _hook_rig(rig, monkeypatch, _cancel_side(DN))
    rig.ex._c6_event = {"reason": LAT.WAKE_BOOK, "t": LAT.wall()}
    rig.venue.fill_on_cancel.add("v2")           # the fill beats the cancel
    rep = rig.step(bid="0.30", ask="0.32", t=31.0)
    L = rep["latency"]
    assert len(L["event_to_cancel_request_s"]) == 1
    assert L["event_to_cancel_request_s"][0] > 0
    # the hook's DOWN cancel, then the Win-Win step's own withdrawal of the
    # UP opening after the fill changed the state: each confirmed by re-read
    assert len(L["cancel_request_to_confirm_s"]) == len(rep["cancelled"])
    assert all(x >= 0 for x in L["cancel_request_to_confirm_s"])
    assert [D(x) for x in L["fills_while_cancel_in_flight"]] == [D("0.5")]
    assert rig.ex.inventory(M)[DN]["qty"] == D("0.5")    # booked by re-read


def test_unconfirmed_hook_cancel_confirmed_on_a_later_poll(
        rig, ww, calls, monkeypatch):                        # noqa: F811
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    _hook_rig(rig, monkeypatch, _cancel_side(UP))
    rig.venue.lag["v1"] = 1
    rep = rig.step(bid="0.30", ask="0.32", t=31.0)
    assert rep["latency"]["cancel_request_to_confirm_s"] == []
    assert len(rig.venue.sent) == 2              # nothing while in flight
    rig.ex.set_resting_hook(lambda v: {})
    rig.tick(1)
    rep = rig.step(bid="0.30", ask="0.32", t=32.0)
    assert len(rep["latency"]["cancel_request_to_confirm_s"]) == 1


def test_event_wait_hands_the_event_to_the_executor():
    def tick(sess):
        sess.t.ws_book.bid = "0.31"
    s = Sess(tick)
    LAT.event_wait(s, 2000.0)
    assert s.ex._c6_event["reason"] == LAT.WAKE_BOOK
    assert s.ex._c6_event["t"] is not None
