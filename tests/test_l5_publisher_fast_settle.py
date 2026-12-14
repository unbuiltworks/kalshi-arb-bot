"""Publisher fast settle (live 2026-12-14, BTC5m campaign from 1900z).

1. NEVER-SENT FEED ROWS (`L5_BTC5M_FEED_SKIP_NEVER_SENT`). The BTC5m lane's
   pre-send book check closes an order row CANCELLED with nothing filled
   before it is POSTed, so the row has no venue order id. With such a row in
   the fills feed:
     19:05:41 1900z  L5_OTHER_STRATEGY_COST  FILL_ID_MISSING_OR_REPEATED
                     L5_BTC5M_HELD_FEED_SETTLE_REFUSED
                         FEED_ORDER_ID_MISSING_OR_REPEATED
                     -> booked at the $1 bound; the lane refused
                        UNRESOLVED_COST_BASIS:1 19:05:44-19:07:58 until the
                        venue attestor restated it at 19:07:59.
     19:10:40-     1905z/1910z/1915z  L5_BTC5M_DISCOVERY_REFUSED
                     FEED_ORDER_ID_MISSING_OR_REPEATED every ~11 s: never
                     booked; the lane failed 1905z NOT_IN_THE_ACCOUNT_LEDGER.
   Slow path (switch off) is reproduced exactly; fast path (switch on) books
   at settlement with the same figure, and every other refusal still holds.

2. POSITION-MISMATCH REFRESH (`L5_POSITION_MISMATCH_REFRESH_S`). The book a
   snapshot compares with the journal's fills is refreshed only by the
   5-minute disarmed soak read; while a mismatch stands the read and the
   journal's short pass fall due sooner. Off: unchanged.
"""
from __future__ import annotations

import collections
import io
import json
import urllib.request as UR
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import l5_account_journal as AJ
from src import l5_live_execution as LX
from src import l5_pmus_live_runner as R
from src import l5_venue_cost_attestation as VCA

from tests.test_l5_btc5m_ledger_discovery import (M, UP_HEAVY, feed, store,
                                                  _Hook, _T)
from tests.test_l5_btc5m_held_feed_settlement import (_Shell, _Venue, _rep,
                                                      held)
from tests.test_l5_sports_feed_settlement import venue_orders, res


NEVER_SENT = {"client_order_id": "b5m-presend-abort", "venue_order_id": None,
              "market": M, "side": "UP", "price": "0.40",
              "filled_qty": "0", "filled_cost": "0", "state": "CANCELLED"}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(VCA, "SETTLE_AGE_S", 0.0)
    monkeypatch.delenv(LX.InventoryStore.ACCEPT_BOUND_ENV, raising=False)
    monkeypatch.setenv(LX.BTC5M_SETTLE_FLOOR_ENV, "2026-12-03")
    monkeypatch.delenv(R.BTC5M_FEED_SKIP_NEVER_SENT_ENV, raising=False)
    monkeypatch.delenv(AJ.MISMATCH_REFRESH_ENV, raising=False)


@pytest.fixture
def seen(monkeypatch):
    out = []
    monkeypatch.setattr(R, "emit", lambda k, d: out.append((k, d)))
    monkeypatch.setenv(R.BTC5M_SETTLE_ENV, "1")
    return out


def _serve(monkeypatch, doc):
    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(UR, "urlopen",
                        lambda url, timeout=0: _Resp(json.dumps(doc).encode()))
    monkeypatch.setenv(R.BTC5M_FILLS_URL_ENV, "http://btc5m/fills.json")


def _doc_with(rows, *extra):
    doc = feed(rows)
    for o in doc["orders"]:
        o["side"] = {"YES": "UP", "NO": "DOWN"}[o["side"]]
    doc["orders"].extend(dict(e) for e in extra)
    return doc


# ------------------------------------------------------------ the filter

def test_filter_off_returns_the_same_document():
    doc = _doc_with(UP_HEAVY, NEVER_SENT)
    out, dropped = R.btc5m_feed_without_never_sent(doc)
    assert out is doc and dropped == []


