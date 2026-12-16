"""BTC5m stop-after-window carried by the watchdog's record: the lane's side.

Offline and deterministic. The watchdog is a scripted record behind the
REAL read path (`RUN.shared_halt` -> `HaltGate` -> `HttpHaltStore.get`), so
what is exercised is the lane's own parsing. What is proved is the sequence:
an authenticated request for THIS campaign is acknowledged durably, no new
market opens, a window already opened runs exactly as an unstopped one,
the lane reports STOPPED only on positive evidence, a restart stays stopped,
and a HALT behaves exactly as it does with no stop at all. Nothing here is
evidence about the hosting platform.
"""
from __future__ import annotations

import datetime as dt
import json
import urllib.request

import pytest

from scripts import l5_btc5m_stop_sign as SIGN
from src import l5_btc5m_boundary_stop as BSTOP
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_stop_protocol as SP
from src import l5_btc5m_stop_request as SREQ
from src import l5_halt_gate as HG
from src import l5_persistent_mode as PMODE
from tests import test_l5_btc5m_boundary_stop as TB
from tests import test_l5_btc5m_runner as TR

UTC = dt.timezone.utc
M, WS = TR.M, TR.WS
M2 = "cpc-btc-updown-5m-2026-11-11-1205z"
WS2 = WS + dt.timedelta(minutes=5)
SECRET = "lane-secret-0123456789abcdef"
CAMPAIGN = "btc5m-campaign-test-A"
URL = "http://watchdog.test"
FILL = {12.0: ("v1", "0.05")}


def real_now():
    return dt.datetime.now(UTC)


def stop_req(campaign=CAMPAIGN, secret=SECRET, nonce="nonce-0001", **kw):
    r = {"action": SP.ACTION_STOP, "campaign_id": campaign, "nonce": nonce,
         "issued_utc": (real_now() - dt.timedelta(seconds=10)).isoformat(),
         "reason": "operator stop"}
    r.update(kw)
    r["hmac"] = SP.sign(r, secret)
    return r


class Wd:
    """The watchdog's served record, scripted."""

    def __init__(self, monkeypatch):
        self.req, self.mode, self.reads = None, "ok", 0
        monkeypatch.setattr(HG.HttpHaltStore, "get",
                            lambda _s, _key: self.get())

    def get(self):
        self.reads += 1
        if self.mode == "down":
            raise HG.HaltReadUnavailable("restarting")
        if self.mode == "absent":
            return None
        if self.mode == "garbage":
            return b"{torn"
        rec = {"halt": self.mode == "halt", "t": real_now().isoformat(),
               "who": "wd"}
        if self.mode == "halt":
            rec.update(reason="UNMANAGED", evidence={"orders": ["X"]})
        elif self.req is not None:
            rec[SP.FIELD] = self.req
        return json.dumps(rec, sort_keys=True).encode()


def halt():
    return RUN.shared_halt(URL)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in (BSTOP.ENABLE_ENV, BSTOP.STOP_FILE_ENV, SREQ.SECRET_ENV,
              SREQ.RESUME_EXPECT_ENV, SREQ.RESUME_TOKEN_ENV,
              PMODE.STATE_PATH_ENV):
        monkeypatch.delenv(k, raising=False)
    BSTOP._reset_for_tests()
    SREQ._reset_for_tests()
    yield
    BSTOP._reset_for_tests()
    SREQ._reset_for_tests()


@pytest.fixture
def lane(tmp_path, monkeypatch):
    """Switch ON, secret and campaign id set, durable path configured."""
    monkeypatch.setenv(BSTOP.ENABLE_ENV, "ON")
    monkeypatch.setenv(SREQ.SECRET_ENV, SECRET)
    log = []
    SREQ.configure(str(tmp_path / SREQ.STATE_FILE),
                   lambda k, d: log.append((k, d)))
    wd = Wd(monkeypatch)
    return wd, log


def rig_for(tmp_path, monkeypatch, sub="r", **kw):
    """The runner's rig, reading the halt through the real path. The rig
    arms its own environment, so the campaign id is set after it."""
    rig = TR.Rig(tmp_path / sub, monkeypatch, halt=halt, **kw)
    monkeypatch.setenv(SREQ.CAMPAIGN_ENV, CAMPAIGN)
    return rig


def arrives_at(wd, t_at, req=None, also=None):
    def book(t):
        if t >= t_at and wd.req is None:
            wd.req = req or stop_req()
            if also:
                also()
        return dict(TB.QUOTE)
    return book


def kinds(log, kind):
    return [d for k, d in log if k == kind]


def durable(tmp_path):
    p = tmp_path / SREQ.STATE_FILE
    return json.loads(p.read_text()) if p.exists() else None


def restart(tmp_path, log):
    """A new process: every in-memory flag is gone, the volume is not."""
    BSTOP._reset_for_tests()
    SREQ._reset_for_tests()
    SREQ.configure(str(tmp_path / SREQ.STATE_FILE),
                   lambda k, d: log.append((k, d)))


