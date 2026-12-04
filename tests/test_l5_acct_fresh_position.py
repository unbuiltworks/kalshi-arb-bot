"""FRESH VENUE POSITION before refusing a BTC5m window (2026-12-04, 1510z).

Live 15:16:03Z: the account service held a stale mid-window snapshot of
cpc-btc-updown-5m-2026-12-04-1510z (UP 0.05) while the BTC5m fills were
UP 0.48 / DOWN 0.48 (venue net 0, after a late DOWN fill landed while the
other strategy was cancelling). It refused NET_FILLS_NE_NET_POSITION and
BTC5m was blocked until the post-settlement attestor. Here the runner
makes ONE fresh position read for that market and judges against it.
"""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_live_execution as E
from src import l5_pmus_live_runner as R

M = "cpc-btc-updown-5m-2026-12-04-1510z"
OTHER = "cpc-btc-updown-5m-2026-12-04-1505z"
SPORT = "aec-atp-timleg-karpol-2026-11-25"
T_UP = "2026-12-04T15:12:40.100000000Z"
T_DN_LATE = "2026-12-04T15:14:59.900000000Z"   # E49TRJHG15P1, while cancelling


def adopted(tmp_path, market=M, up="0.05", dn="0"):
    s = E.InventoryStore(str(tmp_path / "inv.json"))
    rows = {}
    if D(up):
        rows["%s|UP" % market] = up
    if D(dn):
        rows["%s|DOWN" % market] = dn
    s.adopt_venue_position(market, rows, why="test")
    return s


def feed(market=M, up="0.48", dn="0.48"):
    return [{"market": market, "venue_order_id": "U1", "side": "UP",
             "filled_qty": up, "price": "0.50"},
            {"market": market, "venue_order_id": "E49TRJHG15P1",
             "side": "DOWN", "filled_qty": dn, "price": "0.46"},
            {"market": market, "venue_order_id": "Z0", "side": "UP",
             "filled_qty": "0", "price": "0.40"}]


def orders(market=M, up="0.48", dn="0.48"):
    def row(cum, avg, t, **kw):
        r = {"marketSlug": market, "cumQuantity": cum, "leavesQuantity": "0",
             "state": "ORDER_STATE_FILLED", "avgPx": {"value": avg},
             "lastTransactTime": t}
        r.update(kw)
        return r
    return {"U1": row(up, "0.50", T_UP),
            "E49TRJHG15P1": row(dn, "0.54", T_DN_LATE),
            "Z0": row("0", "0.40", T_UP, state="ORDER_STATE_CANCELED")}


def activity(up="0.48", dn="0.48"):
    def tr(tid, ours, qty, side):
        mine = {"order": {"id": ours, "outcomeSide": side},
                "lastShares": qty}
        them = {"order": {"id": "x" + tid}, "lastShares": qty}
        return {"type": "activity_type_trade", "trade": {
            "id": tid, "marketSlug": M, "transactTime": T_UP,
            "aggressorExecution": mine, "passiveExecution": them,
            "isAggressor": True}}
    return [tr("t1", "U1", up, "OUTCOME_SIDE_YES"),
            tr("t2", "E49TRJHG15P1", dn, "OUTCOME_SIDE_NO")]


def pos_row(market=M, bought="0.48", sold="0.48",
            t="2026-12-04T15:15:30.000000000Z", **kw):
    r = {"marketSlug": market, "qtyBought": bought, "qtySold": sold,
         "updateTime": t, "positionId": "p1"}
    r.update(kw)
    return r


class Venue:
    """Our transport: orders, ONE positions read, activity."""

    def __init__(self, rows, positions=None, *, on_position=None,
                 pos_error=None):
        self.rows = rows
        self.positions_doc = [] if positions is None else positions
        self.on_position = on_position
        self.pos_error = pos_error
        self.asked, self.pos_reads = [], 0

    def order(self, vid):
        self.asked.append(vid)
        return json.loads(json.dumps(self.rows[vid]))

    def positions(self):
        self.pos_reads += 1
        if self.on_position:
            self.on_position(self)
        if self.pos_error:
            raise self.pos_error
        return self.positions_doc

    def request(self, verb, path):
        assert verb == "GET" and path.startswith("/v1/portfolio/activities")
        return {"activities": activity(), "eof": True}


@pytest.fixture
def wired(monkeypatch):
    import urllib.request as UR
    box = {"doc": {"readable": True, "orders": feed()}}

    class Resp:
        def read(self):
            return json.dumps(box["doc"]).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(UR, "urlopen", lambda url, timeout=0: Resp())
    monkeypatch.setattr(R, "emit", lambda k, d: None)
    monkeypatch.setenv(R.BTC5M_FILLS_URL_ENV, "http://btc5m/btc5m_fills")
    return box


