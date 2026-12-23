"""Exact-ID read diagnostics only. No real venue or credentials."""
import json
from types import SimpleNamespace
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_retention_controls import settings, maker, lane  # noqa: F401

KEEP = "L5_BTC5M_OPEN_KEEP_BID"


def scripted(monkeypatch, changes=None, *, enabled="ON", pair=True):
    monkeypatch.setenv(KEEP, enabled)
    got = dict(state="ORDER_STATE_NEW", id="echo", quantity=".50",
               leavesQuantity=".50", cumQuantity="0")
    got.update(changes or {})
    row = dict(venue_order_id="echo", qty=".50", filled_qty="0",
               open_pair=["a", "b"] if pair else None, post_only=True)
    calls = []
    ex = SimpleNamespace(_ledger={"orders": {"a": row}},
                         _order_read=lambda vid, r: (calls.append(vid), got)[1],
                         _uncertain=lambda c, why: row.update(uncertain_reason=why))
    def read():
        return X.Btc5mExecutor._read(ex, "a", [])

    return read, row, got, calls


@pytest.mark.parametrize("changes,reason", [
    ({}, "confirmed"), ({"leavesQuantity": None}, "missing"),
    ({"leavesQuantity": "0"}, "zero"), ({"leavesQuantity": ".25"}, "mismatch"),
    ({"quantity": "2"}, "mismatch"), ({"id": "other"}, "wrong_id"),
    ({"id": None}, "wrong_id"), ({"cumQuantity": None}, "invalid"),
    ({"leavesQuantity": "NaN"}, "invalid"), ({"leavesQuantity": "-1"}, "invalid")])
def test_observations_never_change_execution(monkeypatch, changes, reason):
    read, row, _, calls = scripted(monkeypatch, changes)
    result = read()
    assert calls == ["echo"]
    assert row.pop("opening_reads") == {"new_" + reason: 1}
    assert ("prepair_working_qty" in row) == (reason == "confirmed")
    monkeypatch.setattr(X, "_note_opening_read", lambda *a: None)
    baseline, raw, _, expected = scripted(monkeypatch, changes)
    assert baseline() == result and raw == row and expected == calls


def test_counts_survive_final_read_and_ledger_roundtrip(monkeypatch):
    read, row, got, calls = scripted(monkeypatch)
    read()
    got.pop("leavesQuantity")
    read()
    got["leavesQuantity"] = "0"
    assert read()["error"] == X.BAD_OPEN_LEAVES
    got["state"] = "ORDER_STATE_CANCELED"
    assert read()["terminal"] and len(calls) == 4
    restored = json.loads(json.dumps(row))
    result = R.order_table({"a": restored})[0]
    assert result["opening_reads"] == {"new_confirmed": 1, "new_missing": 1, "new_zero": 1}
    assert result["venue_state"] == "ORDER_STATE_CANCELED"
    assert "prepair_working_qty" not in row


@pytest.mark.parametrize("enabled,pair", [("OFF", True), ("on", True), ("ON", False)])
def test_other_orders_unchanged(monkeypatch, enabled, pair):
    read, row, _, _ = scripted(monkeypatch, enabled=enabled, pair=pair)
    read()
    assert "opening_reads" not in row
    assert "opening_reads" not in R.order_table({"a": row})[0]


def test_partial_and_redaction():
    row = {"opening_reads": {"partial_confirmed": 65535, "new_missing": "untrusted",
                             "new_zero": False, "extra": 12}}
    got = dict(state="ORDER_STATE_PARTIALLY_FILLED", orderId="echo",
               leavesQuantity=".30", quantity=".5")
    X._note_opening_read(row, got, "echo", D(".5"), D(0), D(".2"))
    assert R.order_table({"a": row})[0]["opening_reads"] == {"partial_confirmed": 65535}
    row["opening_reads"] = {}
    X._note_opening_read(row, got, "echo", D(".5"), D(0), D(".2"))
    assert row["opening_reads"] == {"partial_confirmed": 1}


@pytest.mark.parametrize("fault", ["confirmed", "missing", "mismatch", "zero"])
def test_real_report_preserves_opening_evidence(tmp_path, settings, fault):
    def prepare(sim):
        order = sim.venue.order

        def read(oid):
            got = order(oid)
            if got["state"] == "ORDER_STATE_NEW":
                if fault == "missing":
                    got.pop("leavesQuantity")
                elif fault == "mismatch":
                    got["leavesQuantity"] = ".25"
                elif fault == "zero":
                    got["leavesQuantity"] = "0"
            return got

        sim.venue.order = read

    def inspect(sim, out):
        with open(sim.session.marker()) as stream:
            out["end_rows"] = json.load(stream)["orders"]

    result = A.run_scenario(settings, fault, [(0, .50), (300, .50)],
                            conservative=D(".7604"), venue=D("20.7"),
                            workdir=str(tmp_path), prepare=prepare, inspect=inspect)
    assert result.get("error") is None and result["reconcile"]["qty_match"]
    assert len(result["end_rows"]) == 2
    for row in result["end_rows"]:
        assert row["opening_reads"]["new_" + fault] > 0
        assert row["state"] == X.CANCELLED