# --------------------------------------------------------- pinned vector
def test_the_protocol_vector_is_pinned():
    """The SAME assertion is in the watchdog's suite."""
    r = {"action": "STOP_AFTER_WINDOW", "campaign_id": "camp-1",
         "nonce": "n-00000001", "issued_utc": "2026-12-16T19:00:00+00:00",
         "reason": "why"}
    assert SP.canonical(r) == (
        b'{"action":"STOP_AFTER_WINDOW","campaign_id":"camp-1",'
        b'"issued_utc":"2026-12-16T19:00:00+00:00","nonce":"n-00000001",'
        b'"reason":"why"}')
    assert SP.digest(r) == (
        "f90a22003e42e4a801e2d63597fca46dd4044a47f461d7cf3d7bda69ad4cdeef")
    assert SP.sign(r, "0123456789abcdef") == (
        "9001e62706e4147e4eee866def47744b703d6f33291af6fe308733257a90cfe3")
    assert SP.resume_token(SP.digest(r), "camp-2", "0123456789abcdef") == (
        "7282c471b9a11ebc090a96273fd0708e248efcc582a339524980773ec915c663")


# ------------------------------------------------------------ switch unset
def test_switch_unset_a_published_request_changes_nothing(
        tmp_path, monkeypatch):
    base = TR.Rig(tmp_path / "a", monkeypatch, fill_at=dict(FILL))
    base_rep = base.session.run()
    monkeypatch.setenv(SREQ.SECRET_ENV, SECRET)
    log = []
    SREQ.configure(str(tmp_path / SREQ.STATE_FILE),
                   lambda k, d: log.append((k, d)))
    wd = Wd(monkeypatch)
    wd.req = stop_req()
    rig = rig_for(tmp_path, monkeypatch, "b", fill_at=dict(FILL))
    rep = rig.session.run()
    assert wd.reads > 10                       # the record WAS being read
    assert rig.venue.sent and TB.sent_shape(rig) == TB.sent_shape(base)
    assert rep["fills_qty"] == base_rep["fills_qty"]
    assert [e["t_in_window_s"] for e in rig.kinds("L5_BTC5M_STEP")] == \
        [e["t_in_window_s"] for e in base.kinds("L5_BTC5M_STEP")]
    assert log == [] and durable(tmp_path) is None
    assert BSTOP.requested() is None
    assert SREQ.boot() == {"enabled": False, "stop_in_force": False}
    assert halt() == {"ok": True, "reason": None}


def test_the_halt_answer_is_identical_with_and_without_a_request(lane):
    wd, _log = lane
    plain = halt()
    wd.req = stop_req(campaign="someone-else")
    assert halt() == plain == {"ok": True, "reason": None}
    for mode, why in (("halt", "HALT:halt_asserted"),
                      ("down", "HALT:halt_state_unavailable"),
                      ("absent", "HALT:halt_state_unavailable"),
                      ("garbage", "HALT:halt_state_unavailable")):
        wd.mode = mode
        assert halt() == {"ok": False, "reason": why}


# ---------------------------------------- immediately before a window opens
def test_a_request_just_before_the_open_opens_nothing(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig = rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    assert halt()["ok"] is True            # the loop's own between-window read
    ack = kinds(log, "L5_BTC5M_STOP_ACK")
    assert len(ack) == 1 and ack[0]["digest"] == SP.digest(wd.req)
    assert ack[0]["durable_written"] is True and ack[0]["in_window"] is False
    assert SECRET not in json.dumps(log) and wd.req["hmac"] not in \
        json.dumps(log)
    rep = rig.session.run()
    assert rep["started"] is False and rep["reason"] == BSTOP.REASON
    assert rep["phase"] == "BEFORE_WAIT"
    assert rig.venue.sent == [] and rig.venue.armed is False
    assert durable(tmp_path)["state"] == SREQ.STOP_REQUESTED
    TB.armed_state(tmp_path, monkeypatch)
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS, halt=halt)
    assert got["stop_state"] == SREQ.STOPPED_CLEAN and not got["latched"]
    assert PMODE.read_state()["state"] == PMODE.MONITOR
    d = durable(tmp_path)
    assert d["state"] == SREQ.STOPPED_CLEAN
    assert [h["state"] for h in d["history"]] == [
        SREQ.STOP_REQUESTED, SREQ.STOPPING_AFTER_WINDOW, SREQ.STOPPED_CLEAN]
    assert "hmac" not in json.dumps(d) and SECRET not in json.dumps(d)


def test_a_request_seen_only_by_the_window_itself_still_opens_nothing(
        tmp_path, monkeypatch, lane):
    """No between-window read happened: the request is first seen by the
    session's own halt read. Whichever read that is, no order is sent."""
    wd, log = lane
    rig = rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    rep = rig.session.run()
    assert rig.venue.sent == [] and rig.ex.orders() == {}
    assert kinds(log, "L5_BTC5M_STOP_ACK")
    assert rig.venue.armed is False
    assert rep.get("started") is False or rep.get("submitted") in (0, None)


