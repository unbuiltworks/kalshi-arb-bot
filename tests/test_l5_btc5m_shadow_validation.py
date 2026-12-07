"""The health-only SHADOW validation of the private order stream and of
L5_BTC5M_OWN_FILL_WAKE_REPAY, and the limits that hold whatever the step
count.

Deterministic and offline. Simulated clocks throughout: NOTHING HERE IS A
VENUE MEASUREMENT. What is proved is that the shadow run's log lines carry
what a reader needs (frame field names, close codes, sequence behaviour,
measured timings, a verdict), carry no id or credential, and that:

  * the REPAY-on / REPAY-off counterfactual is the REAL wait logic: for the
    same hint stream its step times equal the trading loop's, step for step;
  * the token bucket bounds signed reads in every rolling span, and the
    owner's submission budgets bound submissions, under a hint storm with
    REPAY on, REPAY off and every flag off -- independent of how many steps
    run or how early.
"""
from __future__ import annotations

import json
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_order_stream as OS
from src import l5_btc5m_runner as RUN
from src import l5_live_authorization as AUTH
from src import l5_pmus_transport as T
from src import pmus_private_ws as PWS
from tests.test_l5_btc5m_event_wakeup import QUIET, SIGNED, WS_T, busy
from tests.test_l5_btc5m_own_fill_repay import rig
from tests.test_l5_btc5m_own_fill_wake import OWN_PX, Rig, resting, storm
from tests.test_l5_btc5m_private_order_stream import (
    KEYISH, SECRET_ID, SClock, row, snap, upd, wait)
from tests.test_l5_pmus_transport import FakeHTTP, SLUG

STEP = RUN.STEP_S
EPS = 1e-6
ENVS = (RUN.OWN_FILL_WAKE_ENV, RUN.OWN_FILL_MAX_STEPS_ENV,
        RUN.OWN_FILL_REPAY_ENV, OS.STREAM_ENV, OS.SHADOW_ENV,
        OS.SHADOW_RECONNECT_ENV, "PMUS_RPS", "PMUS_BURST")


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    monkeypatch.setattr(OS, "ACTIVE", None)
    monkeypatch.setattr(T, "REQUEST_OBSERVER", None)
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)


class Wall:
    t = 1_796_396_700.0

    def __call__(self):
        return self.t


def shadow(reconnect_s=None, mode=OS.MODE_SHADOW):
    lines = []
    b = OS.Bridge(emit=lambda k, d: lines.append((k, dict(d))),
                  clock=SClock(), mode_=mode, wall=Wall(),
                  reconnect_s=reconnect_s)
    b.lines = lines
    return b


def connect(b, handshake=0.21):
    b.stream.note_measure("connect", s=handshake)
    b.stream.note_connected()


def kinds(b, kind):
    return [d for k, d in b.lines if k == kind]


def iso(t):
    import datetime as dt
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%f") + "000Z"


FILL = {"requestId": SECRET_ID, "subscriptionType": PWS.SUB_ORDER,
        "orderSubscriptionUpdate": {"execution": {
            "id": "exec-%s" % SECRET_ID, "type": "EXECUTION_TYPE_FILL",
            "lastShares": "0.06", "lastPx": {"value": "0.2100"},
            "order": {"id": "E49PEGF015P2", "marketSlug":
                      "cpc-btc-updown-5m-2026-12-04-1505z",
                      "state": "ORDER_STATE_FILLED", "side": "ORDER_SIDE_BUY",
                      "clientOrderId": KEYISH, "quantity": 2,
                      "leavesQuantity": 0, "cumQuantity": 2}}}}


# ======================================================================
# A. WHAT THE LOG CARRIES: SHAPES, CLOSES, SEQUENCE, VERDICT
# ======================================================================
class TestFrameShapes:

    def test_field_names_types_and_enum_words_and_nothing_else(self):
        sch = OS.frame_schema(FILL)
        f = sch["fields"]
        assert f["orderSubscriptionUpdate.execution.order.state"] == "string"
        assert f["orderSubscriptionUpdate.execution.lastPx.value"] == "string"
        assert f["orderSubscriptionUpdate.execution.order.quantity"] == \
            "number"
        assert sch["enums"] == {
            "subscriptionType": [PWS.SUB_ORDER],
            "orderSubscriptionUpdate.execution.type":
                ["EXECUTION_TYPE_FILL"],
            "orderSubscriptionUpdate.execution.order.state":
                ["ORDER_STATE_FILLED"],
            "orderSubscriptionUpdate.execution.order.side":
                ["ORDER_SIDE_BUY"]}
        dump = json.dumps(sch)
        for secret in (SECRET_ID, KEYISH, "E49PEGF015P2", "0.2100", "0.06",
                       "cpc-btc-updown"):
            assert secret not in dump

    def test_an_all_capitals_id_is_not_taken_for_an_enum(self):
        sch = OS.frame_schema({"order": {"id": "DVXHQQBAZZYB",
                                         "ref": "DVXHQQBAZZYB",
                                         "accountKey": "LIVE_KEY_VALUE"}})
        assert sch["enums"] == {}

    def test_a_map_keyed_by_an_id_does_not_put_the_id_in_a_field_name(self):
        sch = OS.frame_schema({"orders": {"E49PEGF015P2": {"state": "X"}}})
        assert "orders.<key>.state" in sch["fields"]
        assert "E49PEGF015P2" not in json.dumps(sch)

    def test_each_new_shape_is_logged_once_redacted(self):
        b = shadow()
        connect(b)
        b.stream.ingest(snap([row("o1")]))
        b.stream.ingest(snap([row("o2")]))            # same shape: no line
        b.stream.ingest(FILL)
        b.stream.ingest(dict(FILL))                   # same shape: no line
        b.stream.ingest({"heartbeat": {}})
        shapes = kinds(b, OS.KIND_FRAME_SHAPE)
        assert [s["frame_type"] for s in shapes] == [
            "order_snapshot", "order_update", "heartbeat"]
        upd_ = shapes[1]
        assert ("orderSubscriptionUpdate.execution.order.state:string"
                in upd_["fields"])
        assert upd_["enums"]["orderSubscriptionUpdate.execution.type"] == [
            "EXECUTION_TYPE_FILL"]
        dump = json.dumps(b.lines)
        for secret in (SECRET_ID, KEYISH, "E49PEGF015P2"):
            assert secret not in dump

    def test_a_new_enum_word_or_field_is_a_new_line_and_lines_are_capped(
            self):
        b = shadow()
        connect(b)
        b.stream.ingest(upd("o1", typ="EXECUTION_TYPE_FILL"))
        b.stream.ingest(upd("o1", xid="e2", typ="EXECUTION_TYPE_CANCELED"))
        shapes = kinds(b, OS.KIND_FRAME_SHAPE)
        assert len(shapes) == 2
        assert shapes[-1]["enums"][
            "orderSubscriptionUpdate.execution.type"] == [
                "EXECUTION_TYPE_FILL", "EXECUTION_TYPE_CANCELED"]
        for i in range(OS.SHAPE_LINES_MAX + 30):
            b.stream.ingest({"k%d" % i: 1})
        assert len(kinds(b, OS.KIND_FRAME_SHAPE)) == OS.SHAPE_LINES_MAX