@pytest.mark.parametrize("row,dropped", [
    (NEVER_SENT, True),
    (dict(NEVER_SENT, venue_order_id=""), True),
    (dict(NEVER_SENT, state="cancelled"), True),
    (dict(NEVER_SENT, filled_qty="0.00", filled_cost="0E-8"), True),
    # anything that could carry economics, or is unreadable, is KEPT
    (dict(NEVER_SENT, state="UNCERTAIN"), False),      # sent, id unknown
    (dict(NEVER_SENT, state="NEW"), False),
    (dict(NEVER_SENT, state="FILLED"), False),
    (dict(NEVER_SENT, filled_qty="0.01"), False),
    (dict(NEVER_SENT, filled_cost="0.004"), False),
    (dict(NEVER_SENT, filled_qty=None), False),
    (dict(NEVER_SENT, filled_cost="x"), False),
    (dict(NEVER_SENT, filled_qty="NaN"), False),
    (dict(NEVER_SENT, filled_qty=False), False),
    (dict(NEVER_SENT, venue_order_id="EAV5J6A016TP"), False),
])
def test_filter_drops_only_rows_that_were_never_sent(monkeypatch, row,
                                                     dropped):
    monkeypatch.setenv(R.BTC5M_FEED_SKIP_NEVER_SENT_ENV, "1")
    doc = _doc_with(UP_HEAVY, row)
    out, gone = R.btc5m_feed_without_never_sent(doc)
    assert (len(out["orders"]) == len(UP_HEAVY)) is dropped
    assert bool(gone) is dropped
    assert len(doc["orders"]) == len(UP_HEAVY) + 1      # input untouched


@pytest.mark.parametrize("val", ["", "0", "true", "ON", "yes"])
def test_filter_switch_is_exactly_one(monkeypatch, val):
    monkeypatch.setenv(R.BTC5M_FEED_SKIP_NEVER_SENT_ENV, val)
    doc = _doc_with(UP_HEAVY, NEVER_SENT)
    assert R.btc5m_feed_without_never_sent(doc)[0] is doc


# --------------------------------- 1900z: held at the bound, at settlement

def _settle_1900z_shape(tmp_path, monkeypatch, *extra):
    """The settlement sweep's order for one held market: attestation, the
    held-at-bound feed form, then the ordinary settlement (the bound)."""
    doc = _doc_with(UP_HEAVY, *extra)
    _serve(monkeypatch, doc)
    orders = venue_orders(UP_HEAVY, M)
    for o in orders.values():
        o["lastTransactTime"] = "2026-12-03T22:49:20.000000000Z"
    s = held(tmp_path, up="0.02")                 # stale mid-window snapshot

    class Shell(_Shell):
        attest_other_strategy_cost = R.Runner.attest_other_strategy_cost
    sh = Shell(s)
    att = sh.attest_other_strategy_cost(M, _Venue(orders))
    out = sh.settle_btc5m_held_from_feed(M, _rep("1"))
    if out is None:
        out = s.retire_settled_market(M, yes_value=D(1),
                                      resolution=res(M, "1"))
    assert out["retired"] is True
    return s, att, sh


def test_slow_path_reproduced_switch_off(tmp_path, seen, monkeypatch):
    s, att, sh = _settle_1900z_shape(tmp_path, monkeypatch, NEVER_SENT)
    assert att["attested"] is False
    assert att["reason"] == "FILL_ID_MISSING_OR_REPEATED"
    assert sh.stats[
        "btc5m_held_feed_refused:FEED_ORDER_ID_MISSING_OR_REPEATED"] == 1
    # booked at the $1 bound: every account-wide reader refuses
    assert s.unresolved_bound()["count"] == 1
    assert s.state["retired_markets"][M]["pnl_provenance"] == \
        VCA.UPPER_BOUND


def test_fast_path_switch_on_books_the_feed_result(tmp_path, seen,
                                                   monkeypatch):
    monkeypatch.setenv(R.BTC5M_FEED_SKIP_NEVER_SENT_ENV, "1")
    s, att, sh = _settle_1900z_shape(tmp_path, monkeypatch, NEVER_SENT)
    assert att["never_sent_skipped"] == ["b5m-presend-abort"]
    r = s.state["retired_markets"][M]
    assert r["pnl_provenance"] == LX.InventoryStore.SIBLING_FEED_SETTLEMENT
    assert s.unresolved_bound()["count"] == 0


