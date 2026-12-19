"""Session.fees reuses ONLY the commission stated by the venue read that
found the order terminal; everything else is read back as before.

Start latency 2026-12-04: fees() re-read every order through the shared
1.5 rps limiter after the boundary (44 orders -> 1515z started 37.6s late).
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D
from types import SimpleNamespace

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R

M = "cpc-btc-updown-5m-2026-12-04-1510z"
T0 = dt.datetime(2026, 12, 4, 15, 14, 31, tzinfo=dt.timezone.utc)


def vrow(state, cum, qty="1", fee="__absent__", px="0.4500", leaves=None):
    r = {"state": state, "quantity": qty, "cumQuantity": cum,
         "leavesQuantity": leaves if leaves is not None
         else str(D(qty) - D(cum)), "avgPx": {"value": px}}
    if fee != "__absent__":
        r["commissionNotionalTotalCollected"] = fee
    return r


class Venue:
    """Scripted /v1/order rows per venue id (a list = successive reads)."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.reads = []
        self.cancels = []

    def order(self, vid):
        self.reads.append(vid)
        seq = self.script[vid]
        r = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(r, Exception):
            raise r
        return dict(r)

    def cancel(self, vid, market_slug=None):
        self.cancels.append(vid)
        return {}

    def open_orders(self):
        return []

    def positions(self):
        return []


def ledger_path(tmp_path):
    return str(tmp_path / "btc5m" / "ledger.json")


def executor(tmp_path, venue):
    return X.Btc5mExecutor(venue, ledger_path(tmp_path), now_fn=lambda: T0)


def live(ex, tag, side=X.C.UP, qty="1", price="0.45"):
    coid = "%s%s" % (X.COID_PREFIX, tag)
    ex._ledger["orders"][coid] = {
        "client_order_id": coid, "market": M, "side": side, "price": price,
        "qty": qty, "venue_order_id": "V" + tag.upper(), "state": X.LIVE,
        "filled_qty": "0", "filled_cost": "0", "created_at": T0.isoformat(),
        "reason": "STRADDLE_LEG", "slot": 0, "klass": "OPEN",
        "claim_sid": "s1"}
    ex._save_or_halt()
    return coid


def report_fees(ex, venue):
    s = SimpleNamespace(market=M, t=venue, ex=ex)
    venue.reads.clear()
    return R.Session.fees(s)


def test_full_fill_with_stated_fee_is_reused(tmp_path):
    v = Venue({"VA": [vrow("ORDER_STATE_FILLED", "1", fee={"value": "0.0300"})]})
    ex = executor(tmp_path, v)
    live(ex, "a")
    ex.poll()
    out = report_fees(ex, v)
    assert v.reads == []
    assert out["per_order"] == {"VA": "0.0300"}
    assert out["provenance"] == {"VA": "TERMINAL_ORDER_READ"}
    assert out["complete"] is True


def test_explicit_zero_fee_is_evidence(tmp_path):
    v = Venue({"VA": [vrow("ORDER_STATE_CANCELED", "0", fee="0.0000",
                           leaves="0")]})
    ex = executor(tmp_path, v)
    live(ex, "a")
    ex.poll()
    out = report_fees(ex, v)
    assert v.reads == [] and out["per_order"] == {"VA": "0.0000"}


def test_missing_null_or_unparseable_fee_is_read_back(tmp_path):
    v = Venue({
        "VA": [vrow("ORDER_STATE_FILLED", "1"), {"commissionNotionalTotalCollected": "0.01"}],
        "VB": [vrow("ORDER_STATE_FILLED", "1", fee=None), {"commissionNotionalTotalCollected": "0.02"}],
        "VC": [vrow("ORDER_STATE_FILLED", "1", fee="n/a"), {"commissionNotionalTotalCollected": "garbage"}],
    })
    ex = executor(tmp_path, v)
    for t in "abc":
        live(ex, t)
    ex.poll()
    out = report_fees(ex, v)
    assert sorted(v.reads) == ["VA", "VB", "VC"]
    assert out["per_order"] == {"VA": "0.01", "VB": "0.02"}
    assert out["unreadable"] == ["VC"] and out["complete"] is False
    assert out["provenance"] == {"VA": "REPORT_ORDER_READ",
                                 "VB": "REPORT_ORDER_READ",
                                 "VC": "UNREADABLE"}