class _Closed(Exception):
    def __init__(self, code=None, reason="", status=None, legacy=False):
        super().__init__("closed")
        if legacy:
            self.code, self.reason = code, reason
        elif code is not None:
            self.rcvd = types.SimpleNamespace(code=code, reason=reason)
            self.sent = None
        if status is not None:
            self.response = types.SimpleNamespace(status_code=status)


class TestCloses:

    def test_close_info_reads_every_library_shape(self):
        assert PWS.close_info(_Closed(1006, "abnormal")) == {
            "error": "_Closed", "rcvd_code": 1006,
            "rcvd_reason": "abnormal"}
        assert PWS.close_info(_Closed(1008, "x", legacy=True))[
            "rcvd_code"] == 1008
        assert PWS.close_info(_Closed(status=429)) == {
            "error": "_Closed", "http_status": 429}
        assert PWS.close_info(OSError("boom")) == {"error": "OSError"}
        assert PWS.close_info(object())["error"] == "object"

    @pytest.mark.parametrize("doc, want", [
        ({"http_status": 429}, "HTTP_429_ON_HANDSHAKE"),
        ({"http_status": 403}, "HTTP_403_ON_HANDSHAKE"),
        ({"rcvd_code": 1008, "rcvd_reason": ""}, "CLOSE_CODE_1008"),
        ({"rcvd_code": 1013}, "CLOSE_CODE_1013"),
        ({"rcvd_code": 4001}, "CLOSE_CODE_4001"),
        ({"rcvd_code": 1000, "rcvd_reason": "Too many connections"},
         "CLOSE_TEXT:rcvd_reason"),
        ({"local": "InvalidStatus: connection limit reached"},
         "CLOSE_TEXT:local"),
        ({"rcvd_code": 1000, "rcvd_reason": "bye"}, None),
        ({"rcvd_code": 1006}, None),
        ({"http_status": 401}, None),
        ({"local": "requested_reconnect"}, None),
        ({"local": "ping_timeout"}, None)])
    def test_what_reads_as_a_connection_limit(self, doc, want):
        assert OS.limit_signal(doc) == want

    def test_every_close_is_a_redacted_line_with_its_code(self):
        b = shadow()
        connect(b)
        b.clock.t += 42.0
        b.stream.note_measure(
            "closed", local="ConnectionClosedError: key %s" % KEYISH,
            **PWS.close_info(_Closed(1008, "max connections for %s"
                                     % SECRET_ID)))
        (c,) = kinds(b, OS.KIND_CLOSE)
        assert c["close"] == "CODE_1008" and c["rcvd_code"] == 1008
        assert c["connected_for_s"] == 42.0
        assert c["handshake_completed"] is True
        assert c["connection_limit_signal"] == "CLOSE_CODE_1008"
        dump = json.dumps(b.lines)
        assert KEYISH not in dump and SECRET_ID not in dump
        st = b.status()
        assert st["closes"]["by_kind"] == {"CODE_1008": 1}
        assert st["closes"]["connection_limit_signals"] == [
            "CLOSE_CODE_1008"]
        v = st["verdict"]
        assert v["checks"]["no_connection_limit_signal"] == "FAIL"
        assert v["overall"] == "FAIL"

    def test_a_refused_handshake_is_told_apart_from_a_dropped_connection(
            self):
        b = shadow()
        b.stream.note_measure("closed", local="InvalidStatus:429",
                              **PWS.close_info(_Closed(status=429)))
        (c,) = kinds(b, OS.KIND_CLOSE)
        assert c["close"] == "HTTP_429" and c["http_status"] == 429
        assert c["handshake_completed"] is False
        assert c["connected_for_s"] is None
        v = b.status()["verdict"]["checks"]
        assert v["handshake_accepted"] == "FAIL"
        assert v["no_connection_limit_signal"] == "FAIL"

    def test_the_socket_loop_reports_through_the_three_hooks_only(self):
        import inspect
        src = inspect.getsource(PWS.OrderStream._run)
        for hook in ('self._measure("connect"', 'self._measure("ping_rtt"',
                     'self._measure("closed"', "self._reconnect_req"):
            assert hook in src
        # the hooks send nothing: the only send is still the subscribe
        assert src.count("ws.send(") == 2
        assert all("guard_outbound" in ln for ln in src.splitlines()
                   if "ws.send(" in ln)
        # and the base client keeps nothing of a measurement
        s = PWS.OrderStream(clock=SClock())
        before = dict(s.stats)
        s._measure("connect", s=0.2)
        s._measure("closed", local="x")
        assert s.stats == before

    def test_an_observer_that_raises_cannot_reach_the_socket_loop(self):
        class Bad(PWS.OrderStream):
            def note_measure(self, kind, **kw):
                raise RuntimeError("no")
        Bad(clock=SClock())._measure("ping_rtt", s=0.01)