def run(s, v, market=M):
    class Shell:
        store = s
    return R.Runner.attest_other_strategy_cost(Shell(), market, v)


def snap(s):
    return (dict(s.state.get("positions") or {}),
            dict(s.state.get("leg_cost") or {}),
            list(s.state.get("leg_cost_basis_unknown") or []))


# ------------------------------------------------------------ the replay
def test_1510z_replay_attests_at_first_attempt_with_fresh_read(
        tmp_path, wired):
    """Stale UP 0.05 snapshot; fills 0.48/0.48; venue row absent (net 0)."""
    s = adopted(tmp_path)
    v = Venue(orders(), positions=[])
    got = run(s, v)
    assert got["attested"] is True, got
    assert v.pos_reads == 1
    assert got["venue_position_fresh"]["UP"] == "0"
    assert D(got["venue_position_fresh"]["stale_snapshot"]["UP"]) == D("0.05")
    assert s.position(M, "UP") == D("0.48")
    assert s.position(M, "DOWN") == D("0.48")
    assert not [k for k in s.state["leg_cost_basis_unknown"]
                if k.startswith(M)]


def test_1510z_replay_with_a_present_zero_row(tmp_path, wired):
    s = adopted(tmp_path)
    got = run(s, Venue(orders(), positions=[pos_row()]))
    assert got["attested"] is True, got


def test_1525z_shape_stale_down_snapshot_fresh_net_zero(tmp_path, wired):
    """1525z: snapshot DOWN 0.03, fills 0.32/0.32, venue net already 0."""
    wired["doc"] = {"readable": True, "orders": feed(up="0.32", dn="0.32")}
    s = adopted(tmp_path, up="0", dn="0.03")
    v = Venue(orders(up="0.32", dn="0.32"), positions=[])
    v.request = lambda verb, path: {"activities": activity("0.32", "0.32"),
                                    "eof": True}
    got = run(s, v)
    assert got["attested"] is True, got


def test_netted_residual_fresh_row(tmp_path, wired):
    """Fresh DOWN 0.02 row explains gross 0.48 / 0.50."""
    wired["doc"] = {"readable": True, "orders": feed(dn="0.50")}
    s = adopted(tmp_path)
    v = Venue(orders(dn="0.50"),
              positions=[pos_row(bought="0.48", sold="0.50")])
    v.request = lambda verb, path: {"activities": activity("0.48", "0.50"),
                                    "eof": True}
    got = run(s, v)
    assert got["attested"] is True, got
    assert got["venue_position_fresh"]["DOWN"] == "0.02"


def test_no_fresh_read_when_snapshot_already_agrees(tmp_path, wired):
    wired["doc"] = {"readable": True, "orders": feed(dn="0.50")}
    s = adopted(tmp_path, up="0", dn="0.02")
    v = Venue(orders(dn="0.50"))
    v.request = lambda verb, path: {"activities": activity("0.48", "0.50"),
                                    "eof": True}
    got = run(s, v)
    assert got["attested"] is True, got
    assert v.pos_reads == 0


# ------------------------------------------------------------ refusals
def _refused(s, v, why):
    before = snap(s)
    got = run(s, v)
    assert got["attested"] is False, got
    assert str(got.get("fresh_position_refusal", "")).startswith(why), got
    assert got["netted_refusal"] == "NET_FILLS_NE_NET_POSITION"
    assert snap(s) == before
    return got


def test_fresh_read_still_mismatched(tmp_path, wired):
    s = adopted(tmp_path)
    before = snap(s)
    got = run(s, Venue(orders(), positions=[pos_row(sold="0.40")]))
    assert got["attested"] is False
    assert got["netted_refusal"] == "NET_FILLS_NE_NET_POSITION"
    assert snap(s) == before


def test_fresh_read_unreadable(tmp_path, wired):
    _refused(adopted(tmp_path),
             Venue(orders(), pos_error=ConnectionError("x")),
             "FRESH_POSITION_UNREADABLE")


def test_fresh_read_row_without_halves(tmp_path, wired):
    _refused(adopted(tmp_path),
             Venue(orders(), positions=[{"marketSlug": M,
                                         "netPosition": "0",
                                         "updateTime": T_DN_LATE}]),
             "FRESH_POSITION_UNREADABLE")


