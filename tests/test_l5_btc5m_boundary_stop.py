"""BTC5m window-boundary stop (L5_BTC5M_BOUNDARY_STOP, default off).

Offline and deterministic: the scripted venue and rig of
tests/test_l5_btc5m_runner.py. What is proved is the SEQUENCE -- after a
stop is requested no market without exposure is opened, a window that
holds exposure runs exactly as an unstopped one and closes clean, and the
lane is then durably disarmed. Nothing here is evidence about the hosting
platform's signal delivery or timing.
"""
from __future__ import annotations

import datetime as dt
import os
import signal
from decimal import Decimal as D

import pytest

from src import l5_btc5m_boundary_stop as BSTOP
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_persistent_mode as PMODE
from tests import test_l5_btc5m_runner as TR

UTC = dt.timezone.utc
M, WS = TR.M, TR.WS
QUOTE = {"bid": D("0.60"), "ask": D("0.62"), "age_s": 0.1}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.delenv(BSTOP.ENABLE_ENV, raising=False)
    monkeypatch.delenv(BSTOP.STOP_FILE_ENV, raising=False)
    BSTOP._reset_for_tests()
    yield
    BSTOP._reset_for_tests()


def on(monkeypatch):
    monkeypatch.setenv(BSTOP.ENABLE_ENV, "ON")


def stop_at(t_stop, source=BSTOP.SOURCE_SIGTERM):
    """A book reader that requests the stop once the window is t_stop in."""
    def book(t):
        if t >= t_stop:
            BSTOP.request(source)
        return dict(QUOTE)
    return book


def sent_shape(rig):
    return [(s["market"], s["side"], str(s["price"]), str(s["qty"]))
            for s in rig.venue.sent]


FILL = {12.0: ("v1", "0.05")}


# ------------------------------------------------------------ switch unset
def test_switch_unset_a_set_flag_and_a_stop_file_change_nothing(
        tmp_path, monkeypatch):
    base = TR.Rig(tmp_path / "a", monkeypatch, fill_at=dict(FILL))
    base_rep = base.session.run()
    # the flag is set and a stop file exists, but the switch is not ON
    f = tmp_path / "STOP"
    f.write_text("")
    monkeypatch.setenv(BSTOP.STOP_FILE_ENV, str(f))
    BSTOP.request(BSTOP.SOURCE_SIGTERM)
    assert BSTOP.requested() is None
    assert BSTOP.install() == {"installed": False, "reason": "SWITCH_OFF"}
    rig = TR.Rig(tmp_path / "b", monkeypatch, fill_at=dict(FILL))
    rep = rig.session.run()
    assert rig.venue.sent and sent_shape(rig) == sent_shape(base)
    assert rep["submitted"] == base_rep["submitted"]
    assert rep["fills_qty"] == base_rep["fills_qty"]
    assert not rig.kinds("L5_BTC5M_BOUNDARY_STOP")
    assert RUN.boundary_stop_step(rig.ex, lambda *a: None,
                                  now=dt.datetime.now(UTC)) is None


@pytest.mark.parametrize("value", ["", "on", "1", "YES", "true"])
def test_only_the_exact_token_enables(monkeypatch, value):
    monkeypatch.setenv(BSTOP.ENABLE_ENV, value)
    BSTOP.request(BSTOP.SOURCE_SIGTERM)
    assert BSTOP.enabled() is False and BSTOP.requested() is None


# ------------------------------------------- requested before the open
def test_stop_before_the_open_places_nothing_and_never_arms(
        tmp_path, monkeypatch):
    on(monkeypatch)
    rig = TR.Rig(tmp_path, monkeypatch)
    BSTOP.request(BSTOP.SOURCE_SIGTERM)
    rep = rig.session.run()
    assert rep["started"] is False and rep["reason"] == BSTOP.REASON
    assert rep["phase"] == "BEFORE_WAIT"
    assert rig.venue.sent == [] and rig.venue.armed is False
    assert rig.ex.orders() == {}
    assert not os.path.exists(rig.session.marker())


def test_stop_while_waiting_for_the_open_places_nothing(tmp_path, monkeypatch):
    on(monkeypatch)
    rig = TR.Rig(tmp_path, monkeypatch)
    real_sleep = rig.clock.sleep

    def sleep(s):
        real_sleep(s)
        BSTOP.request(BSTOP.SOURCE_SIGTERM)     # arrives during the wait
    rig.session.sleep = sleep
    rep = rig.session.run()
    assert rep["started"] is False and rep["phase"] == "WAITING_FOR_OPEN"
    assert rig.clock() < WS.timestamp()
    assert rig.venue.sent == [] and rig.venue.armed is False