class TestMeasured:

    def test_handshake_first_frame_snapshot_and_ping(self):
        b = shadow()
        connect(b, handshake=0.213)
        b.clock.t += 0.08
        b.stream.ingest({"heartbeat": {}})
        b.clock.t += 0.31
        b.stream.ingest(snap([row("o1")]))
        b.stream.ingest(snap([row("o1")]))        # the 20 s refresh: no 2nd
        for rtt in (0.031, 0.029, 0.044):
            b.stream.note_measure("ping_rtt", s=rtt)
        m = b.status()["measured"]
        assert m["label"] == "MEASURED" and "offset" in m["note"]
        assert m["connect_handshake_s"]["last"] == 0.213
        assert m["connect_to_first_frame_s"] == {
            "n": 1, "min": 0.08, "p50": 0.08, "p95": 0.08, "max": 0.08,
            "last": 0.08}
        assert m["connect_to_first_snapshot_s"]["n"] == 1
        assert m["connect_to_first_snapshot_s"]["last"] == pytest.approx(
            0.39)
        assert m["ping_rtt_s"]["n"] == 3 and m["ping_rtt_s"]["max"] == 0.044

    def test_venue_timestamp_against_local_receipt(self):
        b = shadow()
        connect(b)
        now = b.wall.t
        fr = json.loads(json.dumps(FILL))
        o = fr["orderSubscriptionUpdate"]["execution"]["order"]
        o["createTime"] = iso(now - 3000.0)       # the order is old
        o["lastTransactTime"] = iso(now - 0.137)  # the fill is not
        b.stream.ingest(fr)
        lag = b.status()["measured"]["venue_ts_to_receipt_s"]["order_update"]
        assert lag["n"] == 1 and lag["last"] == pytest.approx(0.137, abs=1e-3)
        assert lag["newest_stamp_field"] == {"lastTransactTime": 1}
        # a resting order's creation time alone is not an event lag
        b.stream.ingest(snap([dict(row("o2"), createTime=iso(now - 3000))]))
        m = b.status()["measured"]
        assert "order_snapshot" not in m["venue_ts_to_receipt_s"]
        assert m["frames_with_only_older_stamps"] == 1

    @pytest.mark.parametrize("v, want", [
        ("2026-12-04T15:05:06.207606306Z", 1796396706.207606),
        ("2026-12-04T15:05:06Z", 1796396706.0),
        (1796396706, 1796396706.0), (1796396706207, 1796396706.207),
        ("1796396706207606306", 1796396706.207606306),
        ("0.21", None), (42, None), ("", None), (None, None), (True, None),
        ("2026-12-04", None), ("ORDER_STATE_NEW", None)])
    def test_timestamp_parsing(self, v, want):
        got = OS.parse_venue_ts(v)
        assert got == (None if want is None else pytest.approx(want))

    def test_samples_are_bounded(self):
        b = shadow()
        for i in range(OS.SAMPLES_MAX * 3):
            b.stream.note_measure("ping_rtt", s=0.01)
        assert b.status()["measured"]["ping_rtt_s"]["n"] == OS.SAMPLES_MAX