# ----------------------------------------------------------- during opening
def test_a_request_while_only_unfilled_quotes_rest_opens_no_exposure(
        tmp_path, monkeypatch, lane):
    """Opening, one leg PLACED and nothing filled. The stop does not touch
    the resting order: the lane keeps working it under its own rules. Once
    the lane's own requote has withdrawn it, the window holds nothing, so
    there is nothing to finish -- no further order is sent and the window
    closes flat. A stop never becomes the reason a position is opened."""
    wd, log = lane
    seen = {}
    rig = rig_for(tmp_path, monkeypatch)
    rig.book = arrives_at(wd, 6.0, also=lambda: seen.update(
        live=dict(rig.ex.live_orders()), sent=len(rig.venue.sent),
        cancelled=len(rig.venue.cancelled)))
    BSTOP.set_active(True)
    rep = rig.session.run()
    assert seen["live"] and seen["sent"] >= 1, "a leg was resting"
    ack = kinds(log, "L5_BTC5M_STOP_ACK")
    assert len(ack) == 1 and ack[0]["in_window"] is True
    assert len(rig.venue.sent) == seen["sent"], "nothing sent after the stop"
    stopped = rig.kinds("L5_BTC5M_BOUNDARY_STOP")
    assert [e["phase"] for e in stopped] == ["WINDOW_NOT_OPENED"]
    # the resting leg outlived the acknowledgement: it was withdrawn later,
    # by exact id, and re-read terminal
    t_ack = min(e["t_in_window_s"] for e in rig.kinds("L5_BTC5M_STEP")
                if e["t_in_window_s"] >= 6.0)
    assert stopped[0]["t_in_window_s"] > t_ack
    owned = {r["venue_order_id"] for r in rig.ex.orders().values()}
    assert {oid for oid, _m in rig.venue.cancelled} <= owned
    assert rep["close"]["clean"] is True and rig.ex.live_orders() == {}
    assert all(float(r.get("filled_qty") or 0) == 0
               for r in rig.ex.orders().values())
    BSTOP.set_active(False)
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS2, halt=halt)
    assert got["stop_state"] == SREQ.STOPPED_CLEAN
    assert got["reconciliation"]["pending_settlement"] == []


@pytest.mark.parametrize("t_req,fill", [
    (16.0, dict(FILL)),                # opening: one leg filled
    (120.0, dict(FILL)),               # accumulation under way
])
def test_a_request_inside_an_opened_window_finishes_it_unchanged(
        tmp_path, monkeypatch, lane, t_req, fill):
    wd, log = lane
    base = rig_for(tmp_path, monkeypatch, "a", fill_at=dict(fill))
    base_rep = base.session.run()
    assert kinds(log, "L5_BTC5M_STOP_ACK") == []
    seen = {}
    rig = rig_for(tmp_path, monkeypatch, "b", fill_at=dict(fill))
    rig.book = arrives_at(wd, t_req, also=lambda: seen.update(
        live=len(rig.ex.live_orders()),
        filled=sum(1 for r in rig.ex.orders().values()
                   if float(r.get("filled_qty") or 0) > 0)))
    BSTOP.set_active(True)                 # as main does around a window
    rep = rig.session.run()
    assert seen["filled"] >= 1, "the window held a filled leg"
    ack = kinds(log, "L5_BTC5M_STOP_ACK")
    assert len(ack) == 1 and ack[0]["in_window"] is True
    # identical orders, identical steps, identical cutoffs, identical close
    assert rig.venue.sent and TB.sent_shape(rig) == TB.sent_shape(base)
    steps = [e["t_in_window_s"] for e in rig.kinds("L5_BTC5M_STEP")]
    assert steps == [e["t_in_window_s"] for e in base.kinds("L5_BTC5M_STEP")]
    assert max(steps) > 200
    assert max(steps) < RUN.WINDOW_S - RUN.CANCEL_LEAD_S
    assert rep["fills_qty"] == base_rep["fills_qty"]
    assert rep["settlement"] == base_rep["settlement"]
    assert rep["close"]["clean"] is True and rig.ex.live_orders() == {}
    owned = {r["venue_order_id"] for r in rig.ex.orders().values()}
    assert {oid for oid, _m in rig.venue.cancelled} <= owned
    assert not rig.kinds("L5_BTC5M_BOUNDARY_STOP")
    assert durable(tmp_path)["state"] == SREQ.STOPPING_AFTER_WINDOW
    assert SREQ.status()["state"] == SREQ.STOPPING_AFTER_WINDOW
    # the next market is not opened: session layer and the executor's gate
    BSTOP.set_active(False)
    n = len(rig.venue.sent)
    rep2 = TB.next_session(rig, tmp_path / "b", M2, WS2).run()
    assert rep2["started"] is False and rep2["reason"] == BSTOP.REASON
    monkeypatch.setenv(X.MARKET_ENV, M2)
    monkeypatch.setenv(X.NOT_AFTER_ENV, "2026-11-11T12:10:00Z")
    rig.venue.armed = True
    assert rig.ex.arming_refusal(M2, WS2 + dt.timedelta(seconds=5)) \
        == BSTOP.REASON
    rig.venue.armed = False
    assert len(rig.venue.sent) == n
    # between windows: disarmed, cancellation confirmed, inventory reported
    TB.armed_state(tmp_path, monkeypatch)
    out = []
    got = RUN.boundary_stop_step(rig.ex, lambda k, d: out.append((k, d)),
                                 now=WS2, halt=halt)
    assert got["stop_state"] == SREQ.STOPPED_CLEAN
    assert got["unclean_reasons"] == [] and got["latched"] is False
    assert got["state_after"] == PMODE.MONITOR
    assert got["own_live_orders_after"] == 0
    assert got["reconciliation"]["readable"] is True
    assert got["reconciliation"]["non_terminal_orders"] == 0
    d = durable(tmp_path)
    assert d["state"] == SREQ.STOPPED_CLEAN
    assert d["final"]["own_live_orders_after"] == 0
    assert d["final"]["pending_settlement"] == \
        got["reconciliation"]["pending_settlement"]


