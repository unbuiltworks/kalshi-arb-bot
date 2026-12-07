"""Private order stream (PMUS_TWO_SIDED_PRIVATE_WS, default off): it may
prove "unchanged" only while fresh and complete, an event forces the exact
read, silence proves nothing, and it never records a fill. Frames follow
the venue's documentation / SDK types (orderSubscriptionSnapshot with eof,
orderSubscriptionUpdate.execution.order, heartbeat). Offline only."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_private_ws as PWS
try:
    from src import pmus_sports_two_sided as M
    from tests.test_pmus_four_market import A, four  # noqa: F401
    from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
        eng)
except ImportError:
    # BTC5m lineage: the sports engine and its fixtures are not on this
    # branch. The stream's own tests run; the engine-wiring tests skip.
    M = A = None

    @pytest.fixture
    def four():
        pytest.skip("pmus_sports_two_sided is not on this lineage")


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


def row(oid, state="ORDER_STATE_NEW", qty=2, leaves=2, cum=None):
    r = {"id": oid, "marketSlug": "m", "state": state, "quantity": qty,
         "leavesQuantity": leaves}
    if cum is not None:
        r["cumQuantity"] = cum
    return r


def snap(rows, eof=True):
    return {"requestId": "r", "subscriptionType": PWS.SUB_ORDER,
            "orderSubscriptionSnapshot": {"orders": rows, "eof": eof}}


def upd(r, typ="EXECUTION_TYPE_NEW"):
    return {"requestId": "r", "subscriptionType": PWS.SUB_ORDER,
            "orderSubscriptionUpdate": {"execution": {
                "id": "e1", "order": r, "type": typ}}}


@pytest.fixture
def st():
    c = Clock()
    s = PWS.OrderStream(clock=c, stale_s=10.0)
    s.note_connected()
    return s, c


def test_default_off_and_only_subscribe_frames_may_be_sent():
    assert PWS.ON is False and PWS.EXACT_EVERY_S is None
    f = PWS.subscribe_frame()
    assert set(f) == {"subscribe"}
    assert f["subscribe"]["subscriptionType"] == "SUBSCRIPTION_TYPE_ORDER"
    assert PWS.guard_outbound(f) is f
    # 29 Nov production check: the venue answers an application heartbeat
    # with "invalid_message"; it can no longer be sent at all
    for bad in ({"heartbeat": {}}, {"order": {}}, {"cancel": {}},
                {"ping": {}}, {"subscribe": {}, "x": 1}):
        with pytest.raises(RuntimeError):
            PWS.guard_outbound(bad)
    assert PWS.WS_PATH == "/v1/ws/private"
    assert not hasattr(PWS, "IDLE_HEARTBEAT_S")


def _sdk_subscribe(request_id, subscription_type, market_slugs=None):
    """The venue SDK's own construction, copied line for line from
    polymarket_us/websocket/base.py `BaseWebSocket.subscribe` (MIT,
    Polymarket/polymarket-us-python v2.4.1 6fde8f2)."""
    request = {
        "subscribe": {
            "requestId": request_id,
            "subscriptionType": subscription_type,
        }
    }
    if market_slugs:
        request["subscribe"]["marketSlugs"] = market_slugs
    return request


@pytest.mark.parametrize("typ", ["SUBSCRIPTION_TYPE_ORDER",
                                 "SUBSCRIPTION_TYPE_ORDER_SNAPSHOT"])
def test_subscribe_is_byte_identical_to_the_sdk_message(typ):
    import json
    ours = PWS.subscribe_frame(typ, request_id="req-1")
    assert json.dumps(ours) == json.dumps(_sdk_subscribe("req-1", typ))
    assert PWS.SUB_ORDER == "SUBSCRIPTION_TYPE_ORDER"
    assert PWS.SUB_ORDER_SNAPSHOT == "SUBSCRIPTION_TYPE_ORDER_SNAPSHOT"
    auto = PWS.subscribe_frame(typ)["subscribe"]
    assert set(auto) == {"requestId", "subscriptionType"}
    assert isinstance(auto["requestId"], str) and auto["requestId"]
    assert PWS.subscribe_frame(typ)["subscribe"]["requestId"] != \
        auto["requestId"]


def test_the_socket_loop_sends_nothing_but_subscribe_and_protocol_ping():
    """The loop's only application sends go through guard_outbound with a
    subscribe frame, and keep-alive is the websocket protocol's ping."""
    import inspect
    src = inspect.getsource(PWS.OrderStream._run)
    sends = [ln.strip() for ln in src.splitlines() if "ws.send(" in ln]
    assert sends and all("guard_outbound(" in ln for ln in sends)
    assert "heartbeat" not in src.replace("application heartbeat", "")
    assert "ws.ping()" in src and "ping_interval=None" in src