class TestSequenceAndReconnect:

    def test_duplicates_and_sequence_fields_are_counted_in_shadow(self):
        b = shadow()
        connect(b)
        b.stream.ingest(snap([row("o1")]))
        for xid, seq in (("x1", 7), ("x2", 8), ("x2", 8), ("x3", 11),
                         ("x4", 10)):
            fr = upd("o1", xid=xid)
            fr["sequenceNumber"] = seq
            b.stream.ingest(fr)
        q = b.status()["sequence"]
        assert q["update_frames"] == 5
        assert q["updates_with_execution_id"] == 5
        assert q["duplicate_execution_ids_on_one_connection"] == 1
        assert q["sequence_like_fields"] == {"sequenceNumber": {
            "seen": 5, "went_back": 1, "repeated": 1, "skipped": 1}}
        assert q["complete_snapshots"] == 1
        assert q["orders_in_last_snapshot"] == 1
        # SHADOW: counted, and still nothing handed to anything
        assert b.counts["ignored_shadow"] == 5 and b._queue == []

    def test_a_replay_after_a_reconnect_is_not_a_duplicate(self):
        b = shadow()
        connect(b)
        b.stream.ingest(snap())
        b.stream.ingest(upd("o1", xid="x1"))
        b.stream.note_measure("closed", local="requested_reconnect")
        b.stream.note_disconnected("requested_reconnect")
        connect(b)
        b.stream.ingest(snap())
        b.stream.ingest(upd("o1", xid="x1"))
        st = b.status()
        assert st["sequence"][
            "duplicate_execution_ids_on_one_connection"] == 0
        assert st["sequence"]["connections_with_a_complete_snapshot"] == 2
        assert st["verdict"]["checks"]["reconnect_then_snapshot"] == "PASS"
        assert st["closes"]["by_kind"] == {"LOCAL:requested_reconnect": 1}
        assert st["closes"]["connection_limit_signals"] == []

    def test_a_reconnect_with_no_snapshot_after_it_fails_the_check(self):
        b = shadow()
        connect(b)
        b.stream.ingest(snap())
        b.stream.note_measure("closed", **PWS.close_info(_Closed(1006)))
        b.stream.note_disconnected("x")
        connect(b)
        assert b.status()["verdict"]["checks"][
            "reconnect_then_snapshot"] == "FAIL"

    @pytest.mark.parametrize("raw, want", [
        (None, None), ("", None), ("x", None), ("0", None), ("-5", None),
        ("nan", None), ("inf", None), ("30", 300.0), ("300", 300.0),
        ("900", 900.0)])
    def test_the_reconnect_test_is_off_unless_asked_and_never_fast(
            self, raw, want):
        env = {} if raw is None else {OS.SHADOW_RECONNECT_ENV: raw}
        assert OS.shadow_reconnect_s(env) == want

    def test_the_reconnect_test_is_shadow_only_bounded_and_healthy_only(
            self):
        asked = []
        b = shadow(reconnect_s=300.0)
        b.stream.request_reconnect = lambda: asked.append(b.clock.t)
        connect(b)
        b.clock.t += 400.0
        b.tick()                               # no snapshot: not healthy
        assert asked == []
        b.stream.ingest(snap())
        b.tick()
        assert len(asked) == 1
        for _ in range(10):                    # each on a fresh connection
            connect(b)
            b.stream.ingest(snap())
            b.clock.t += 299.0
            b.tick()
            b.stream.note_alive()
            b.stream.ingest(snap())
            b.clock.t += 2.0
            b.tick()
        assert len(asked) == OS.SHADOW_RECONNECTS_MAX
        assert len([d for d in kinds(b, OS.KIND_WS)
                    if d.get("event") == "shadow_reconnect_requested"]) == \
            OS.SHADOW_RECONNECTS_MAX
        # HINTS mode never does it, whatever is passed
        h = shadow(reconnect_s=300.0, mode=OS.MODE_HINTS)
        assert h.reconnect_s is None
        h.stream.request_reconnect = lambda: asked.append("hints")
        connect(h)
        h.stream.ingest(snap())
        h.clock.t += 5000.0
        h.stream.note_alive()
        h.stream.ingest(snap())
        h.tick()
        assert "hints" not in asked

    def test_asking_the_client_to_reconnect_only_sets_a_flag(self):
        s = PWS.OrderStream(clock=SClock())
        assert s._reconnect_req is False
        s.request_reconnect()
        assert s._reconnect_req is True and s._thread is None

    def test_boot_reads_the_reconnect_test_only_in_shadow(self):
        class Fake:
            conn_id = 0

            def __init__(self, b):
                pass

            def start(self):
                pass
        lines = []
        b = OS.boot(lambda k, d: lines.append((k, dict(d))),
                    env={OS.SHADOW_ENV: "ON",
                         OS.SHADOW_RECONNECT_ENV: "600"},
                    stream_factory=Fake)
        assert b.mode == OS.MODE_SHADOW and b.reconnect_s == 600.0
        assert lines[-1][1]["shadow_reconnect_test_s"] == 600.0
        b = OS.boot(lambda k, d: lines.append((k, dict(d))),
                    env={OS.STREAM_ENV: "ON", RUN.OWN_FILL_WAKE_ENV: "ON",
                         OS.SHADOW_RECONNECT_ENV: "600"},
                    stream_factory=Fake)
        assert b.mode == OS.MODE_HINTS and b.reconnect_s is None
        assert lines[-1][1]["shadow_reconnect_test_s"] is None


class TestVerdict:

    def test_nothing_seen_is_incomplete_not_a_pass(self):
        v = shadow().status()["verdict"]
        assert v["overall"] == "INCOMPLETE"
        assert v["checks"]["handshake_accepted"] == "NOT_OBSERVED"
        assert v["checks"]["wire_healthy_now"] == "FAIL"

    def test_a_healthy_run_passes_and_says_what_it_did_not_see(self):
        b = shadow()
        connect(b)
        b.stream.ingest(snap([row("o1")]))
        b.stream.note_measure("ping_rtt", s=0.03)
        b.stream.note_alive()
        b.stream.ingest(snap([row("o1")]))
        v = b.status()["verdict"]
        assert v["overall"] == "PASS"
        c = v["checks"]
        assert c["handshake_accepted"] == c["complete_snapshot_received"] \
            == c["no_error_frames"] == c["protocol_ping_answered"] \
            == c["snapshot_refresh_repeats"] == c["wire_healthy_now"] \
            == "PASS"
        # what a disarmed, undisturbed run cannot show is said, not passed
        assert c["reconnect_then_snapshot"] == "NOT_OBSERVED"
        assert c["order_update_format_seen"] == "NOT_OBSERVED"
        b.stream.ingest(FILL)
        assert b.status()["verdict"]["checks"][
            "order_update_format_seen"] == "PASS"

    def test_the_29_nov_failure_fails(self):
        b = shadow()
        connect(b)
        for _ in range(13):
            b.stream.ingest({"error": "invalid_message"})
        v = b.status()["verdict"]
        assert v["overall"] == "FAIL"
        assert v["checks"]["no_error_frames"] == "FAIL"
        assert v["checks"]["not_rejected"] == "FAIL"
        assert v["checks"]["complete_snapshot_received"] == "FAIL"

    def test_shadow_still_hands_nothing_to_a_session(self, tmp_path,
                                                     monkeypatch):
        r = resting(tmp_path, monkeypatch)
        b = shadow()
        b.attach(r.session)
        connect(b)
        b.stream.ingest(snap())
        vid = next(iter(r.ex.live_orders().values()))["venue_order_id"]
        r.at(6.3, lambda: b.stream.ingest(upd(vid)))
        fl = wait(r)
        assert r.t() == pytest.approx(10.0) and fl["steps"] == 0
        assert not vars(r.session).get("_wake_order_events")
        assert r.calls == []
        assert b.status()["sequence"]["update_frames"] == 1


# ======================================================================
# B. REPAY ON vs OFF, IN SHADOW, WITHOUT SENDING ANYTHING
# ======================================================================
def replay_rows(every, lead=True):
    rows = [(WS_T - 1.0, D(OWN_PX), OWN_PX, "0.62")] if lead else []
    return rows + [(WS_T + t, D(px), OWN_PX, "0.62")
                   for t, px in storm(every=every)]