# ------------------------------------------- during cancellation at the end
def test_a_request_during_the_window_end_cancellation(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    base = rig_for(tmp_path, monkeypatch, "a", fill_at=dict(FILL))
    base.session.run()
    rig = rig_for(tmp_path, monkeypatch, "b", fill_at=dict(FILL))
    cancel = rig.venue.cancel

    def cancelling(oid, market_slug=None):
        if rig.clock() - WS.timestamp() > 200 and wd.req is None:
            wd.req = stop_req()            # lands while the close cancels
        return cancel(oid, market_slug)
    rig.venue.cancel = cancelling
    BSTOP.set_active(True)
    rep = rig.session.run()
    assert wd.req is not None
    assert TB.sent_shape(rig) == TB.sent_shape(base)
    assert rep["close"]["clean"] is True and rig.ex.live_orders() == {}
    assert sorted(o for o, _ in rig.venue.cancelled) == \
        sorted(o for o, _ in base.venue.cancelled)
    # the loop's next read acknowledges it; the next market is not opened
    BSTOP.set_active(False)
    halt()
    assert len(kinds(log, "L5_BTC5M_STOP_ACK")) == 1
    rep2 = TB.next_session(rig, tmp_path / "b", M2, WS2).run()
    assert rep2["started"] is False and rep2["reason"] == BSTOP.REASON
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS2, halt=halt)
    assert got["stop_state"] == SREQ.STOPPED_CLEAN


# ----------------------------------------------------- across a restart
def crash_mid_window(tmp_path, monkeypatch, wd, t_req=10.0, t_die=20.0):
    rig = rig_for(tmp_path, monkeypatch)
    arrive = arrives_at(wd, t_req)

    def book(t):
        if t >= t_die:
            raise KeyboardInterrupt        # the process dies here
        return arrive(t)
    rig.book = book
    BSTOP.set_active(True)
    with pytest.raises(KeyboardInterrupt):
        rig.session.run()
    return rig


def test_a_lane_restart_mid_window_keeps_an_acknowledged_stop(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig = crash_mid_window(tmp_path, monkeypatch, wd)
    assert rig.ex.live_orders(), "it died with orders working"
    dig = SP.digest(wd.req)
    assert durable(tmp_path)["digest"] == dig
    # the new process: the watchdog variable has been REMOVED meanwhile
    restart(tmp_path, log)
    wd.req = None
    assert BSTOP.requested() is None
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] is True and b["digest"] == dig
    assert b["resume"] == "RESUME_NOT_REQUESTED"
    assert BSTOP.requested()["source"] == SREQ.SOURCE_DURABLE
    n = len(rig.venue.sent)
    rep2 = TB.next_session(rig, tmp_path / "r", M2, WS2).run()
    assert rep2["started"] is False and rep2["reason"] == BSTOP.REASON
    assert len(rig.venue.sent) == n
    # ... and neither does an unreadable watchdog change that
    wd.mode = "down"
    assert halt()["ok"] is False and SREQ.in_force()
    wd.mode = "ok"
    # the leftover orders are cancelled by exact id and re-read
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None,
                                 now=WS + dt.timedelta(seconds=40), halt=halt)
    assert got["own_live_orders_before"] >= 1
    assert got["own_live_orders_after"] == 0
    assert got["stop_state"] == SREQ.STOPPED_CLEAN
    owned = {r["venue_order_id"] for r in rig.ex.orders().values()}
    assert {oid for oid, _m in rig.venue.cancelled} <= owned
    # every later boot is still stopped, whatever the watchdog publishes
    for _ in range(2):
        restart(tmp_path, log)
        assert SREQ.boot(lane_latched=False)["stop_in_force"] is True
        assert SREQ.status()["state"] == SREQ.STOPPED_CLEAN