def test_server_heartbeats_are_counted_and_are_not_errors(st):
    s, c = st
    s.ingest(snap([row("o1")]))
    s.ingest({"heartbeat": {}})
    assert s.stats["heartbeats"] == 1 and s.stats["errors"] == 0
    assert s.healthy()


def test_a_protocol_pong_is_liveness_but_never_a_subscription_proof(st):
    s, c = st
    c.t += 30
    s.note_alive()
    assert s.stats["pongs"] == 1 and not s.healthy()   # no snapshot yet
    s.ingest(snap([row("o1")]))
    c.t += 9
    s.note_alive()
    c.t += 9
    assert s.healthy()                    # pong 9 s ago, snapshot 18 s ago


def test_a_stale_snapshot_proves_nothing_even_with_fresh_pongs(st):
    s, c = st
    s.ingest(snap([row("o1")]))
    read = c.t + 1
    for _ in range(9):
        c.t += 5
        s.note_alive()
    assert c.t - 100.0 == 45 and s.healthy()
    assert s.proves_unchanged("o1", "0", read) is True
    c.t += 5
    s.note_alive()                        # alive, snapshot 50 s old
    assert not s.healthy()
    assert s.proves_unchanged("o1", "0", read) is None
    assert s.status()["snapshot_age_s"] == 50.0
    s.ingest(snap([row("o1")]))           # the periodic refresh arrives
    assert s.healthy() and s.proves_unchanged("o1", "0", read) is True


def test_a_refresh_that_drops_or_changes_an_order_forces_the_exact_read(st):
    s, c = st
    s.ingest(snap([row("o1"), row("o2"), row("o3")]))
    read = c.t + 1
    c.t += 2
    assert s.proves_unchanged("o1", "0", read) is True
    c.t += 18
    seen = []
    s.on_event = seen.append
    s.ingest(snap([row("o1"), row("o3", leaves=1, cum=1)]))
    assert sorted(seen) == ["o2", "o3"]
    assert s.stats["snapshot_missing_marked"] == 2
    assert s.proves_unchanged("o1", "0", read) is True
    assert s.proves_unchanged("o2", "0", read) is False     # gone
    assert s.proves_unchanged("o3", "0", read) is False     # differs
    assert s.proves_unchanged("o2", "0", c.t + 1, c.t + 1) is None


def test_persistent_invalid_message_is_rejected_and_proves_nothing(st):
    s, c = st
    for i in range(PWS.REJECT_AFTER):
        assert not s.rejected
        s.ingest({"error": "invalid_message"})
        c.t += 5
    assert s.rejected and not s.healthy()
    assert s.status()["rejected"] is True and \
        s.status()["healthy"] is False
    assert s.proves_unchanged("o1", "0", c.t) is None
    assert s.stats["proved"] == 0 and s.stats["unhealthy"] == 1
    # only a complete snapshot lifts it, and a new connection starts clean
    s.ingest(snap([row("o1")]))
    assert not s.rejected and s.healthy()
    s.ingest({"error": "invalid_message"})
    assert not s.healthy() and not s.rejected       # one error after proof
    for _ in range(3):
        s.ingest({"error": "invalid_message"})
    assert not s.rejected       # a snapshot DID arrive on this connection
    assert not s.healthy()      # ... but nothing is proved until the next
    s.note_disconnected("x")
    s.note_connected()
    assert not s.rejected and s._conn_errors == 0


