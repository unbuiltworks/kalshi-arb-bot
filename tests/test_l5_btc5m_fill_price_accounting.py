"""Fill cost is the venue's EXECUTED price, not our limit (2026-12-04 1405z).

The 1405z taker completion E48W007G15P7: DOWN 0.02, limit 0.05, filled at
wire 0.97 (own 0.03). It was booked at 0.05; the account ledger compared the
venue's own price and refused, leaving the window at the $1 bound and
blocking every later window. These tests cover:
  * a price-improved taker fill booked at the venue price, YES/NO normalised;
  * partial fills at several prices (cumulative avgPx) closing exactly;
  * a buy reported WORSE than its limit is refused, never booked;
  * maker fills at their limit are unchanged;
  * the one-time restatement of a limit-booked row from recorded venue
    evidence, including a settled market, idempotently, with no double count;
  * the published fills feed carries the executed price, which the account
    ledger's attestation accepts, so the next window's account gate opens.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_live_execution as LX

M = "cpc-btc-updown-5m-2026-12-04-1405z"
UTC = dt.timezone.utc
T = dt.datetime(2026, 12, 4, 14, 7, 30, tzinfo=UTC)
P = X.COID_PREFIX


class Venue:
    def __init__(self):
        self.rows = {}

    def order(self, vid):
        return dict(self.rows[vid])

    def __getattr__(self, n):
        raise AssertionError("unexpected transport.%s" % n)


def row(cum, avg, qty=None, state="ORDER_STATE_FILLED", leaves="0"):
    return {"marketSlug": M, "cumQuantity": cum, "quantity": qty or cum,
            "leavesQuantity": leaves, "state": state, "avgPx": avg,
            "commissionNotionalTotalCollected": "0"}


def order(side, price, qty, vid, filled="0", cost="0", state="LIVE",
          **kw):
    r = {"market": M, "side": side, "price": price, "qty": qty,
         "filled_qty": filled, "filled_cost": cost, "state": state,
         "venue_order_id": vid, "created_at": T.isoformat()}
    r.update(kw)
    return r


def ledger(tmp_path, orders, settled=None):
    inv = {}
    for r in orders.values():
        leg = inv.setdefault(r["market"], {}).setdefault(
            r["side"], {"qty": "0", "cost": "0"})
        leg["qty"] = str(D(leg["qty"]) + D(r["filled_qty"]))
        leg["cost"] = str(D(leg["cost"]) + D(r["filled_cost"]))
    p = tmp_path / "ledger.json"
    p.write_text(json.dumps({"version": X.LEDGER_VERSION, "orders": orders,
                             "inventory": inv, "settled": settled or {},
                             "halted_reason": None, "halt_kind": None}))
    return str(p)


def ex_for(path, venue=None):
    return X.Btc5mExecutor(venue or Venue(), path, now_fn=lambda: T)


def test_price_improved_taker_fill_books_the_venue_price(tmp_path):
    v = Venue()
    v.rows["E48W007G15P7"] = row("0.02", "0.9700")
    ex = ex_for(ledger(tmp_path, {P + "t": order("DOWN", "0.05", "0.02",
                                                  "E48W007G15P7")}), v)
    fills = []
    assert ex._read(P + "t", fills)["ok"] is True
    ex._save_or_halt()
    r = ex._ledger["orders"][P + "t"]
    assert D(r["filled_cost"]) == D("0.0006")          # 0.02 * (1 - 0.97)
    assert r["fill_price_source"] == X.FILL_PX_VENUE
    assert fills[0]["price"] == D("0.03")
    assert ex.inventory(M)["DOWN"]["cost"] == D("0.0006")
    # survives a restart: the validator accepts the venue-priced row
    again = ex_for(ex.ledger_path, v)
    assert again._ledger_ok
    assert D(again._ledger["orders"][P + "t"]["filled_cost"]) == D("0.0006")


def test_up_side_uses_the_wire_price_directly(tmp_path):
    v = Venue()
    v.rows["u1"] = row("0.10", "0.7800")
    ex = ex_for(ledger(tmp_path, {P + "u": order("UP", "0.80", "0.10",
                                                  "u1")}), v)
    ex._read(P + "u", [])
    assert D(ex._ledger["orders"][P + "u"]["filled_cost"]) == D("0.0780")


def test_partial_fills_at_several_prices_close_exactly(tmp_path):
    v = Venue()
    v.rows["p1"] = row("0.04", "0.9600", qty="0.10",
                       state="ORDER_STATE_PARTIALLY_FILLED", leaves="0.06")
    ex = ex_for(ledger(tmp_path, {P + "p": order("DOWN", "0.05", "0.10",
                                                  "p1")}), v)
    ex._read(P + "p", [])
    assert D(ex._ledger["orders"][P + "p"]["filled_cost"]) == D("0.0016")
    # the rest fills at 0.97: cumulative avg 0.9660 over 0.10
    v.rows["p1"] = row("0.10", "0.9660", qty="0.10")
    fills = []
    ex._read(P + "p", fills)
    r = ex._ledger["orders"][P + "p"]
    assert D(r["filled_cost"]) == D("0.10") * D("0.0340")
    assert fills[0]["qty"] == D("0.06")
    assert fills[0]["cost"] == D("0.0034") - D("0.0016")
    ex._save_or_halt()
    assert ex_for(ex.ledger_path, v)._ledger_ok


def test_a_fill_reported_worse_than_the_limit_is_refused(tmp_path):
    v = Venue()
    v.rows["w1"] = row("0.02", "0.9000")              # own 0.10 > 0.05
    ex = ex_for(ledger(tmp_path, {P + "w": order("DOWN", "0.05", "0.02",
                                                  "w1")}), v)
    got = ex._read(P + "w", [])
    assert got["ok"] is False
    assert got["error"] == "ORDER_FILL_PRICE_WORSE_THAN_LIMIT"
    assert ex._ledger["orders"][P + "w"]["filled_qty"] == "0"


def test_a_maker_fill_at_its_limit_is_unchanged(tmp_path):
    v = Venue()
    v.rows["m1"] = row("0.11", "0.8300")              # DOWN at 0.17
    ex = ex_for(ledger(tmp_path, {P + "m": order("DOWN", "0.17", "0.11",
                                                  "m1")}), v)
    ex._read(P + "m", [])
    assert D(ex._ledger["orders"][P + "m"]["filled_cost"]) == D("0.0187")


def test_no_venue_average_falls_back_to_the_limit_and_says_so(tmp_path):
    v = Venue()
    v.rows["n1"] = row("0.02", None)
    ex = ex_for(ledger(tmp_path, {P + "n": order("UP", "0.40", "0.02",
                                                  "n1")}), v)
    ex._read(P + "n", [])
    r = ex._ledger["orders"][P + "n"]
    assert D(r["filled_cost"]) == D("0.0080")
    assert r["fill_price_source"] == X.FILL_PX_LIMIT


# ----------------------------------------------------------------- 1405z
def _1405z(tmp_path, settled=True):
    """The production 1405z rows that matter, as booked: the taker DOWN at
    its 0.05 limit, maker legs at their limits; UP 0.28 / DOWN 0.36."""
    o = {
        P + "a": order("UP", "0.7929", "0.28", "U1", "0.28", "0.222012",
                       "FILLED", venue_avg_px_wire="0.7929"),
        P + "b": order("DOWN", "0.12", "0.26", "D1", "0.26", "0.0312",
                       "FILLED", venue_avg_px_wire="0.8800"),
        P + "t": order("DOWN", "0.05", "0.02", "E48W007G15P7", "0.02",
                       "0.0010", "FILLED", venue_avg_px_wire="0.9700"),
        P + "r": order("DOWN", "0.02", "0.08", "D2", "0.08", "0.0016",
                       "FILLED", venue_avg_px_wire="0.9800"),
    }
    if not settled:
        return ledger(tmp_path, o)
    # as production did before the fix: settled on the limit-booked cost,
    # with the venue's avgPx recorded on the row by the read that booked it
    avg = o[P + "t"].pop("venue_avg_px_wire")
    path = ledger(tmp_path, o)
    ex = ex_for(path)
    assert ex.fill_cost_restatements == []
    assert ex.settle(M, True)["provisional"] is False
    doc = json.loads(open(path).read())
    doc["orders"][P + "t"]["venue_avg_px_wire"] = avg
    for r in doc["orders"].values():
        r.pop("fill_price_source", None)
    open(path, "w").write(json.dumps(doc))
    return path


def test_the_1405z_row_is_restated_once_from_recorded_venue_evidence(
        tmp_path):
    path = _1405z(tmp_path)
    before = json.loads(open(path).read())
    pnl_before = D(before["settled"][M]["settlement_pnl"])
    ex = ex_for(path)
    assert ex._ledger_ok
    rs = {r["client_order_id"]: r for r in ex.fill_cost_restatements}
    assert set(rs) == {P + "t"}                       # makers untouched
    assert D(rs[P + "t"]["cost_before"]) == D("0.0010")
    assert D(rs[P + "t"]["cost_after"]) == D("0.0006")
    rec = ex._ledger["settled"][M]
    assert D(rec["settlement_pnl"]) - pnl_before == D("0.0004")
    assert rec["restated"][0]["why"] == "FILL_COST_RESTATED_TO_VENUE_AVG_PX"
    # idempotent: a second start restates nothing and books nothing twice
    again = ex_for(path)
    assert again.fill_cost_restatements == []
    assert again._ledger["settled"][M]["settlement_pnl"] == \
        rec["settlement_pnl"]
    assert len(again._ledger["settled"][M]["restated"]) == 1
    assert again.inventory(M)["DOWN"]["cost"] == \
        D("0.0312") + D("0.0006") + D("0.0016")


def test_the_feed_publishes_the_executed_price_and_the_account_attests(
        tmp_path):
    path = _1405z(tmp_path, settled=False)
    ex = ex_for(path)
    doc = RUN.fills_document(ex)
    by = {o["venue_order_id"]: o for o in doc["orders"]}
    assert D(by["E48W007G15P7"]["price"]) == D("0.03")
    assert by["E48W007G15P7"]["limit_price"] == "0.05"
    assert D(by["E48W007G15P7"]["filled_cost"]) == D("0.0006")
    # the account ledger, holding the venue's NET position at the bound
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    up = sum(D(o["filled_qty"]) for o in doc["orders"] if o["side"] == "UP")
    dn = sum(D(o["filled_qty"]) for o in doc["orders"] if o["side"] == "DOWN")
    s.adopt_venue_position(M, {"%s|UP" % M: str(up),
                               "%s|DOWN" % M: str(dn)}, why="test")
    venue = {o["venue_order_id"]: {
        "marketSlug": M, "cumQuantity": o["filled_qty"], "leavesQuantity": "0",
        "state": "ORDER_STATE_FILLED",
        "avgPx": {"value": ex._ledger["orders"][o["client_order_id"]][
            "venue_avg_px_wire"]}} for o in doc["orders"]}
    feed = [{"venue_order_id": o["venue_order_id"], "side": o["side"],
             "filled_qty": o["filled_qty"], "price": o["price"]}
            for o in doc["orders"]]
    got = s.attest_other_strategy_cost(M, feed, venue, source="TEST")
    assert got["attested"] is True, got
    assert not [k for k in (s.state.get("leg_cost_basis_unknown") or [])
                if str(k).startswith(M)]
    # the pre-fix feed (limit price) is still refused: the gate is intact
    bad = [dict(f, price="0.05") if f["venue_order_id"] == "E48W007G15P7"
           else f for f in feed]
    s2 = LX.InventoryStore(str(tmp_path / "inv2.json"))
    s2.adopt_venue_position(M, {"%s|UP" % M: str(up),
                                "%s|DOWN" % M: str(dn)}, why="test")
    assert s2.attest_other_strategy_cost(M, bad, venue, source="T")[
        "attested"] is False


# ------------------------------------------------- missing execution price
def test_a_fill_without_a_venue_price_is_never_published_as_confirmed(
        tmp_path):
    """No avgPx: the limit is booked internally (an upper bound for a buy),
    but the feed publishes NO price, so the account ledger refuses it and
    the position stays at the $1 bound -- which keeps the next window's
    account gate shut rather than opening it on unverified economics."""
    v = Venue()
    v.rows["n1"] = row("0.02", None)
    ex = ex_for(ledger(tmp_path, {P + "n": order("DOWN", "0.05", "0.02",
                                                  "n1")}), v)
    ex._read(P + "n", [])
    r = ex._ledger["orders"][P + "n"]
    assert r["fill_price_source"] == X.FILL_PX_LIMIT
    assert D(r["filled_cost"]) >= D("0.02") * D("0.03")   # never below
    doc = RUN.fills_document(ex)
    assert doc["orders"][0]["price"] is None
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    s.adopt_venue_position(M, {"%s|DOWN" % M: "0.02"}, why="test")
    venue = {"n1": {"marketSlug": M, "cumQuantity": "0.02",
                    "leavesQuantity": "0", "state": "ORDER_STATE_FILLED"}}
    feed = [{"venue_order_id": "n1", "side": "DOWN", "filled_qty": "0.02",
             "price": doc["orders"][0]["price"]}]
    got = s.attest_other_strategy_cost(M, feed, venue, source="T")
    assert got["attested"] is False
    assert [k for k in s.state.get("leg_cost_basis_unknown") or []
            if str(k).startswith(M)]


# ------------------------------------------ the NEXT window's authorization
def _risk_doc(**over):
    from tests.test_l5_btc5m_runner import risk_doc
    return risk_doc(**over)


def test_after_attestation_the_next_windows_account_gate_opens():
    """The account service's publication: unresolved > 0 says unreadable
    (what blocked 1410z); once the corrected evidence clears it, readable,
    and BTC5m's account gate permits the next window. The figures are the
    gate's own fixture; only the unresolved state differs."""
    from tests.test_l5_btc5m_runner import NOW
    blocked = _risk_doc(readable=False, reason="UNRESOLVED_COST_BASIS:1")
    got = RUN.account_risk(url="http://acct", now=NOW,
                           own_unaccounted=D(0), fetch=lambda u: blocked)
    assert got["ok"] is False
    assert got["reason"] == "ACCOUNT_RISK_SAYS_UNREADABLE"
    cleared = _risk_doc()
    got = RUN.account_risk(url="http://acct", now=NOW,
                           own_unaccounted=D(0), fetch=lambda u: cleared)
    assert got["ok"] is True, got