def test_stop_during_preflight_does_not_arm(tmp_path, monkeypatch):
    on(monkeypatch)
    rig = TR.Rig(tmp_path, monkeypatch)
    pf = rig.venue.preflight

    def preflight():
        BSTOP.request(BSTOP.SOURCE_SIGTERM)
        return pf()
    rig.venue.preflight = preflight
    rep = rig.session.run()
    assert rep["started"] is False and rep["phase"] == "BEFORE_ARM"
    assert rig.venue.sent == [] and rig.venue.armed is False


def test_stop_after_arming_but_before_any_order_opens_nothing(
        tmp_path, monkeypatch):
    on(monkeypatch)
    rig = TR.Rig(tmp_path, monkeypatch)

    def arm(t):
        t.arm()
        BSTOP.request(BSTOP.SOURCE_SIGTERM)     # armed, nothing sent yet
    rig.session.arm_fn = arm
    rep = rig.session.run()
    assert rig.venue.sent == [] and rig.ex.orders() == {}
    ev = rig.kinds("L5_BTC5M_BOUNDARY_STOP")
    assert len(ev) == 1 and ev[0]["phase"] == "WINDOW_NOT_OPENED"
    assert not rig.kinds("L5_BTC5M_STEP")
    # closed through the normal path: disarmed, clean
    assert rep["close"]["clean"] is True
    assert rig.venue.disarmed_with == "BTC5M_SESSION_CLOSED"
    assert rig.venue.armed is False


# -------------------------------------------- requested inside a window
def test_stop_mid_window_with_exposure_finishes_the_window_unchanged(
        tmp_path, monkeypatch):
    base = TR.Rig(tmp_path / "a", monkeypatch, fill_at=dict(FILL))
    base_rep = base.session.run()
    on(monkeypatch)
    rig = TR.Rig(tmp_path / "b", monkeypatch, fill_at=dict(FILL),
                 book=stop_at(20.0))
    rep = rig.session.run()
    req = BSTOP.requested()
    assert req is not None and req["source"] == BSTOP.SOURCE_SIGTERM
    # the window was NOT cut short: identical orders, steps past the stop,
    # and the same last step as the unstopped window
    assert sent_shape(rig) == sent_shape(base) and rig.venue.sent
    t_steps = [e["t_in_window_s"] for e in rig.kinds("L5_BTC5M_STEP")]
    assert t_steps == [e["t_in_window_s"]
                       for e in base.kinds("L5_BTC5M_STEP")]
    assert max(t_steps) > 200
    assert max(t_steps) < RUN.WINDOW_S - RUN.CANCEL_LEAD_S
    assert not rig.kinds("L5_BTC5M_BOUNDARY_STOP")
    # every own order is terminal by exact-id cancel + re-read
    assert rep["close"]["clean"] is True and rig.ex.live_orders() == {}
    owned = {r["venue_order_id"] for r in rig.ex.orders().values()}
    assert {oid for oid, _m in rig.venue.cancelled} <= owned
    assert rig.venue.armed is False
    assert rep["fills_qty"] == base_rep["fills_qty"]
    assert rep["settlement"] == base_rep["settlement"]


def next_session(rig, tmp_path, market, ws):
    """A second window on the SAME executor and venue."""
    return RUN.Session(
        market=market, executor=rig.ex, transport=rig.venue,
        root=str(tmp_path / "root"), book_fn=lambda m: dict(QUOTE),
        p_fn=lambda m, w, now: {"ok": True, "p_up": "0.75"},
        risk_fn=TR.ok_risk, halt_fn=TR.ok_halt, clock=rig.clock,
        sleep=rig.clock.sleep, arm_fn=lambda t: t.arm(),
        bounds_fn=lambda m: {"start": ws.isoformat(), "end": (
            ws + dt.timedelta(minutes=5)).isoformat(), "source": "VENUE"})