def test_fast_path_figure_equals_a_feed_without_the_row(tmp_path, seen,
                                                        monkeypatch):
    """Dropping the row moves WHEN the result is known, never WHAT it is."""
    monkeypatch.setenv(R.BTC5M_FEED_SKIP_NEVER_SENT_ENV, "1")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a, _, _ = _settle_1900z_shape(tmp_path / "a", monkeypatch, NEVER_SENT)
    b, _, _ = _settle_1900z_shape(tmp_path / "b", monkeypatch)
    pa = D(str(a.state["retired_markets"][M]["settlement_pnl"]))
    pb = D(str(b.state["retired_markets"][M]["settlement_pnl"]))
    assert pa == pb == D("0.0380")


@pytest.mark.parametrize("row,reason", [
    (dict(NEVER_SENT, state="UNCERTAIN"), "FILL_ID_MISSING_OR_REPEATED"),
    (dict(NEVER_SENT, filled_qty="0.01", filled_cost="0.004"),
     "FILL_ID_MISSING_OR_REPEATED"),
])
def test_switch_on_a_row_that_may_carry_a_fill_still_books_the_bound(
        tmp_path, seen, monkeypatch, row, reason):
    monkeypatch.setenv(R.BTC5M_FEED_SKIP_NEVER_SENT_ENV, "1")
    s, att, sh = _settle_1900z_shape(tmp_path, monkeypatch, row)
    assert att["attested"] is False and att["reason"] == reason
    assert s.unresolved_bound()["count"] == 1          # fail closed


# ------------------------------- 1905z: never held, booked by discovery

def _discover(tmp_path, monkeypatch, *extra):
    _serve(monkeypatch, _doc_with(UP_HEAVY, *extra))
    h = _Hook(store(tmp_path))
    h.discover_btc5m_settlements(_T(UP_HEAVY))
    return h


def test_discovery_slow_path_switch_off(tmp_path, seen, monkeypatch):
    h = _discover(tmp_path, monkeypatch, NEVER_SENT)
    assert M not in (h.store.state.get("retired_markets") or {})
    assert ("L5_BTC5M_DISCOVERY_REFUSED",
            {"market": M, "reason": "FEED_ORDER_ID_MISSING_OR_REPEATED"}) \
        in seen


def test_discovery_fast_path_switch_on(tmp_path, seen, monkeypatch):
    monkeypatch.setenv(R.BTC5M_FEED_SKIP_NEVER_SENT_ENV, "1")
    h = _discover(tmp_path, monkeypatch, NEVER_SENT)
    r = h.store.state["retired_markets"][M]
    assert D(str(r["settlement_pnl"])) == D("0.0380")
    assert h.stats["btc5m_discovery_never_sent_skipped"] == 1
    assert h.accounted == [M]


def test_discovery_switch_on_keeps_an_uncertain_row_refusing(
        tmp_path, seen, monkeypatch):
    monkeypatch.setenv(R.BTC5M_FEED_SKIP_NEVER_SENT_ENV, "1")
    h = _discover(tmp_path, monkeypatch, dict(NEVER_SENT, state="UNCERTAIN"))
    assert M not in (h.store.state.get("retired_markets") or {})


# ------------------------------------------- position-mismatch refresh

@pytest.mark.parametrize("raw,want", [
    (None, None), ("", None), ("x", None), ("0", None), ("-5", None),
    ("nan", None), ("inf", None), ("30", 30.0), ("1", 15.0),
    ("999", AJ.INCREMENTAL_REFRESH_S)])
def test_mismatch_refresh_parsing(raw, want):
    env = {} if raw is None else {AJ.MISMATCH_REFRESH_ENV: raw}
    assert AJ.mismatch_refresh_s(env) == want


def _journal():
    return SimpleNamespace(corrupt=None, cursor={"full_pass_utc": "x"},
                           ingest=lambda rows, now: {"appended": 0,
                                                     "revisions": 0},
                           note_pass=lambda **kw: None, events=[])