def test_first_error_frame_and_frame_shapes_are_logged_once_per_connection():
    c = Clock()
    logs = []
    s = PWS.OrderStream(clock=c, stale_s=10.0,
                        log=lambda k, **kw: logs.append((k, kw)))
    s.note_connected()
    s.ingest({"error": "invalid_message", "requestId": "pws-1",
              "detail": {"field": "heartbeat"}})
    s.ingest({"error": "invalid_message"})
    s.ingest(snap([row("o-secret")]))
    s.ingest(snap([row("o-secret")]))
    s.ingest({"heartbeat": {}})
    s.ingest({"heartbeat": {}})
    kinds = [k for k, _ in logs]
    assert kinds.count("private_ws_first_error_frame") == 1
    first = dict(logs[kinds.index("private_ws_first_error_frame")][1])
    assert '"detail": {"field": "heartbeat"}' in first["frame"]
    assert first["conn_id"] == s.conn_id
    shapes = [kw for k, kw in logs if k == "private_ws_frame_shape"]
    assert len(shapes) == 2
    assert shapes[0]["keys"] == ["orderSubscriptionSnapshot", "requestId",
                                 "subscriptionType"]
    assert shapes[0]["subscription_type"] == PWS.SUB_ORDER
    assert "o-secret" not in repr(shapes)            # key names only
    s.note_disconnected("x")
    s.note_connected()
    s.ingest({"error": "invalid_message"})
    assert [k for k, _ in logs].count("private_ws_first_error_frame") == 2
    assert [k for k, _ in logs].count("private_ws_rejected") == 0
    s.ingest({"error": "invalid_message"})
    s.ingest({"error": "invalid_message"})
    s.ingest({"error": "invalid_message"})
    assert [k for k, _ in logs].count("private_ws_rejected") == 1


def test_nothing_is_proved_before_the_snapshot_is_complete(st):
    s, c = st
    assert s.proves_unchanged("o1", "0", c.t) is None
    s.ingest(snap([row("o1")], eof=False))
    c.t += 1
    assert not s.healthy() and s.proves_unchanged("o1", "0", c.t) is None
    s.ingest(snap([row("o2")], eof=True))
    assert s.healthy()


def test_proves_unchanged_only_after_an_exact_read_on_this_connection(st):
    s, c = st
    s.ingest(snap([row("o1")]))
    # last exact read BEFORE the snapshot: what happened between is unknown
    assert s.proves_unchanged("o1", "0", c.t - 5) is None
    assert s.proves_unchanged("o1", "0", None) is None
    c.t += 1
    assert s.proves_unchanged("o1", "0", c.t) is True
    assert s.stats["proved"] == 1


def test_silence_is_never_evidence(st):
    s, c = st
    s.ingest(snap([row("o1")]))
    c.t += 1
    exact = c.t
    assert s.proves_unchanged("o1", "0", exact) is True
    c.t += 10.5                                   # no frame for > STALE_S
    assert s.healthy() is False
    assert s.proves_unchanged("o1", "0", exact) is None
    s.ingest({"heartbeat": {}})                   # a heartbeat is a frame
    assert s.proves_unchanged("o1", "0", exact) is True


def test_an_event_forces_the_exact_read_until_one_is_made(st):
    s, c = st
    s.ingest(snap([row("o1")]))
    c.t += 1
    exact = c.t
    c.t += 1
    woke = []
    s.on_event = woke.append
    s.ingest(upd(row("o1", "ORDER_STATE_PARTIALLY_FILLED", 2, 1),
                 "EXECUTION_TYPE_PARTIAL_FILL"))
    assert woke == ["o1"]
    assert s.proves_unchanged("o1", "0", exact) is False     # dirty
    c.t += 1
    # after the exact read recorded the fill, the stream agrees again
    assert s.proves_unchanged("o1", "1", c.t) is True
    # ... but never with a different filled quantity than the book's
    assert s.proves_unchanged("o1", "0", c.t) is False


@pytest.mark.parametrize("state", [
    "ORDER_STATE_FILLED", "ORDER_STATE_CANCELED", "ORDER_STATE_REJECTED",
    "ORDER_STATE_EXPIRED", "ORDER_STATE_PENDING_CANCEL",
    "ORDER_STATE_PENDING_NEW", "ORDER_STATE_REPLACED", ""])
def test_any_state_but_resting_is_not_unchanged(st, state):
    s, c = st
    s.ingest(snap([row("o1", state)]))
    c.t += 1
    assert s.proves_unchanged("o1", "0", c.t) is False