def test_after_a_mid_window_stop_the_next_window_is_not_opened(
        tmp_path, monkeypatch):
    on(monkeypatch)
    rig = TR.Rig(tmp_path, monkeypatch, fill_at=dict(FILL),
                 book=stop_at(20.0))
    rig.session.run()
    n_sent = len(rig.venue.sent)
    assert n_sent > 0
    ws2 = WS + dt.timedelta(minutes=5)
    m2 = "cpc-btc-updown-5m-2026-11-11-1205z"
    # 1. the session layer refuses it
    rep2 = next_session(rig, tmp_path, m2, ws2).run()
    assert rep2["started"] is False and rep2["reason"] == BSTOP.REASON
    assert len(rig.venue.sent) == n_sent and rig.venue.armed is False
    # 2. and so does the executor's own gate, even fully armed for it
    monkeypatch.setenv(X.MARKET_ENV, m2)
    monkeypatch.setenv(X.NOT_AFTER_ENV, "2026-11-11T12:10:00Z")
    rig.venue.armed = True
    at = ws2 + dt.timedelta(seconds=5)
    assert rig.ex.arming_refusal(m2, at) == BSTOP.REASON
    BSTOP._reset_for_tests()
    assert rig.ex.arming_refusal(m2, at) != BSTOP.REASON


def test_the_executor_gate_never_refuses_a_market_with_exposure(
        tmp_path, monkeypatch):
    on(monkeypatch)
    seen = {}

    def book(t):
        if t >= 20.0 and "before" not in seen:
            now = WS + dt.timedelta(seconds=t)
            seen["before"] = rig.ex.arming_refusal(M, now)
            BSTOP.request(BSTOP.SOURCE_SIGTERM)
            seen["after"] = rig.ex.arming_refusal(M, now)
        return dict(QUOTE)
    rig = TR.Rig(tmp_path, monkeypatch, fill_at=dict(FILL), book=book)
    rig.session.run()
    assert seen["before"] is None and seen["after"] is None


def test_market_opened_counts_working_or_filled_rows_only():
    rows = {"a": {"market": "m", "state": "CANCELLED", "filled_qty": "0"},
            "b": {"market": "m", "state": "REJECTED", "filled_qty": "0"},
            "c": {"market": "n", "state": "LIVE", "filled_qty": "0"}}
    assert BSTOP.market_opened(rows, "m") is False
    assert BSTOP.market_opened(rows, "n") is True
    rows["a"]["filled_qty"] = "0.05"
    assert BSTOP.market_opened(rows, "m") is True
    assert BSTOP.market_opened(None, "m") is None        # unreadable


def test_an_unreadable_ledger_refuses_the_opening(monkeypatch):
    on(monkeypatch)
    assert BSTOP.new_market_refusal(None, "m") is None   # no stop: nothing
    BSTOP.request(BSTOP.SOURCE_SIGTERM)
    assert BSTOP.new_market_refusal(None, "m") == BSTOP.REASON
    assert BSTOP.new_market_refusal({}, "m") == BSTOP.REASON


# ------------------------------------------------- between windows: disarm
def armed_state(tmp_path, monkeypatch, state=PMODE.ARMED):
    p = tmp_path / "state.json"
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, str(p))
    assert PMODE.write_state(state, why="TEST", now=WS)["ok"]
    return p


@pytest.mark.parametrize("source,resident,exits", [
    (BSTOP.SOURCE_SIGTERM, "YES", True),
    (BSTOP.SOURCE_SIGTERM, "", True),
    (BSTOP.SOURCE_FILE, "YES", False),
    (BSTOP.SOURCE_FILE, "", True)])
def test_between_windows_the_lane_is_durably_disarmed(
        tmp_path, monkeypatch, source, resident, exits):
    on(monkeypatch)
    monkeypatch.setenv(RUN.RESIDENT_WHEN_DISARMED_ENV, resident)
    rig = TR.Rig(tmp_path, monkeypatch, fill_at=dict(FILL),
                 book=stop_at(20.0, source))
    rig.session.run()
    armed_state(tmp_path, monkeypatch)
    out = []
    got = RUN.boundary_stop_step(rig.ex, lambda k, d: out.append((k, d)),
                                 now=WS + dt.timedelta(minutes=5))
    assert got["state_before"] == PMODE.ARMED
    assert got["state_after"] == PMODE.MONITOR and got["disarmed"] is True
    assert got["own_live_orders_after"] == 0 and got["clean"] is True
    assert got["exit"] is exits and got["can_submit"] is False
    assert out[0][0] == "L5_BTC5M_BOUNDARY_STOP"
    assert PMODE.read_state()["state"] == PMODE.MONITOR
    assert PMODE.read_state()["detail"]["why"] == "BOUNDARY_STOP:%s" % source