def test_fresh_read_timeout(tmp_path, wired, monkeypatch):
    import threading
    monkeypatch.setattr(R, "FRESH_POSITION_TIMEOUT_S", 0.05)
    gate = threading.Event()
    v = Venue(orders(), positions=[], on_position=lambda _v: gate.wait(2))
    _refused(adopted(tmp_path), v, "FRESH_POSITION_TIMEOUT")
    gate.set()


def test_fill_arrives_between_reads(tmp_path, wired):
    def late(v):
        v.rows["E49TRJHG15P1"]["lastTransactTime"] = \
            "2026-12-04T15:15:40.000000000Z"
    _refused(adopted(tmp_path), Venue(orders(), positions=[],
                                      on_position=late),
             "FRESH_ORDERS_CHANGED_ACROSS_READ")


def test_stale_position_row(tmp_path, wired):
    _refused(adopted(tmp_path),
             Venue(orders(), positions=[pos_row(
                 t="2026-12-04T15:14:00.000000000Z")]),
             "FRESH_POSITION_STALE")


def test_position_row_without_time(tmp_path, wired):
    r = pos_row()
    r.pop("updateTime")
    _refused(adopted(tmp_path), Venue(orders(), positions=[r]),
             "FRESH_POSITION_TIME_UNREADABLE")


def test_absent_row_with_unmatched_gross(tmp_path, wired):
    wired["doc"] = {"readable": True, "orders": feed(dn="0.40")}
    _refused(adopted(tmp_path), Venue(orders(dn="0.40"), positions=[]),
             "FRESH_POSITION_ABSENT_BUT_GROSS_UNMATCHED")


def test_foreign_account_position(tmp_path, wired):
    _refused(adopted(tmp_path),
             Venue(orders(), positions=[pos_row(accountId="someone-else")]),
             "FRESH_POSITION_NOT_OUR_ACCOUNT")


def test_two_rows_for_the_market(tmp_path, wired):
    _refused(adopted(tmp_path),
             Venue(orders(), positions=[pos_row(), pos_row()]),
             "FRESH_POSITION_AMBIGUOUS")


def test_non_terminal_order(tmp_path, wired):
    o = orders()
    o["E49TRJHG15P1"].update(state="ORDER_STATE_PARTIALLY_FILLED",
                             leavesQuantity="0.02")
    v = Venue(o, positions=[])
    _refused(adopted(tmp_path), v, "FRESH_ORDER_NOT_TERMINAL")
    assert v.pos_reads == 0


def test_order_in_wrong_market(tmp_path, wired):
    o = orders()
    o["U1"]["marketSlug"] = OTHER
    v = Venue(o, positions=[])
    got = run(adopted(tmp_path), v)
    assert got["attested"] is False
    assert got["fresh_position_refusal"].startswith(
        "FRESH_ORDER_NOT_IN_MARKET")


def test_fresh_row_is_for_another_market_only(tmp_path, wired):
    """A row for another window is not ours to judge: treated as absent
    for THIS market and accepted only because gross is matched."""
    s = adopted(tmp_path)
    got = run(s, Venue(orders(), positions=[pos_row(market=OTHER,
                                                    sold="0")]))
    assert got["attested"] is True


def test_activity_ownership_still_required(tmp_path, wired):
    s = adopted(tmp_path)
    v = Venue(orders(), positions=[])
    v.request = lambda verb, path: {"activities": [], "eof": True}
    got = run(s, v)
    assert got["attested"] is False
    assert got["netted_refusal"].startswith("ORDER_NOT_IN_OUR_ACTIVITY")


def test_store_ignores_fresh_position_outside_scope(tmp_path):
    """Sports: the store never honours a fresh position; identical result."""
    from tests.test_l5_sports_ownership_attestation import (
        BOL, fills_rows, venue_orders)
    a = E.InventoryStore(str(tmp_path / "a.json"))
    b = E.InventoryStore(str(tmp_path / "b.json"))
    for s in (a, b):
        s.adopt_venue_position(BOL, {"%s|UP" % BOL: "4"}, why="test")
    x = a.attest_other_strategy_cost(BOL, fills_rows(BOL),
                                     venue_orders(BOL), source="T")
    y = b.attest_other_strategy_cost(
        BOL, fills_rows(BOL), venue_orders(BOL), source="T",
        fresh_position={"UP": "0", "DOWN": "0"})
    assert x == y and x["attested"] is False
    assert snap(a) == snap(b)