def test_unknown_order_and_unreadable_quantity_prove_nothing(st):
    s, c = st
    s.ingest(snap([{"id": "o2", "state": "ORDER_STATE_NEW"}]))
    c.t += 1
    assert s.proves_unchanged("o1", "0", c.t) is None        # not listed
    assert s.proves_unchanged("o2", "0", c.t) is None        # no quantity


def test_reconnect_discards_everything_the_old_connection_proved(st):
    s, c = st
    s.ingest(snap([row("o1")]))
    c.t += 1
    exact = c.t
    assert s.proves_unchanged("o1", "0", exact) is True
    s.note_disconnected("x")
    assert s.proves_unchanged("o1", "0", exact) is None
    s.note_connected()
    c.t += 1
    s.ingest(snap([row("o1")]))
    # the order was last read exactly on the OLD connection
    assert s.proves_unchanged("o1", "0", exact) is None
    c.t += 1
    assert s.proves_unchanged("o1", "0", c.t) is True


def test_an_order_missing_from_the_new_snapshot_is_not_assumed_resting(st):
    s, c = st
    s.ingest(snap([row("o1")]))
    s.note_disconnected()
    s.note_connected()
    s.ingest(snap([]))                            # filled while we were away
    c.t += 1
    assert s.proves_unchanged("o1", "0", c.t) is None


def test_an_error_frame_or_unattributable_update_stops_all_proof(st):
    s, c = st
    s.ingest(snap([row("o1")]))
    c.t += 1
    s.ingest({"error": "deadline exceeded", "requestId": "r"})
    assert s.proves_unchanged("o1", "0", c.t) is None
    s.ingest(snap([row("o1")]))
    c.t += 1
    assert s.proves_unchanged("o1", "0", c.t) is True
    s.ingest({"orderSubscriptionUpdate": {"execution": {"id": "e"}}})
    assert s.proves_unchanged("o1", "0", c.t) is None


def test_an_event_that_arrived_during_the_snapshot_wins_over_its_row(st):
    s, c = st
    s.ingest(snap([row("o1")], eof=False))
    s.ingest(upd(row("o1", "ORDER_STATE_FILLED", 2, 0)))
    s.ingest(snap([], eof=True))
    c.t += 1
    assert s.proves_unchanged("o1", "0", c.t) is False


def test_snake_case_and_alias_envelopes_are_read(st):
    s, c = st
    s.ingest({"ordersSnapshot": {"orders": [row("o1", cum=0)], "eof": True}})
    c.t += 1
    assert s.proves_unchanged("o1", "0", c.t) is True
    s.ingest({"orderUpdate": {"execution": {"order": row(
        "o1", "ORDER_STATE_FILLED", 2, 0)}}})
    assert s.proves_unchanged("o1", "0", c.t) is False


# ---------------------------------------------------------------- engine
@pytest.fixture
def live(four, monkeypatch):
    e, v = four
    monkeypatch.setattr(PWS, "ON", True)
    s = PWS.OrderStream(stale_s=10.0)
    s.note_connected()
    e.pws = s
    reads = []
    real = v.status
    v.status = lambda oid: (reads.append(oid), real(oid))[1]
    e.b.m(A)
    e.step_market(A)
    (oid,) = [o for o, r in e.b.m(A)["orders"].items() if r["open"]]
    return e, v, s, oid, reads


def _frame(oid, **kw):
    return row(oid, **kw)


def test_engine_flag_off_never_consults_the_stream(four, monkeypatch):
    e, v = four

    class Boom:
        def proves_unchanged(self, *a, **k):
            raise AssertionError("consulted with the flag off")
    e.pws = Boom()
    e.b.m(A)
    e.step_market(A)
    e.step_market(A)
    assert PWS.ON is False


def test_engine_skips_the_exact_read_only_while_the_stream_proves_it(live):
    e, v, s, oid, reads = live
    e.step_market(A)                              # first exact read
    n = len(reads)
    assert n >= 1
    s.ingest(snap([_frame(oid)]))
    e.step_market(A)       # exact read predates the snapshot: read again
    assert len(reads) == n + 1
    e.step_market(A)
    e.step_market(A)
    assert len(reads) == n + 1                    # proved: no read at all
    assert e._fill_stats()["skipped"] >= 2
    assert e._fill_stats()["list_reads"] == 0     # and no list read either


