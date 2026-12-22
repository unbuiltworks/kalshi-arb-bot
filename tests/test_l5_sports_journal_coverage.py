"""Synthetic files only. Use the signed publisher's real schema and reader."""
import json
from decimal import Decimal as D

import pytest

from analysis.l5.sports import journal_coverage as C
from src import l5_account_journal as A


TIME = "2026-12-08T06:00:00Z"
S = "aec-first"


def trade(tid, oid, side, qty, px, fee="0", *, action="BUY", flag=False):
    yes, buy = side == "YES", action == "BUY"
    order = {"marketSlug": S, "id": oid,
             "side": "ORDER_SIDE_BUY" if yes == buy else "ORDER_SIDE_SELL",
             "intent": "ORDER_INTENT_" + action + ("_LONG" if yes else "_SHORT"),
             "outcomeSide": "OUTCOME_SIDE_" + side,
             "manualOrderIndicator": A.AUTOMATIC}
    price = {"value": px if yes else str(1-D(px))}
    ex = {"order": order, "lastPx": price, "lastShares": qty,
          "commissionNotionalCollected": {"value": fee}}
    t = {"id": tid, "marketSlug": S, "isAggressor": flag, "qtyDecimal": qty,
         "createTime": "2026-12-02T08:00:00Z", "state": "TRADE_STATE_CLEARED",
         "price": price, "cost": {"value": str(D(qty)*D(px)+(D(fee) if buy else -D(fee)))},
         ("aggressorExecution" if flag else "passiveExecution"): ex}
    return {"type": "ACTIVITY_TYPE_TRADE", "trade": t}


def data():
    rows = [trade("trade1", "order1", "YES", "1", ".40", ".01"),
            trade("trade2", "order1", "YES", "2", ".55", "-.02", flag=True),
            trade("trade3", "order2", "NO", "1", ".42")]
    book = {"markets": {S: {"orders": {
        "order1": dict(side="YES", filled="3", fill_cost="1.50", open=False),
        "order2": dict(side="NO", filled="1", fill_cost=".42", open=False)}}}}
    return rows, book


def stage(d, rows, book):
    j = A.Journal(str(d))
    j.ingest(rows)
    j.note_pass(complete=True, started_at=C.timestamp(TIME), ended="eof", pages=1)
    b = d / "book.json"
    b.write_text(json.dumps(book))
    return b


def snapshot(d):
    return {f.name: f.read_bytes() for f in d.iterdir()}


def test_read_only_current_revision_once_no_raw_output(tmp_path, monkeypatch):
    rows, book = data()
    rows.insert(0, trade("trade1", "order1", "YES", "1", ".41"))
    b = stage(tmp_path, rows, book)
    before = snapshot(tmp_path)
    monkeypatch.setattr(A, "Journal", lambda *a: pytest.fail("mutable open"))
    r = C.audit(tmp_path, b, TIME)
    assert snapshot(tmp_path) == before
    assert r["all_order_checks_pass"] and r["matched_orders"] == 2
    assert r["matched_trades"] == 3 and not r["exceptions"]
    assert D(r["matched_fees_usd"]) == D(".01")
    assert D(r["matched_execution_rebates_usd"]) == D(".02")
    assert r["settled_strategy_net_usd"] is None
    for raw in [S, "trade1", "order1"]:
        assert raw not in json.dumps(r)


@pytest.mark.parametrize("side", ["YES", "NO"])
def test_reducing_sale_cash_is_not_a_second_purchase(tmp_path, side):
    rows, book = data()
    rows.append(trade("trade4", "exit1", side, "1", ".23", ".01", action="SELL"))
    book["markets"][S]["orders"]["exit1"] = dict(side=side, action="SELL",
            filled="1", fill_cost=".23", open=False)
    b = stage(tmp_path, rows, book)
    r = C.audit(tmp_path, b, TIME)
    assert r["all_order_checks_pass"] and r["matched_orders"] == 3
    assert D(r["matched_fees_usd"]) == D(".02")


@pytest.mark.parametrize("fault", [
    "flag", "order", "fee", "outcome", "intent", "side", "cost", "qty",
    "missing", "manual", "ambiguous", "reported", "conflict", "legacy",
    "truncated", "busted", "invalid", "pending", "wrong_action", "late",
    "wrong_side", "cross", "unknown", "commission", "mismatch", "trade_id"])