# ------------------------------------------------------- sports parity
def test_sports_market_makes_no_position_read_and_same_decision(
        tmp_path, monkeypatch):
    import urllib.request as UR
    from tests.test_l5_sports_ownership_attestation import (
        BOL, GEN, sports_doc, venue_orders)
    monkeypatch.setattr(R, "emit", lambda k, d: None)
    monkeypatch.setenv("L5_SPORTS_FILLS_URL", "http://sports/fills")
    monkeypatch.setenv("L5_SPORTS_ATTEST_FLOOR_UTC_DAY", "2026-11-22")

    class Resp:
        def read(self):
            return json.dumps(sports_doc()).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(UR, "urlopen", lambda url, timeout=0: Resp())
    for mk, held, side in ((BOL, "4", "UP"), (GEN, "4", "DOWN")):
        rows = venue_orders(mk)
        v = Venue(rows, positions=[{"marketSlug": mk, "qtyBought": "0",
                                    "qtySold": "0", "updateTime": T_UP}])
        s = E.InventoryStore(str(tmp_path / ("%s.json" % mk)))
        s.adopt_venue_position(mk, {"%s|%s" % (mk, side): held}, why="t")
        got = run(s, v, market=mk)
        assert v.pos_reads == 0
        assert "fresh_position_refusal" not in got
        assert "venue_position_fresh" not in got
        # identical to the unchanged store path with no fresh argument
        s2 = E.InventoryStore(str(tmp_path / ("%s.2.json" % mk)))
        s2.adopt_venue_position(mk, {"%s|%s" % (mk, side): held}, why="t")
        from tests.test_l5_sports_ownership_attestation import fills_rows
        ref = s2.attest_other_strategy_cost(
            mk, fills_rows(mk), rows,
            source="SPORTS_LEDGER_FILLS_CONFIRMED_BY_VENUE_ORDER_READS")
        strip = lambda d: {k: v for k, v in d.items() if k not in ("t",
                                                                   "labels")}
        assert strip(got) == strip(ref)
    assert v.positions_doc  # a row existed and was never read


# ------------------------------------------- bounded worker and re-reads
def test_repeated_timeouts_keep_one_worker_and_one_position_request(
        tmp_path, wired, monkeypatch):
    """Five attempts while the first position read hangs: one worker, one
    position request, every later attempt fails closed as BUSY."""
    import threading
    monkeypatch.setattr(R, "FRESH_POSITION_TIMEOUT_S", 0.05)
    gate = threading.Event()
    v = Venue(orders(), positions=[pos_row()],
              on_position=lambda _v: gate.wait(5))
    s = adopted(tmp_path)
    before = snap(s)
    base_threads = threading.active_count()
    whys = []
    for _ in range(5):
        got = run(s, v)
        assert got["attested"] is False
        whys.append(got.get("fresh_position_refusal"))
        assert threading.active_count() <= base_threads + 1
    assert whys[0] == "FRESH_POSITION_TIMEOUT"
    assert whys[1:] == ["FRESH_POSITION_WORKER_BUSY"] * 4
    assert v.pos_reads == 1
    assert snap(s) == before
    # the hung worker finally returns a row that WOULD attest: it must not
    # be reused -- the next attempt makes its own read.
    gate.set()
    for _ in range(100):
        if not R._FRESH_WORKER_LOCK.locked():
            break
        threading.Event().wait(0.01)
    assert not R._FRESH_WORKER_LOCK.locked()
    v.on_position = None
    got = run(s, v)
    assert got["attested"] is True, got
    assert v.pos_reads == 2


def test_timed_out_result_is_never_reused(tmp_path, wired, monkeypatch):
    import threading
    monkeypatch.setattr(R, "FRESH_POSITION_TIMEOUT_S", 0.05)
    gate = threading.Event()
    v = Venue(orders(), positions=[pos_row()],
              on_position=lambda _v: gate.wait(5))
    s = adopted(tmp_path)
    assert run(s, v)["fresh_position_refusal"] == "FRESH_POSITION_TIMEOUT"
    gate.set()
    for _ in range(100):
        if not R._FRESH_WORKER_LOCK.locked():
            break
        threading.Event().wait(0.01)
    # the late worker filled ITS box only; the next attempt now reads a
    # mismatched row and must refuse on that, not attest on the old one.
    v.on_position = None
    v.positions_doc = [pos_row(sold="0.40")]
    got = run(s, v)
    assert got["attested"] is False
    assert v.pos_reads == 2


def test_order_rereads_are_time_bounded(tmp_path, wired, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(R.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(R, "FRESH_REREAD_BUDGET_S", 1.0)

    class Slow(Venue):
        def order(self, vid):
            out = super().order(vid)
            if self.pos_reads:            # only the re-reads are slow
                clock["t"] += 2.0
            return out
    v = Slow(orders(), positions=[pos_row()])
    _refused(adopted(tmp_path), v, "FRESH_REREAD_BUDGET_EXCEEDED")