def test_a_restart_that_cannot_confirm_cancellation_stops_unclean_and_latches(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig = crash_mid_window(tmp_path, monkeypatch, wd)
    restart(tmp_path, log)
    assert SREQ.boot(lane_latched=False)["stop_in_force"] is True
    TB.armed_state(tmp_path, monkeypatch)
    rig.ex.transport = None                # a disarmed boot holds no transport
    out = []
    got = RUN.boundary_stop_step(rig.ex, lambda k, d: out.append((k, d)),
                                 now=WS + dt.timedelta(seconds=40), halt=halt)
    assert got["own_live_orders_after"] >= 1
    assert got["stop_state"] == SREQ.STOPPED_UNCLEAN
    assert got["unclean_reasons"][0].startswith(
        "OWN_ORDERS_NOT_CONFIRMED_CANCELLED")
    assert got["latched"] is True
    assert PMODE.read_state()["state"] in PMODE.LATCHED
    assert "L5_BTC5M_PERSISTENT_HALTED" in [k for k, _d in out]
    d = durable(tmp_path)
    assert d["state"] == SREQ.STOPPED_UNCLEAN and d["final"]["reasons"]


def test_a_restart_with_a_pending_unacknowledged_request(
        tmp_path, monkeypatch, lane):
    """The lane restarted before it ever read the request; the watchdog
    still publishes it. The first read acknowledges it."""
    wd, log = lane
    rig = rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    assert SREQ.boot(lane_latched=False)["stop_in_force"] is False
    assert halt()["ok"] is True
    assert len(kinds(log, "L5_BTC5M_STOP_ACK")) == 1
    assert rig.session.run()["started"] is False and rig.venue.sent == []


def test_an_unreadable_durable_record_is_a_stop(tmp_path, monkeypatch, lane):
    _wd, log = lane
    (tmp_path / SREQ.STATE_FILE).write_text("{torn")
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] is True
    assert b["reason"] == "STOP_RECORD_UNREADABLE"
    assert BSTOP.requested()["source"] == SREQ.SOURCE_DURABLE_UNREADABLE
    rig = rig_for(tmp_path, monkeypatch)
    assert rig.session.run()["started"] is False and rig.venue.sent == []


def test_a_failed_durable_write_still_stops_this_process(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    SREQ.configure(str(tmp_path / "no" / "such" / "\0bad"),
                   lambda k, d: log.append((k, d)))
    rig = rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    halt()
    ack = kinds(log, "L5_BTC5M_STOP_ACK")
    assert len(ack) == 1 and ack[0]["durable_written"] is False
    assert rig.session.run()["started"] is False and rig.venue.sent == []


# ----------------------------------------- requests that must be ignored
@pytest.mark.parametrize("make,reason", [
    (lambda: stop_req(campaign="btc5m-campaign-OTHER"),
     "STOP_REQUEST_WRONG_CAMPAIGN"),
    (lambda: dict(stop_req(), hmac="0" * 64),
     "STOP_REQUEST_BAD_AUTHENTICATOR"),
    (lambda: stop_req(secret="some-other-secret-0123456"),
     "STOP_REQUEST_BAD_AUTHENTICATOR"),
    (lambda: dict(stop_req(), reason="edited after signing"),
     "STOP_REQUEST_BAD_AUTHENTICATOR"),
    (lambda: dict(stop_req(), campaign_id="btc5m-campaign-OTHER"),
     "STOP_REQUEST_BAD_AUTHENTICATOR"),
    (lambda: stop_req(action="RESUME_AFTER_STOP"),
     "STOP_REQUEST_WRONG_ACTION"),
    (lambda: stop_req(action="ARM"), "STOP_REQUEST_WRONG_ACTION"),
    (lambda: dict(stop_req(), arm="YES"), "STOP_REQUEST_UNKNOWN_FIELD"),
    (lambda: "STOP", "STOP_REQUEST_MALFORMED"),
    (lambda: {"halt": True}, "STOP_REQUEST_UNKNOWN_FIELD"),
    (lambda: stop_req(issued_utc=(real_now() + dt.timedelta(
        hours=2)).isoformat()), "STOP_REQUEST_ISSUED_IN_FUTURE"),
])
def test_a_request_that_fails_a_check_is_reported_and_ignored(
        tmp_path, monkeypatch, lane, make, reason):
    wd, log = lane
    base = rig_for(tmp_path, monkeypatch, "a", fill_at=dict(FILL))
    base.session.run()
    wd.req = make()
    rig = rig_for(tmp_path, monkeypatch, "b", fill_at=dict(FILL))
    rep = rig.session.run()
    assert rep.get("started") is not False
    assert rig.venue.sent and TB.sent_shape(rig) == TB.sent_shape(base)
    assert BSTOP.requested() is None and not SREQ.in_force()
    assert durable(tmp_path) is None
    assert kinds(log, "L5_BTC5M_STOP_ACK") == []
    ign = kinds(log, "L5_BTC5M_STOP_REQUEST_IGNORED")
    assert ign and {d["reason"] for d in ign} == {reason}
    if reason != "STOP_REQUEST_ISSUED_IN_FUTURE":
        assert len(ign) == 1, "reported once, not once a step"
    assert SREQ.status()["state"] == SREQ.NONE
    assert RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS2,
                                  halt=halt) is None