@pytest.mark.parametrize("latch", [PMODE.HALTED, PMODE.STOPPED])
def test_a_latch_is_never_downgraded_by_a_stop(tmp_path, monkeypatch, latch):
    on(monkeypatch)
    monkeypatch.setenv(RUN.RESIDENT_WHEN_DISARMED_ENV, "YES")
    rig = TR.Rig(tmp_path, monkeypatch)
    armed_state(tmp_path, monkeypatch, latch)
    BSTOP.request(BSTOP.SOURCE_FILE)
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS)
    assert got["disarm_written"] is None
    assert PMODE.read_state()["state"] == latch
    assert PMODE.read_state()["detail"]["why"] == "TEST"


def test_an_unreadable_state_exits_rather_than_staying_resident(
        tmp_path, monkeypatch):
    on(monkeypatch)
    monkeypatch.setenv(RUN.RESIDENT_WHEN_DISARMED_ENV, "YES")
    rig = TR.Rig(tmp_path, monkeypatch)
    p = armed_state(tmp_path, monkeypatch)
    p.write_text("{not json")
    BSTOP.request(BSTOP.SOURCE_FILE)
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS)
    assert got["disarmed"] is False and got["exit"] is True


def test_a_leftover_working_order_is_cancelled_by_exact_id(
        tmp_path, monkeypatch):
    on(monkeypatch)
    rig = TR.Rig(tmp_path, monkeypatch)
    hold = {}

    def book(t):
        if t >= 20.0 and not hold:
            hold["live"] = dict(rig.ex.live_orders())
            raise KeyboardInterrupt                 # the session dies here
        return dict(QUOTE)
    rig.book = book
    with pytest.raises(KeyboardInterrupt):
        rig.session.run()
    assert hold["live"] and rig.ex.live_orders()
    BSTOP.request(BSTOP.SOURCE_SIGTERM)
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None,
                                 now=WS + dt.timedelta(seconds=30))
    assert got["own_live_orders_before"] >= 1
    assert got["own_live_orders_after"] == 0 and got["clean"] is True
    owned = {r["venue_order_id"] for r in rig.ex.orders().values()}
    assert rig.venue.cancelled and \
        {oid for oid, _m in rig.venue.cancelled} <= owned


# ------------------------------------------------------------- stop file
def test_the_stop_file_is_a_request_and_is_one_way(tmp_path, monkeypatch):
    on(monkeypatch)
    f = tmp_path / "STOP_AFTER_WINDOW"
    monkeypatch.setenv(BSTOP.STOP_FILE_ENV, str(f))
    assert BSTOP.requested() is None
    f.write_text("anything; content is never read")
    assert BSTOP.requested()["source"] == BSTOP.SOURCE_FILE
    f.unlink()                       # removing it does not resume THIS process
    assert BSTOP.requested()["source"] == BSTOP.SOURCE_FILE


def test_a_stop_path_that_cannot_be_examined_is_a_request(
        tmp_path, monkeypatch):
    on(monkeypatch)
    blocker = tmp_path / "plain_file"
    blocker.write_text("")
    monkeypatch.setenv(BSTOP.STOP_FILE_ENV, str(blocker / "STOP"))
    assert BSTOP.requested()["source"] == BSTOP.SOURCE_FILE_UNREADABLE


def test_a_stop_file_present_before_the_window_opens_nothing(
        tmp_path, monkeypatch):
    on(monkeypatch)
    f = tmp_path / "STOP"
    f.write_text("")
    monkeypatch.setenv(BSTOP.STOP_FILE_ENV, str(f))
    rig = TR.Rig(tmp_path, monkeypatch)
    rep = rig.session.run()
    assert rep["started"] is False and rep["reason"] == BSTOP.REASON
    assert rig.venue.sent == [] and rig.venue.armed is False


# --------------------------------------------------------------- SIGTERM
@pytest.fixture
def sigterm(monkeypatch):
    old = signal.getsignal(signal.SIGTERM)
    on(monkeypatch)
    assert BSTOP.install()["installed"] is True
    yield
    signal.signal(signal.SIGTERM, old)