class TestRepayCounterfactual:

    @pytest.mark.parametrize("every", [0.1, 0.3, 2.3, 6.1])
    @pytest.mark.parametrize("repay", ["ON", None])
    def test_it_is_the_real_schedule_step_for_step(self, tmp_path,
                                                   monkeypatch, every,
                                                   repay):
        """The same prints through the trading loop (scripted venue, real
        executor) and through the shadow replay: the same step times."""
        real = rig(tmp_path, monkeypatch, prints=storm(every=every),
                   repay=repay).trade()
        sim = RUN.own_fill_shadow_replay(
            replay_rows(every), WS_T, wake=True, repay=repay == "ON",
            max_early=60, rps=1e9, burst=1e9, detail=True)
        assert real.early_steps(), "no early step: nothing was compared"
        assert sim["step_times_s"] == pytest.approx(real.step_times())
        assert sim["early_steps"] == len(real.early_steps())
        own = real.own()
        assert set(sim["hints_dropped"]) == set(own["hints_dropped"])
        for k, v in own["hints_dropped"].items():
            # the same reasons; the count may differ by the one hint in
            # flight when the window's wait ends
            assert abs(sim["hints_dropped"][k] - v) <= 1
        if repay:
            assert sim["max_owed_s"] == own["max_owed_s"]
            assert sim["worst_gap_between_steps_s"] <= \
                STEP + RUN.OWN_FILL_REPAY_S + EPS

    def test_flags_off_is_the_plain_cadence(self, tmp_path, monkeypatch):
        real = Rig(tmp_path, monkeypatch, QUIET, own=None,
                   prints=storm()).trade()
        sim = RUN.own_fill_shadow_replay(
            replay_rows(0.3), WS_T, wake=False, repay=False,
            rps=1e9, burst=1e9, detail=True)
        assert sim["step_times_s"] == pytest.approx(real.step_times())
        assert sim["early_steps"] == 0 and "hints" not in sim

    def test_the_three_arms_side_by_side(self):
        arms = {n: RUN.own_fill_shadow_replay(
            replay_rows(6.1), WS_T, wake=w, repay=r, max_early=60)
            for n, w, r in RUN.SHADOW_ARMS}
        off, base, on = arms["OFF"], arms["WAKE"], arms["WAKE_REPAY"]
        # never one more step, REPAY or not
        assert base["steps"] <= off["steps"] and on["steps"] <= off["steps"]
        # what REPAY is for: the wait after an early step
        assert on["worst_gap_between_steps_s"] < \
            base["worst_gap_between_steps_s"]
        for a in arms.values():
            assert a["within_rolling_read_limit"] is True
            assert a["would_be_signed_reads"] <= a["steps"] * 2 + \
                2 * a["would_be_submits"]

    def test_the_replay_sends_nothing_and_changes_nothing(self,
                                                          monkeypatch):
        import os
        import socket
        import urllib.request

        def boom(*a, **k):
            raise AssertionError("the replay reached for the network")
        monkeypatch.setattr(urllib.request, "urlopen", boom)
        monkeypatch.setattr(socket, "create_connection", boom)
        monkeypatch.setattr(AUTH, "claim_btc5m_submission", boom)
        T.reset_shared_limiter()
        env = dict(os.environ)
        RUN.own_fill_shadow_replay(replay_rows(0.3), WS_T, wake=True,
                                   repay=True)
        assert dict(os.environ) == env
        assert T._SHARED_LIMITER is None      # the process's is untouched

    def test_hypothetical_orders_sit_at_the_touch_and_follow_it(self):
        rows = [(WS_T - 1.0, D("0.50"), "0.40", "0.60")]
        rows += [(WS_T + 12.0, D("0.40"), "0.40", "0.60"),     # at the bid
                 (WS_T + 22.0, D("0.61"), "0.45", "0.60"),     # at the ask
                 (WS_T + 32.0, D("0.50"), "0.45", "0.60")]     # inside
        sim = RUN.own_fill_shadow_replay(rows, WS_T, wake=True, repay=True,
                                         rps=1e9, burst=1e9, detail=True)
        # UP at 0.40 and DOWN at 0.40 (1 - 0.60) placed at the first step;
        # the bid moved to 0.45 at 22 s: one re-price, at the next step
        assert sim["would_be_submits"] == 3
        assert sim["would_be_cancels"] == 1
        assert sim["hints"][RUN.HINT_PRINT] == 2          # 12 s and 22 s
        assert sim["early_steps"] == 2
        assert 12.0 < sim["step_times_s"][3] < 12.2

    def test_no_prints_no_orders_no_hints(self):
        sim = RUN.own_fill_shadow_replay([], WS_T, wake=True, repay=True,
                                         detail=True)
        assert sim["early_steps"] == 0 == sim["would_be_submits"]
        assert sim["would_be_signed_reads"] == 0
        assert sim["step_times_s"][:3] == [0.0, 5.0, 10.0]


class TestPrintConvention:

    def test_prints_on_the_up_leg(self):
        rows = [(1.0 * i, D("0.71"), "0.70", "0.72") for i in range(40)]
        c = RUN.print_convention(rows)
        assert c["at_up_leg_book"] == 40 and c["reads_as"] == "UP_LEG_ONLY"

    def test_prints_on_the_down_leg_are_noticed(self):
        rows = [(1.0 * i, D("0.71"), "0.70", "0.72") for i in range(30)]
        rows += [(100.0 + i, D("0.29"), "0.70", "0.72") for i in range(10)]
        c = RUN.print_convention(rows)
        assert c["at_mirrored_book"] == 10
        assert c["reads_as"] == "MIXED_OR_DOWN_LEG"

    def test_a_book_near_one_half_cannot_tell(self):
        rows = [(1.0 * i, D("0.50"), "0.49", "0.51") for i in range(40)]
        c = RUN.print_convention(rows)
        assert c["ambiguous_book_near_half"] == 40
        assert c["reads_as"] == "NOT_OBSERVED"

    def test_unusable_rows_are_counted_not_guessed(self):
        c = RUN.print_convention([(1.0, D("0.7"), None, "0.72"),
                                  (2.0, None, "0.70", "0.72"),
                                  (3.0, D("0.7"), "0.80", "0.72")])
        assert c["no_two_sided_book"] == 3
        assert c["reads_as"] == "NOT_OBSERVED"