def test_without_a_secret_or_a_campaign_id_nothing_authenticates(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig = rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    monkeypatch.delenv(SREQ.CAMPAIGN_ENV)
    halt()
    monkeypatch.setenv(SREQ.CAMPAIGN_ENV, CAMPAIGN)
    monkeypatch.setenv(SREQ.SECRET_ENV, "short")
    wd.req = stop_req(nonce="nonce-0002")
    halt()
    assert [d["reason"] for d in kinds(log, "L5_BTC5M_STOP_REQUEST_IGNORED")] \
        == ["LANE_CAMPAIGN_ID_UNSET", "STOP_SECRET_UNSET"]
    assert BSTOP.requested() is None
    assert rig.session.run().get("started") is not False and rig.venue.sent


def test_an_unreadable_or_restarting_watchdog_is_not_a_stop(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig = rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    for mode in ("down", "absent", "garbage", "halt"):
        wd.mode = mode
        assert halt()["ok"] is False
    assert log == [] and BSTOP.requested() is None
    assert durable(tmp_path) is None
    assert RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS,
                                  halt=halt) is None


# ------------------------------------------------------------ halt wins
def test_a_halt_during_a_pending_stop_behaves_as_with_no_stop(
        tmp_path, monkeypatch, lane):
    wd, log = lane

    def halts_at(t_halt, inner=None):
        def book(t):
            if t >= t_halt:
                wd.mode = "halt"
            return inner(t) if inner else dict(TB.QUOTE)
        return book
    base = rig_for(tmp_path, monkeypatch, "a", fill_at=dict(FILL))
    base.book = halts_at(60.0)
    base_rep = base.session.run()
    assert base.kinds("L5_BTC5M_BLOCKED")
    wd.mode = "ok"
    rig = rig_for(tmp_path, monkeypatch, "b", fill_at=dict(FILL))
    rig.book = halts_at(60.0, arrives_at(wd, 20.0))
    BSTOP.set_active(True)
    rep = rig.session.run()
    assert len(kinds(log, "L5_BTC5M_STOP_ACK")) == 1
    assert TB.sent_shape(rig) == TB.sent_shape(base)
    assert [e["utc"] for e in rig.kinds("L5_BTC5M_BLOCKED")] == \
        [e["utc"] for e in base.kinds("L5_BTC5M_BLOCKED")]
    assert {e["reason"] for e in rig.kinds("L5_BTC5M_BLOCKED")} == \
        {"SHARED_HALT:HALT:halt_asserted"}
    assert sorted(o for o, _ in rig.venue.cancelled) == \
        sorted(o for o, _ in base.venue.cancelled)
    assert rep["fills_qty"] == base_rep["fills_qty"]
    # between windows the HALT is latched exactly as the trading loop does
    BSTOP.set_active(False)
    TB.armed_state(tmp_path, monkeypatch)
    out = []
    got = RUN.boundary_stop_step(rig.ex, lambda k, d: out.append((k, d)),
                                 now=WS2, halt=halt)
    assert got["latched"] is True and got["exit"] is True
    assert got["stop_state"] == SREQ.STOPPED_UNCLEAN
    st = PMODE.read_state()
    assert st["state"] in PMODE.LATCHED and st["state"] != PMODE.MONITOR
    halted = [d for k, d in out if k == "L5_BTC5M_PERSISTENT_HALTED"]
    assert halted and halted[0]["source"] == "WATCHDOG"
    assert halted[0]["reason"] == "HALT:halt_asserted"
    assert durable(tmp_path)["final"]["reasons"] == ["HALT:HALT:halt_asserted"]


@pytest.mark.parametrize("latch", [PMODE.HALTED, PMODE.STOPPED])
def test_an_existing_latch_is_untouched_and_the_stop_is_unclean(
        tmp_path, monkeypatch, lane, latch):
    wd, _log = lane
    rig = rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    halt()
    p = TB.armed_state(tmp_path, monkeypatch, latch)
    before = p.read_bytes()
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS, halt=halt)
    assert p.read_bytes() == before, "the latch record is byte-identical"
    assert got["stop_state"] == SREQ.STOPPED_UNCLEAN and got["latched"]
    assert "LANE_LATCHED:%s" % latch in got["unclean_reasons"]


def test_an_unconfirmed_cancel_is_unclean_and_takes_the_halt_path(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig = crash_mid_window(tmp_path, monkeypatch, wd)
    BSTOP.set_active(False)
    TB.armed_state(tmp_path, monkeypatch)

    def refuse(oid, market_slug=None):
        raise RuntimeError("venue refused the cancel")
    rig.venue.cancel = refuse
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None,
                                 now=WS + dt.timedelta(seconds=40), halt=halt)
    assert got["stop_state"] == SREQ.STOPPED_UNCLEAN and got["latched"]
    assert PMODE.read_state()["state"] in PMODE.LATCHED
    assert SREQ.status()["state"] == SREQ.STOPPED_UNCLEAN