def test_engine_reads_exactly_on_an_event_and_records_the_fill_from_it(
        live):
    e, v, s, oid, reads = live
    e.step_market(A)
    s.ingest(snap([_frame(oid)]))
    e.step_market(A)
    n = len(reads)
    woke = e._wake.is_set()
    v.orders[oid].update(filled=D("2"), open=False)
    s.on_event = lambda _o: e._wake.set()
    s.ingest(upd(_frame(oid, state="ORDER_STATE_FILLED", leaves=0),
                 "EXECUTION_TYPE_FILL"))
    assert e._wake.is_set() or woke
    mk = e.b.m(A)
    assert D(str(mk["pos"]["YES"])) == 0          # the stream booked nothing
    e.step_market(A)
    assert len(reads) == n + 1                    # the exact read
    assert D(str(mk["pos"]["YES"])) == 2          # recorded from that read


def test_engine_falls_back_to_polling_when_the_stream_is_stale(live,
                                                               monkeypatch):
    e, v, s, oid, reads = live
    e.step_market(A)
    s.ingest(snap([_frame(oid)]))
    e.step_market(A)
    n = len(reads)
    s.note_disconnected("gone")                   # socket down
    e.step_market(A)
    e.step_market(A)
    assert len(reads) == n + 2                    # every pass reads exactly
    # a fill during the outage is found by that polling, not assumed away
    v.orders[oid].update(filled=D("2"), open=False)
    e.step_market(A)
    assert D(str(e.b.m(A)["pos"]["YES"])) == 2


def test_engine_keeps_the_periodic_exact_read(live, monkeypatch):
    e, v, s, oid, reads = live
    e.step_market(A)
    s.ingest(snap([_frame(oid)]))
    e.step_market(A)
    n = len(reads)
    e._exact_at[oid] = time.monotonic() - M.FILL_EXACT_EVERY_S - 1
    e.step_market(A)
    assert len(reads) == n + 1                    # 60 s backstop unchanged


def test_heartbeat_reports_the_stream_only_with_the_flag(live, capsys):
    e, v, s, oid, reads = live
    st = s.status()
    assert st["connected"] and "never records a fill" in st["label"]


def test_only_a_rejected_connection_makes_the_next_try_the_docs_encoding():
    """SDK form first, always. The websocket overview's snake_case /
    numeric form (what the market-data client has sent in production) is
    tried only on the connection after a rejected one, and a snapshot
    returns to the SDK form."""
    try:
        from src import pmus_two_sided_ws as TW
    except ImportError:          # not on the BTC5m lineage
        TW = None
    c = Clock()
    s = PWS.OrderStream(clock=c, stale_s=10.0)
    s.note_connected()
    assert s.encoding == "sdk_camel" and s.status()["encoding"] == "sdk_camel"
    s.ingest({"error": "invalid_message"})
    s.note_disconnected("x")
    s.note_connected()
    assert s.encoding == "sdk_camel"            # an error is not a rejection
    for _ in range(PWS.REJECT_AFTER + 2):
        s.ingest({"error": "invalid_message"})
    assert s.rejected and s.rejected_conns == 1
    s.note_disconnected("rejected")
    s.note_connected()
    assert s.encoding == "docs_snake" and not s.rejected
    f = PWS.subscribe_frame_snake("r1")
    assert f == {"subscribe": {"request_id": "r1", "subscription_type": 1}}
    assert PWS.guard_outbound(f) is f
    if TW is not None:
        assert set(f["subscribe"]) < set(
            TW.subscribe_frame(["a"])["subscribe"])
    for _ in range(PWS.REJECT_AFTER):
        s.ingest({"error": "invalid_message"})
    s.note_disconnected("rejected")
    s.note_connected()
    assert s.encoding == "sdk_camel" and s.rejected_conns == 2
    s.ingest(snap([row("o1")]))
    assert s.rejected_conns == 0 and s.healthy()
    s.note_disconnected("x")
    s.note_connected()
    assert s.encoding == "sdk_camel"