def test_non_terminal_order_is_read_back_even_with_a_fee(tmp_path):
    v = Venue({"VA": [vrow("ORDER_STATE_PARTIALLY_FILLED", "0.5",
                           fee="0.0100")]})
    ex = executor(tmp_path, v)
    live(ex, "a")
    ex.poll()
    row = ex.orders()[X.COID_PREFIX + "a"]
    assert row["state"] == X.LIVE and "venue_fees_terminal" not in row
    out = report_fees(ex, v)
    assert v.reads == ["VA"]
    assert out["provenance"] == {"VA": "REPORT_ORDER_READ"}


def test_partial_fill_then_terminal_read_without_fee_does_not_reuse_stale(
        tmp_path):
    """A fee stated by an earlier NON-terminal read is never promoted."""
    v = Venue({"VA": [vrow("ORDER_STATE_PARTIALLY_FILLED", "0.5",
                           fee="0.0100"),
                      vrow("ORDER_STATE_FILLED", "1"),
                      {"commissionNotionalTotalCollected": "0.0200"}]})
    ex = executor(tmp_path, v)
    live(ex, "a")
    ex.poll()
    ex.poll()
    row = ex.orders()[X.COID_PREFIX + "a"]
    assert row["state"] == X.FILLED and "venue_fees_terminal" not in row
    out = report_fees(ex, v)
    assert v.reads == ["VA"] and out["per_order"] == {"VA": "0.0200"}


def test_cancelled_with_partial_fill_and_corrected_fee(tmp_path):
    v = Venue({"VA": [vrow("ORDER_STATE_PARTIALLY_FILLED", "0.4",
                           fee="0.0100"),
                      vrow("ORDER_STATE_CANCELED", "0.4", fee="0.0120",
                           leaves="0")]})
    ex = executor(tmp_path, v)
    live(ex, "a")
    ex.poll()
    ex.poll()
    row = ex.orders()[X.COID_PREFIX + "a"]
    assert row["state"] == X.CANCELLED and D(row["filled_qty"]) == D("0.4")
    assert row["venue_fees_terminal"] == "0.0120"
    assert row["venue_fees_corrections"] == [
        {"from": "0.0100", "to": "0.0120",
         "venue_state": "ORDER_STATE_CANCELED"}]
    out = report_fees(ex, v)
    assert v.reads == [] and out["per_order"] == {"VA": "0.0120"}


def test_late_fill_during_cancellation(tmp_path):
    """1510z E49TRJHG15P1: cancel requested, the venue answers FILLED."""
    v = Venue({"VA": [vrow("ORDER_STATE_FILLED", "1", fee="0.0040",
                           px="0.5500")]})   # wire (YES) avg of a DOWN buy
    ex = executor(tmp_path, v)
    live(ex, "a", side=X.C.DOWN)
    rep = ex.end_of_window(M)
    assert [r.get("venue_order_id") for r in rep["filled"]] == ["VA"]
    out = report_fees(ex, v)
    assert v.reads == []
    assert out["per_order"] == {"VA": "0.0040"}
    assert out["provenance"] == {"VA": "TERMINAL_ORDER_READ"}


def test_restart_reloads_terminal_fee_evidence_from_disk(tmp_path):
    v = Venue({"VA": [vrow("ORDER_STATE_FILLED", "1", fee="0.0300")],
               "VB": [vrow("ORDER_STATE_FILLED", "1"),
                      {"commissionNotionalTotalCollected": "0.0200"}]})
    ex = executor(tmp_path, v)
    live(ex, "a")
    live(ex, "b")
    ex.poll()
    ex2 = executor(tmp_path, v)          # a new process, same ledger file
    assert ex2.halted_reason is None
    out = report_fees(ex2, v)
    assert v.reads == ["VB"]
    assert out["per_order"] == {"VA": "0.0300", "VB": "0.0200"}
    assert out["provenance"] == {"VA": "TERMINAL_ORDER_READ",
                                 "VB": "REPORT_ORDER_READ"}