# ---------------------------------------------------------------- resume
def stopped_clean(tmp_path, monkeypatch, wd):
    rig = rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    halt()
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS, halt=halt)
    assert got["stop_state"] == SREQ.STOPPED_CLEAN
    return rig, SP.digest(wd.req)


NEW = "btc5m-campaign-test-B"


def resume_env(monkeypatch, digest, campaign=NEW, token_campaign=None,
               secret=SECRET):
    monkeypatch.setenv(SREQ.CAMPAIGN_ENV, campaign)
    monkeypatch.setenv(SREQ.RESUME_EXPECT_ENV, digest)
    monkeypatch.setenv(SREQ.RESUME_TOKEN_ENV, SP.resume_token(
        digest, token_campaign or campaign, secret))


def test_resume_needs_the_token_for_this_stop_and_a_new_campaign(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    _rig, dig = stopped_clean(tmp_path, monkeypatch, wd)
    cases = [
        (lambda: None, "RESUME_NOT_REQUESTED"),
        (lambda: resume_env(monkeypatch, "0" * 64), "RESUME_EXPECT_MISMATCH"),
        (lambda: resume_env(monkeypatch, dig, campaign=CAMPAIGN),
         "RESUME_REQUIRES_NEW_CAMPAIGN_ID"),
        (lambda: resume_env(monkeypatch, dig, token_campaign="camp-C"),
         "RESUME_TOKEN_INVALID"),
        (lambda: resume_env(monkeypatch, dig, secret="another-secret-012345"),
         "RESUME_TOKEN_INVALID"),
        (lambda: monkeypatch.setenv(SREQ.RESUME_TOKEN_ENV, wd.req["hmac"]),
         "RESUME_TOKEN_INVALID"),          # a stop MAC is not a resume token
    ]
    for setup, why in cases:
        restart(tmp_path, log)
        setup()
        b = SREQ.boot(lane_latched=False)
        assert (b["stop_in_force"], b["resume"]) == (True, why), why
        assert BSTOP.requested() is not None
    restart(tmp_path, log)
    resume_env(monkeypatch, dig)
    for latched in (True, None):           # latched, or could not be read
        b = SREQ.boot(lane_latched=latched)
        assert b["resume"] == "RESUME_REFUSED_LANE_LATCHED_OR_UNREADABLE"
        assert b["stop_in_force"] is True
        restart(tmp_path, log)
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] is False and b["state"] == SREQ.RESUMED
    assert BSTOP.requested() is None
    res = kinds(log, "L5_BTC5M_STOP_RESUMED")
    assert len(res) == 1 and res[0]["digest"] == dig
    assert res[0]["new_campaign_id"] == NEW
    d = durable(tmp_path)
    assert d["state"] == SREQ.RESUMED and d["spent_digests"] == [dig]
    # the old request is still published: it does not stop the new campaign
    restart(tmp_path, log)
    assert SREQ.boot(lane_latched=False)["stop_in_force"] is False
    assert halt()["ok"] is True and BSTOP.requested() is None
    assert kinds(log, "L5_BTC5M_STOP_REQUEST_IGNORED")[-1]["reason"] == \
        "STOP_REQUEST_WRONG_CAMPAIGN"
    # and even under the old campaign id its digest is spent (replay)
    restart(tmp_path, log)
    monkeypatch.setenv(SREQ.CAMPAIGN_ENV, CAMPAIGN)
    SREQ.boot(lane_latched=False)
    halt()
    assert kinds(log, "L5_BTC5M_STOP_REQUEST_IGNORED")[-1]["reason"] == \
        "STOP_REQUEST_REPLAYED"
    assert BSTOP.requested() is None
    # a NEW request for the new campaign stops it, and keeps the spent list
    restart(tmp_path, log)
    monkeypatch.setenv(SREQ.CAMPAIGN_ENV, NEW)
    SREQ.boot(lane_latched=False)
    wd.req = stop_req(campaign=NEW, nonce="nonce-0003")
    halt()
    assert BSTOP.requested() is not None
    assert durable(tmp_path)["spent_digests"] == [dig]
    # the old resume variables, still set, do not lift the new stop
    restart(tmp_path, log)
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] is True


def test_resume_is_refused_until_the_stop_has_finished(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig_for(tmp_path, monkeypatch)
    wd.req = stop_req()
    halt()                                  # acknowledged, not finished
    restart(tmp_path, log)
    resume_env(monkeypatch, SP.digest(wd.req))
    b = SREQ.boot(lane_latched=False)
    assert b["resume"] == "RESUME_REFUSED_STOP_NOT_FINISHED"
    assert b["stop_in_force"] is True


def test_a_replayed_digest_is_refused_by_the_pure_judge(monkeypatch):
    monkeypatch.setenv(SREQ.SECRET_ENV, SECRET)
    monkeypatch.setenv(SREQ.CAMPAIGN_ENV, CAMPAIGN)
    r = stop_req()
    assert SREQ.evaluate(r)["act"] is True
    v = SREQ.evaluate(r, spent=[SP.digest(r)])
    assert (v["act"], v["reason"]) == (False, "STOP_REQUEST_REPLAYED")


# --------------------------------------------------------------- /status
def get_status(ex):
    httpd = RUN.serve_fills(ex, 0)
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/status"
                                    % httpd.server_address[1],
                                    timeout=5) as r:
            return json.loads(r.read())
    finally:
        httpd.shutdown()