def test_sigterm_inside_a_window_only_sets_the_flag(sigterm):
    BSTOP.set_active(True)
    os.kill(os.getpid(), signal.SIGTERM)
    assert BSTOP.requested()["source"] == BSTOP.SOURCE_SIGTERM
    os.kill(os.getpid(), signal.SIGTERM)            # a second one: the same
    assert BSTOP.active() is True


def test_sigterm_outside_a_window_exits_zero(sigterm):
    BSTOP.set_active(False)
    with pytest.raises(SystemExit) as e:
        os.kill(os.getpid(), signal.SIGTERM)
        for _ in range(1000):                       # let the handler run
            pass
    assert e.value.code == 0
    assert BSTOP.requested()["source"] == BSTOP.SOURCE_SIGTERM


def test_a_real_sigterm_mid_window_finishes_the_window_then_stops(
        tmp_path, monkeypatch, sigterm):
    BSTOP.set_active(True)
    fired = []

    def book(t):
        if t >= 20.0 and not fired:
            fired.append(t)
            os.kill(os.getpid(), signal.SIGTERM)
        return dict(QUOTE)
    rig = TR.Rig(tmp_path, monkeypatch, fill_at=dict(FILL), book=book)
    rep = rig.session.run()
    assert fired and BSTOP.requested()["source"] == BSTOP.SOURCE_SIGTERM
    assert max(e["t_in_window_s"] for e in rig.kinds("L5_BTC5M_STEP")) > 200
    assert rep["close"]["clean"] is True and rig.ex.live_orders() == {}
    armed_state(tmp_path, monkeypatch)
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None,
                                 now=WS + dt.timedelta(minutes=5))
    assert got["exit"] is True and got["state_after"] == PMODE.MONITOR


def test_a_stop_can_only_reduce():
    """The module exposes no way to arm, submit or withdraw a request."""
    public = {n for n in vars(BSTOP) if not n.startswith("_")
              and callable(getattr(BSTOP, n))
              and getattr(getattr(BSTOP, n), "__module__", "") == BSTOP.__name__}
    assert public == {"enabled", "request", "requested", "set_active",
                      "active", "market_opened", "new_market_refusal",
                      "install", "drain_probe_s",
                      # reads, and "a stored stop is in force" (one-way)
                      "durable_paths", "present", "guard_hit"}


# ------------------------------------------------------------ drain probe
def test_the_drain_probe_is_off_by_default_and_bounded(monkeypatch):
    assert BSTOP.drain_probe_s({}) == 0.0
    for raw, want in (("", 0.0), ("x", 0.0), ("-5", 0.0), ("nan", 0.0),
                      ("30", 30.0), ("99999", BSTOP.DRAIN_PROBE_MAX_S)):
        assert BSTOP.drain_probe_s({BSTOP.DRAIN_PROBE_ENV: raw}) == want


def test_the_drain_probe_holds_outside_a_window_then_exits_zero(
        monkeypatch, capfd):
    on(monkeypatch)
    monkeypatch.setenv(BSTOP.DRAIN_PROBE_ENV, "12")
    clock = {"t": 1000.0}
    monkeypatch.setattr(BSTOP.time, "time", lambda: clock["t"])
    monkeypatch.setattr(BSTOP.time, "sleep",
                        lambda s: clock.__setitem__("t", clock["t"] + s))
    with pytest.raises(SystemExit) as e:
        BSTOP._on_sigterm(signal.SIGTERM, None)
    assert e.value.code == 0 and clock["t"] >= 1012.0
    out = capfd.readouterr().out.splitlines()
    assert out[0].startswith('L5_BTC5M_DRAIN_PROBE {"event": '
                             '"SIGTERM_RECEIVED"')
    assert sum("STILL_ALIVE" in ln for ln in out) == 3
    assert '"action": "EXIT_0"' in out[-1]
    assert BSTOP.requested()["source"] == BSTOP.SOURCE_SIGTERM


def test_the_drain_probe_never_runs_inside_a_window(monkeypatch, capfd):
    on(monkeypatch)
    monkeypatch.setenv(BSTOP.DRAIN_PROBE_ENV, "600")
    monkeypatch.setattr(BSTOP.time, "sleep", lambda s: pytest.fail("slept"))
    BSTOP.set_active(True)
    BSTOP._on_sigterm(signal.SIGTERM, None)
    assert capfd.readouterr().out == ""
    assert BSTOP.requested()["source"] == BSTOP.SOURCE_SIGTERM