def test_no_partial_basis_can_pass(tmp_path, fault):
    rows, book = data()
    t = rows[0]["trade"]
    ex = t["passiveExecution"]
    order = ex["order"]
    local = book["markets"][S]["orders"]["order1"]
    if fault == "flag": t["isAggressor"] = "false"
    if fault == "order": order.pop("id")
    if fault == "fee": ex.pop("commissionNotionalCollected")
    if fault == "outcome": order["outcomeSide"] = "OUTCOME_SIDE_NO"
    if fault == "intent": order["intent"] = "ORDER_INTENT_BUY_SHORT"
    if fault == "side": order["side"] = "ORDER_SIDE_SELL"
    if fault == "cost": t["cost"] = {"value": ".61"}
    if fault == "qty": t["qtyDecimal"] = "2"
    if fault == "missing": rows.pop()
    if fault == "manual": order["manualOrderIndicator"] = A.MANUAL
    if fault == "ambiguous": t["aggressorExecution"] = ex
    if fault == "reported": local["fill_cost"] = "1.52"
    if fault == "conflict": order["marketSlug"] = "aec-other"
    if fault == "legacy": local.pop("fill_cost")
    if fault == "truncated": rows.pop(1)
    if fault == "busted": t["state"] = "TRADE_STATE_BUSTED"
    if fault == "invalid": t.pop("state")
    if fault == "pending": t["state"] = "TRADE_STATE_NEW"
    if fault == "wrong_action": local["action"] = "SELL"
    if fault == "late": t["createTime"] = "2026-12-10T06:00:00Z"
    if fault == "wrong_side": local["side"] = "NO"
    if fault == "cross": t["marketSlug"] = "aec-other"
    if fault == "unknown": rows.append(trade("trade4", "order4", "YES", "1", ".40"))
    if fault == "commission": ex["commissionNotionalCollected"] = {"value": "NaN"}
    if fault == "mismatch": ex["lastShares"] = "7"
    if fault == "trade_id": t.pop("id")
    b = stage(tmp_path, rows, book)
    r = C.audit(tmp_path, b, TIME)
    assert not r["all_order_checks_pass"] and r["exceptions"]
    assert r["settled_strategy_net_usd"] is None


@pytest.mark.parametrize("fault", ["tail", "head", "count", "stale", "naive",
                                   "damaged", "changed", "duplicate", "open"])
def test_never_repair_or_accept_an_invalid_copy(tmp_path, monkeypatch, fault):
    rows, book = data()
    if fault == "open": book["markets"][S]["orders"]["order1"]["open"] = True
    if fault == "duplicate": book["markets"]["other"] = book["markets"][S]
    b = stage(tmp_path, rows, book)
    c = tmp_path / A.CURSOR_FILE
    p = tmp_path / A.EVENTS_FILE
    d = json.loads(c.read_text())
    if fault == "head": d["head"] = "different"
    if fault == "count": d["events"] -= 1
    if fault == "stale": d["full_pass_utc"] = "2026-11-14T15:30:00Z"
    if fault == "naive": d["full_pass_utc"] = TIME[:-1]
    c.write_text(json.dumps(d))
    if fault == "tail": p.write_bytes(p.read_bytes() + b'{"seq":')
    if fault == "damaged": p.write_bytes(b"broken\n" + p.read_bytes())
    if fault == "changed":
        old = C.stamp
        calls = iter(range(6))
        monkeypatch.setattr(C, "stamp", lambda path: old(path) + (next(calls),))
    before = snapshot(tmp_path)
    with pytest.raises((ValueError, A.JournalCorrupt)):
        C.audit(tmp_path, b, TIME)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("fault", ["currency", "action", "execution_id", "last_px", "shares"])
def test_conflicting_execution_fields(tmp_path, fault):
    rows, book = data()
    ex = rows[0]["trade"]["passiveExecution"]
    if fault == "currency": ex["commissionNotionalCollected"]["currency"] = "EUR"
    if fault == "action": ex["order"]["action"] = "ORDER_ACTION_SELL"
    if fault == "execution_id": ex["orderId"] = "other"
    if fault == "last_px": ex["lastPx"] = {"value": ".22"}
    if fault == "shares": ex.pop("lastShares")
    b = stage(tmp_path, rows, book)
    assert not C.audit(tmp_path, b, TIME)["all_order_checks_pass"]


def test_duplicate_key_in_snapshot(tmp_path):
    b = stage(tmp_path, *data())
    b.write_text(b.read_text().replace('"filled":', '"filled":"8", "filled":', 1))
    with pytest.raises(ValueError, match="duplicate_field"):
        C.audit(tmp_path, b, TIME)


def test_legacy_whole_qty_does_not_override_decimal(tmp_path):
    rows, book = data()
    rows[0] = trade("trade1", "order1", "YES", ".25", ".40", ".01")
    rows[0]["trade"]["qty"] = "0"
    book["markets"][S]["orders"]["order1"].update(filled="2.25", fill_cost="1.20")
    b = stage(tmp_path, rows, book)
    assert C.audit(tmp_path, b, TIME)["all_order_checks_pass"]