def test_status_shows_the_acknowledged_digest_and_the_state(
        tmp_path, monkeypatch, lane):
    wd, _log = lane
    rig = rig_for(tmp_path, monkeypatch)
    assert get_status(rig.ex)["boundary_stop"]["state"] == SREQ.NONE
    wd.req = stop_req()
    halt()
    s = get_status(rig.ex)["boundary_stop"]
    assert s["requested"] is True and s["state"] == SREQ.STOP_REQUESTED
    assert s["acknowledged_digest"] == SP.digest(wd.req)
    assert s["campaign_id"] == CAMPAIGN and s["durable_written"] is True
    RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS, halt=halt)
    doc = get_status(rig.ex)
    assert doc["boundary_stop"]["state"] == SREQ.STOPPED_CLEAN
    assert SECRET not in json.dumps(doc) and wd.req["hmac"] not in \
        json.dumps(doc)


def test_status_has_no_stop_block_when_the_switch_is_unset(
        tmp_path, monkeypatch):
    rig = TR.Rig(tmp_path, monkeypatch)
    assert "boundary_stop" not in get_status(rig.ex)


def test_a_sigterm_stop_is_tracked_but_never_made_durable(
        tmp_path, monkeypatch, lane):
    _wd, _log = lane
    rig = rig_for(tmp_path, monkeypatch)
    BSTOP.request(BSTOP.SOURCE_SIGTERM)
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS, halt=halt)
    assert got["stop_state"] == SREQ.STOPPED_CLEAN and got["exit"] is True
    assert SREQ.status()["source"] == BSTOP.SOURCE_SIGTERM
    assert durable(tmp_path) is None, "a redeploy is not a durable stop"


# ---------------------------------------------------------------- signer
def test_the_signer_round_trips_and_is_not_in_the_image(monkeypatch, capsys):
    monkeypatch.setenv(SREQ.SECRET_ENV, SECRET)
    monkeypatch.setenv(SREQ.CAMPAIGN_ENV, CAMPAIGN)
    assert SIGN.main(["stop", "--campaign-id", CAMPAIGN,
                      "--reason", "end of day"]) == 0
    out = json.loads(capsys.readouterr().out)
    req = json.loads(out["L5_WATCHDOG_BTC5M_STOP_REQUEST"])
    assert SREQ.evaluate(req)["act"] is True
    assert out["digest"] == SP.digest(req) and SECRET not in json.dumps(out)
    assert SIGN.main(["resume", "--stop-digest", out["digest"],
                      "--new-campaign-id", NEW]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["L5_BTC5M_STOP_RESUME_TOKEN"] == SP.resume_token(
        out["digest"], NEW, SECRET)
    monkeypatch.setenv(SREQ.SECRET_ENV, "short")
    assert SIGN.main(["stop", "--campaign-id", "x", "--reason", "y"]) == 2
    docker = open("deploy/l5_btc5m_live/Dockerfile").read()
    assert "l5_btc5m_stop_sign" not in "\n".join(
        ln for ln in docker.splitlines() if ln.startswith("COPY"))
    assert "COPY src/l5_btc5m_stop_request.py" in docker
    assert "COPY src/l5_btc5m_stop_protocol.py" in docker


# ------------------------------------------------- it can only reduce
def test_the_stop_request_module_can_only_reduce():
    for mod in ("src/l5_btc5m_stop_request.py",
                "src/l5_btc5m_stop_protocol.py"):
        code = open(mod).read().split('"""', 2)[2]
        for forbidden in ("write_state", "enter_armed", "clear_latch",
                          ".arm(", "submit", "urlopen", "l5_persistent_mode",
                          "l5_halt_gate", "transport"):
            assert forbidden not in code, (mod, forbidden)


def test_the_start_command_execs_python_directly():
    """PID 1 must be the interpreter, or the platform's SIGTERM stops at a
    shell. Both the image CMD and the service start command are checked."""
    docker = open("deploy/l5_btc5m_live/Dockerfile").read()
    cmd = [ln for ln in docker.splitlines() if ln.startswith(
        ("CMD", "ENTRYPOINT"))]
    assert cmd == ['CMD ["python3", "-u", "-m", "src.l5_btc5m_runner"]']
    start = json.load(open("deploy/l5_btc5m_live/railway.json"))[
        "deploy"]["startCommand"]
    assert start == "python3 -u -m src.l5_btc5m_runner"
    for shellism in ("sh -c", "bash", "&&", ";", "|", "$"):
        assert shellism not in start