def test_short_pass_cadence(monkeypatch):
    monkeypatch.setattr(AJ.CBA, "walk_activities", lambda *a, **k: {
        "ended": "no_cursor", "rows": [], "pages": 1})
    ing = AJ.Ingest()
    ing.last_full_mono = 0.0
    j = _journal()
    assert "pass" in ing.step(j, object(), 1000.0)
    # default: the next short pass waits INCREMENTAL_REFRESH_S
    assert ing.step(j, object(), 1030.0)["idle"] == "FRESH"
    # a standing mismatch with the switch at 30 s: due at +30 s
    ing.incremental_s = 30.0
    assert "pass" in ing.step(j, object(), 1031.0)
    ing.incremental_s = None
    assert ing.step(j, object(), 1070.0)["idle"] == "FRESH"


class _Pub:
    def __init__(self, since):
        self._mismatch_since = since
        self.ingest = SimpleNamespace(incremental_s="untouched")


def test_journal_step_sets_cadence_only_while_mismatched(monkeypatch):
    monkeypatch.setattr(AJ, "mode", lambda: AJ.MODE_PUBLISH)
    calls = []

    class Ing:
        incremental_s = None
        on_pass_start = object()

        def step(self, journal, transport, now):
            calls.append(self.incremental_s)
            return {"idle": "PACED"}
    pub = SimpleNamespace(_mismatch_since=None, ingest=Ing(), journal=None,
                          _rebuilt_at=1e18)
    runner = SimpleNamespace(_account_journal=pub, transport=None)
    AJ.step(runner, 10.0)                              # switch off
    pub._mismatch_since = 5.0
    AJ.step(runner, 11.0)                              # off, mismatched
    monkeypatch.setenv(AJ.MISMATCH_REFRESH_ENV, "30")
    AJ.step(runner, 12.0)                              # on, mismatched
    pub._mismatch_since = None
    AJ.step(runner, 13.0)                              # on, agreed
    assert calls == [None, None, 30.0, None]


class _Tr:
    armed = False
    market_slug = "cpc-btc-updown-15m-2026-12-14-1900z"
    limiter = None

    def __init__(self):
        self.reads = 0

    def positions(self):
        self.reads += 1
        return []

    def open_orders(self):
        return []


class _Store:
    def orders_uncertain(self):
        return None

    def reconcile_from_venue(self, pos, oo):
        return {"reconciled": True}

    def realized_today(self):
        return D(0)


class _Rec:
    reconcile_if_needed = R.Runner.reconcile_if_needed

    def __init__(self, since):
        self.transport, self.store = _Tr(), _Store()
        self.reconciled, self.last_reconcile_t = True, 1000.0
        self.last_progress_t = 0.0
        self._account_journal = SimpleNamespace(_mismatch_since=since)

    def orders_stalled_for_s(self, now):
        return 0.0


@pytest.fixture
def no_soak(monkeypatch):
    monkeypatch.setattr(R, "SOAK_RECONCILE_S", 300.0)
    seen = []
    monkeypatch.setattr(R, "emit", lambda k, d: seen.append((k, d)))
    return seen


def test_reconcile_off_waits_for_the_soak_read(no_soak):
    r = _Rec(since=900.0)
    r.reconcile_if_needed(1031.0)
    assert r.transport.reads == 0                      # today's 300 s
    r.reconcile_if_needed(1300.0)
    assert r.transport.reads == 1
    assert no_soak[-1][1]["trigger"] == "SOAK_PERIODIC"


def test_reconcile_on_reads_sooner_while_mismatched(no_soak, monkeypatch):
    monkeypatch.setenv(AJ.MISMATCH_REFRESH_ENV, "30")
    r = _Rec(since=900.0)
    r.reconcile_if_needed(1029.0)
    assert r.transport.reads == 0                      # not yet 30 s
    r.reconcile_if_needed(1031.0)
    assert r.transport.reads == 1
    assert no_soak[-1][1]["trigger"] == "JOURNAL_POSITION_MISMATCH"
    r.reconcile_if_needed(1040.0)                      # paced
    assert r.transport.reads == 1


def test_reconcile_on_but_agreed_or_armed_changes_nothing(no_soak,
                                                          monkeypatch):
    monkeypatch.setenv(AJ.MISMATCH_REFRESH_ENV, "30")
    r = _Rec(since=None)
    r.reconcile_if_needed(1100.0)
    assert r.transport.reads == 0
    r2 = _Rec(since=900.0)
    r2.transport.armed = True
    r2.reconcile_if_needed(1100.0)
    assert r2.transport.reads == 0