class FakeAuthBook:
    def __init__(self):
        self.by = {}
        self.reads = 0

    def trades(self, slug):
        self.reads += 1
        return list(self.by.get(slug, ()))[-RUN.OWN_FILL_PRINT_BUFFER:]


def window_prints(ws, n=60, every=4.0, px="0.70"):
    return [{"t": ws + 2.0 + i * every, "px": px, "qty": "1",
             "trade_time": iso(ws + 2.0 + i * every - 0.09),
             "bid_at_trade": "0.70", "ask_at_trade": "0.72", "dir": "sell"}
            for i in range(n)]


class TestShadowTick:

    WS0 = int(WS_T // RUN.WINDOW_S * RUN.WINDOW_S)

    def _active(self, monkeypatch, mode=OS.MODE_SHADOW):
        b = shadow(mode=mode)
        monkeypatch.setattr(OS, "ACTIVE", b)
        lines = []
        monkeypatch.setattr(RUN, "emit",
                            lambda k, d: lines.append((k, dict(d))))
        return lines

    def test_nothing_at_all_unless_shadow_is_active(self, monkeypatch):
        book, st = FakeAuthBook(), RUN.ShadowWindows()
        assert RUN.own_fill_shadow_tick(book, WS_T, st) is None
        lines = self._active(monkeypatch, mode=OS.MODE_HINTS)
        assert RUN.own_fill_shadow_tick(book, WS_T, st) is None
        assert RUN.own_fill_shadow_tick(None, WS_T, st) is None
        assert book.reads == 0 and st.ws is None and lines == []

    def test_one_line_per_finished_window(self, monkeypatch):
        lines = self._active(monkeypatch)
        book, st = FakeAuthBook(), RUN.ShadowWindows()
        ws = self.WS0
        slug = RUN.slug_for_start(ws)
        allp = window_prints(ws)
        t = ws + 1.0
        while t < ws + RUN.WINDOW_S + 20.0:
            book.by[slug] = [p for p in allp if p["t"] <= t]
            RUN.own_fill_shadow_tick(book, t, st)
            t += RUN.RESIDENT_POLL_S
        ((kind, doc),) = lines
        assert kind == RUN.OWN_FILL_SHADOW_KIND
        assert doc["market"] == slug and doc["prints"] == 60
        assert doc["window_n"] == 1
        assert doc["collected_from_window_start"] is True
        assert doc["prints_lost_from_the_feed_buffer"] == 0
        lag = doc["print_venue_time_to_receipt_s"]
        assert lag["label"] == "MEASURED" and lag["n"] == 60
        assert lag["p50"] == pytest.approx(0.09, abs=1e-3)
        assert doc["print_convention"]["reads_as"] == "UP_LEG_ONLY"
        sch = doc["schedule"]
        assert set(sch) == {"OFF", "WAKE", "WAKE_REPAY", "label"}
        assert "SIMULATED" in sch["label"] and "HYPOTHETICAL" in sch["label"]
        assert sch["WAKE"]["early_steps"] > 0
        cmp_ = doc["repay_vs_no_repay"]
        assert cmp_["no_arm_has_more_steps_than_flags_off"] is True
        assert cmp_["every_arm_within_rolling_read_limit"] is True
        assert cmp_["worst_gap_between_steps_s"][1] <= \
            STEP + RUN.OWN_FILL_REPAY_S + 1.0     # + a limiter wait at most
        assert doc["signed_call_rtt"]["label"] == "MEASURED"
        assert "nothing was sent" in sch["label"]
        json.dumps(doc)                           # it is a log line

    def test_a_rolled_feed_buffer_is_said(self, monkeypatch):
        lines = self._active(monkeypatch)
        book, st = FakeAuthBook(), RUN.ShadowWindows()
        ws = self.WS0
        slug = RUN.slug_for_start(ws)
        allp = window_prints(ws, n=2400, every=0.1)
        for t in (ws + 1.0, ws + 16.0, ws + 200.0, ws + 301.0):
            book.by[slug] = [p for p in allp if p["t"] <= t]
            RUN.own_fill_shadow_tick(book, t, st)
        doc = lines[-1][1]
        assert doc["prints_lost_from_the_feed_buffer"] >= 1
        assert doc["prints"] < 2400

    def test_it_never_raises(self, monkeypatch):
        lines = self._active(monkeypatch)

        class Broken:
            def trades(self, slug):
                raise RuntimeError("no")
        assert RUN.own_fill_shadow_tick(Broken(), WS_T,
                                        RUN.ShadowWindows()) is None
        assert lines[-1] == (RUN.OWN_FILL_SHADOW_KIND,
                             {"error": "RuntimeError"})


# ======================================================================
# C. THE LIMITS HOLD WHATEVER THE STEP COUNT
# ======================================================================
READS = ("order", "open_orders", "positions")
WRITES = ("submit", "cancel")
ARMS = [("off", dict(own=None)), ("wake", dict(repay=None)),
        ("wake_repay", dict(repay="ON"))]


def limited(r, rps, burst):
    """Put the transport's token bucket (the real class, on the rig's
    clock) in front of the scripted venue's signed calls, as
    `PmusTransport._request` puts it in front of the real ones."""
    lim = T.RateLimiter(rps=rps, burst=burst, now_fn=r.clock,
                        sleep_fn=r.clock.sleep)
    r.sent_t, r.demand_t = [], []
    for name in SIGNED:
        real = getattr(r.venue, name)

        def door(*a, _real=real, _name=name, **k):
            r.demand_t.append((round(r.t(), 2), r.in_step))
            lim.before(write=_name in WRITES)
            r.sent_t.append((r.clock(), _name))
            return _real(*a, **k)
        setattr(r.venue, name, door)
    r.limiter = lim
    return r


def worst_in_any(times, span):
    worst, lo = 0, 0
    for hi, t in enumerate(times):
        while times[lo] < t - span + 1e-9:
            lo += 1
        worst = max(worst, hi - lo + 1)
    return worst


def run_arm(path, monkeypatch, arm, *, every=0.1, rps=None, burst=None,
            env=None, timeline=None, flag=None):
    kw = dict(dict(ARMS)[arm])
    envd = dict(env or {})
    if kw.get("own", "ON") is None:
        r = Rig(path, monkeypatch, timeline or QUIET, own=None, flag=flag,
                prints=storm(every=every), env=envd)
    else:
        r = rig(path, monkeypatch, timeline, prints=storm(every=every),
                flag=flag, env=envd, **kw)
    if rps is not None:
        limited(r, rps, burst)
    return r.trade()


class TestRollingSignedReadLimit:

    @pytest.mark.parametrize("arm", [a for a, _ in ARMS])
    @pytest.mark.parametrize("rps, burst", [(1.5, 4.0), (0.2, 1.0),
                                            (0.05, 1.0)])
    @pytest.mark.parametrize("event_wakeup", [None, "ON"])
    def test_reads_in_every_rolling_span_stay_inside_the_bucket(
            self, tmp_path, monkeypatch, arm, rps, burst, event_wakeup):
        r = run_arm(tmp_path, monkeypatch, arm, rps=rps, burst=burst,
                    timeline=busy() if event_wakeup else None,
                    flag=event_wakeup)
        reads = [t for t, k in r.sent_t if k in READS]
        assert reads, "no signed read: nothing was tested"
        for span in (1.0, 5.0, 10.0, 30.0, 60.0, 300.0):
            assert worst_in_any(reads, span) <= burst + rps * span + EPS
        if rps < 1.0:
            # the bucket DID bind: it, not the step count, set the pace
            assert r.limiter.counts["throttled_waits"] > 0

    def test_a_tight_bucket_gives_the_same_reads_repay_or_not(
            self, tmp_path, monkeypatch):
        """With the bucket binding, how many signed reads a window can make
        is the bucket's number in every arm: more or earlier steps cannot
        add one."""
        rps, burst = 0.05, 1.0
        n = {}
        for arm, _ in ARMS:
            r = run_arm(tmp_path / arm, monkeypatch, arm, rps=rps,
                        burst=burst)
            reads = [t for t, k in r.sent_t
                     if k in READS and WS_T <= t < WS_T + RUN.WINDOW_S]
            n[arm] = len(reads)
            assert n[arm] <= burst + rps * RUN.WINDOW_S + EPS
            assert r.limiter.counts["throttled_waits"] > 0
        assert max(n.values()) - min(n.values()) <= 1

    def test_the_real_door_meters_every_read_and_the_observer_changes_none(
            self, monkeypatch):
        """`PmusTransport._request`, real limiter, virtual clock: a storm of
        reads asked for as fast as an early step could ask."""
        now = [1000.0]
        slept = []

        def sleep(s):
            slept.append(s)
            now[0] += s
        seen = []

        def run(observer):
            now[0] = 1000.0
            monkeypatch.setattr(T, "REQUEST_OBSERVER", observer)
            lim = T.RateLimiter(rps=1.5, burst=4.0, now_fn=lambda: now[0],
                                sleep_fn=sleep)
            t = T.PmusTransport(market_slug=SLUG, http=FakeHTTP(),
                                limiter=lim)
            at = []
            for _ in range(200):               # 200 reads, zero think time
                t.open_orders()
                at.append(now[0])
            return at, dict(lim.counts)
        plain, counts0 = run(None)
        with_obs, counts1 = run(lambda *a: seen.append(a))

        def bad(*a):
            raise RuntimeError("observer")
        with_bad, counts2 = run(bad)
        assert plain == with_obs == with_bad
        assert counts0 == counts1 == counts2
        for span in (1.0, 10.0, 60.0):
            assert worst_in_any(plain, span) <= 4.0 + 1.5 * span + EPS
        assert len(seen) == 200
        m, path, secs, ok = seen[0]
        assert (m, path, ok) == ("GET", "/v1/orders/open", True)
        assert secs >= 0.0

    def test_the_observer_is_off_by_default_and_sees_failures(self,
                                                              monkeypatch):
        assert T.REQUEST_OBSERVER is None
        seen = []
        monkeypatch.setattr(T, "REQUEST_OBSERVER",
                            lambda *a: seen.append(a))
        t = T.PmusTransport(market_slug=SLUG, http=FakeHTTP(),
                            limiter=T.RateLimiter(sleep_fn=lambda s: None))
        with pytest.raises(RuntimeError):
            t._get("/v1/nope")
        assert seen[-1][1] == "/v1/nope" and seen[-1][3] is False


class TestSubmissionBudgets:

    @pytest.mark.parametrize("arm", [a for a, _ in ARMS])
    @pytest.mark.parametrize("event_wakeup", [None, "ON"])
    def test_the_class_budgets_bind_in_every_arm(self, tmp_path,
                                                 monkeypatch, arm,
                                                 event_wakeup):
        caps = {"OPEN": 2, "REPLACE": 3, "COMPLETE": 4}
        r = run_arm(tmp_path, monkeypatch, arm,
                    env={AUTH.CLASS_BUDGET_ENV[k]: str(v)
                         for k, v in caps.items()},
                    timeline=busy() if event_wakeup else None,
                    flag=event_wakeup)
        bud = RUN.submission_budget()
        for k, cap in caps.items():
            assert bud[k]["max"] == cap and bud[k]["spent"] <= cap
        assert r.n("submit") == len(r.venue.sent) <= sum(caps.values())
        assert r.n("submit") == sum(bud[k]["spent"] for k in caps)
        # it DID bind: the window wanted more than it was allowed
        assert bud["REPLACE"]["remaining"] == 0
        refused = [x for e in r.steps() for x in e.get("refused") or ()]
        assert any("BUDGET_EXHAUSTED" in str(x) for x in refused)

    def test_the_same_budget_is_the_same_ceiling_repay_or_not(
            self, tmp_path, monkeypatch):
        """Without a budget REPAY can fit one more clock-driven requote
        into a window (stated in test_l5_btc5m_own_fill_repay). With the
        owner's budget in force that extra one is refused like any other:
        every arm ends on the same number."""
        env = {AUTH.CLASS_BUDGET_ENV["OPEN"]: "2",
               AUTH.CLASS_BUDGET_ENV["REPLACE"]: "3",
               AUTH.CLASS_BUDGET_ENV["COMPLETE"]: "4"}
        sent = {}
        for arm, _ in ARMS:
            r = run_arm(tmp_path / arm, monkeypatch, arm, every=0.3,
                        env=env)
            sent[arm] = r.n("submit")
        assert sent["off"] == sent["wake"] == sent["wake_repay"] == 4
        free = {}
        for k in env:
            monkeypatch.delenv(k)
        for arm, _ in ARMS:
            r = run_arm(tmp_path / ("free_" + arm), monkeypatch, arm,
                        every=0.3)
            free[arm] = r.n("submit")
        assert min(free.values()) > 4            # the budget was the bound

    @pytest.mark.parametrize("arm", [a for a, _ in ARMS])
    def test_the_total_submission_budget_binds(self, tmp_path, monkeypatch,
                                               arm):
        r = run_arm(tmp_path, monkeypatch, arm,
                    env={AUTH.MAX_SUBMISSIONS_ENV: "3"})
        assert r.n("submit") == len(r.venue.sent) <= 3

    @pytest.mark.parametrize("arm", [a for a, _ in ARMS])
    def test_the_per_window_order_cap_binds(self, tmp_path, monkeypatch,
                                            arm):
        r = run_arm(tmp_path, monkeypatch, arm,
                    env={X.WINDOW_ORDER_CAP_ENV: "1"})
        assert len(r.venue.sent) == 1

    def test_every_submission_spends_a_claim_first(self, tmp_path,
                                                   monkeypatch):
        """REPAY on, hint storm: no order reaches the venue without the
        authorization claim having been taken for it."""
        claimed = []
        real = AUTH.claim_btc5m_submission

        def claim(market, coid, *a, **k):
            out = real(market, coid, *a, **k)
            claimed.append(coid)
            return out
        monkeypatch.setattr(AUTH, "claim_btc5m_submission", claim)
        r = rig(tmp_path, monkeypatch, prints=storm(every=0.1))
        seen_at_send = []
        send = r.venue.submit

        def submit(intent, *a, **k):
            seen_at_send.append(len(claimed))
            return send(intent, *a, **k)
        r.venue.submit = submit
        r.trade()
        assert r.early_steps() and seen_at_send
        assert seen_at_send == list(range(1, len(seen_at_send) + 1))

    def test_a_hint_itself_asks_the_venue_for_nothing(self, tmp_path,
                                                      monkeypatch):
        r = limited(rig(tmp_path, monkeypatch,
                        prints=storm(every=0.1)), 1.5, 4.0).trade()
        assert r.early_steps()
        assert r.limiter.counts["demanded"] == len(r.sent_t)
        # every signed call in the trading part of the window is asked for
        # from INSIDE the executor's step, never by the wait or by a hint
        # (a call may LEAVE later than it was asked: the bucket makes it
        # wait)
        asked = [(t, n) for t, n in r.demand_t if 0.0 <= t < 270.0]
        assert len(asked) > 50
        assert all(n == 1 for _t, n in asked)


# ======================================================================
# D. ROUND TRIPS OF THE CALLS THE PROCESS ALREADY MAKES
# ======================================================================
class TestRequestRtt:

    @pytest.mark.parametrize("path, want", [
        ("/v1/order/E49PEGF015P2", "GET /v1/order/*"),
        ("/v1/orders/open", "GET /v1/orders/open"),
        ("/v1/markets/cpc-btc-updown-5m-2026-12-04-1505z/book",
         "GET /v1/markets/*/book"),
        ("/v1/portfolio/positions?cursor=abc123", "GET /v1/portfolio/"
                                                  "positions"),
        ("/v1/account/balances", "GET /v1/account/balances")])
    def test_the_path_is_logged_as_a_shape(self, path, want):
        assert RUN.RequestRtt.shape("GET", path) == want

    def test_it_measures_what_passes_the_door_and_adds_nothing(
            self, monkeypatch):
        rtt = RUN.RequestRtt()
        monkeypatch.setattr(T, "REQUEST_OBSERVER", rtt.note)
        http = FakeHTTP()
        t = T.PmusTransport(market_slug=SLUG, http=http,
                            limiter=T.RateLimiter(sleep_fn=lambda s: None))
        t.open_orders()
        t.open_orders()
        t.positions()
        rep = rtt.report()
        assert rep["label"] == "MEASURED" and rep["calls_measured"] == 3
        assert rep["by_call"]["GET /v1/orders/open"]["n"] == 2
        assert rep["by_call"]["GET /v1/portfolio/positions"]["failed"] == 0
        assert len(http.calls) == 3               # not one call more
        assert SLUG not in json.dumps(rep)

    def test_nothing_measured_is_said_as_nothing_made(self):
        rep = RUN.RequestRtt().report()
        assert rep["calls_measured"] == 0
        assert "made none" in rep["note"]
