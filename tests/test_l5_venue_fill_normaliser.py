"""The venue-basis fill normaliser reads a CLOSING SALE in the venue's own
words, and nothing it cannot read.

LIVE (2026-12-11 snapshot): seven ledger bookings carried
FILL_ACTION_UNREADABLE / SIDE_UNREADABLE because their venue fill rows
include a sale (ORDER_INTENT_SELL_LONG / ORDER_INTENT_SELL_SHORT), which
`row_action` refused outright. The fixtures below are SANITIZED shapes of
those rows: invented trade and order ids, round quantities, no account
fields and no balances. Each production shape has a fixture; each way a sale
can be uncertain has a refusal.
"""
from __future__ import annotations

import copy
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_live_execution as LX
from src import l5_manual_commitment as MC
from src import l5_venue_basis as VB
from src import l5_venue_basis_report as VBR

M = "aec-test-aaa-bbb-2026-11-16"
WALL = dt.datetime(2026, 11, 20, 12, 0, tzinfo=dt.timezone.utc)

#: intent -> (outcome held, outcomeSide, YES-token side)
WORDS = {"ORDER_INTENT_BUY_LONG": ("UP", "OUTCOME_SIDE_YES",
                                   "ORDER_SIDE_BUY"),
         "ORDER_INTENT_BUY_SHORT": ("DOWN", "OUTCOME_SIDE_NO",
                                    "ORDER_SIDE_SELL"),
         "ORDER_INTENT_SELL_LONG": ("UP", "OUTCOME_SIDE_YES",
                                    "ORDER_SIDE_SELL"),
         "ORDER_INTENT_SELL_SHORT": ("DOWN", "OUTCOME_SIDE_NO",
                                     "ORDER_SIDE_BUY")}


def trade(intent, qty, own_px, tid, t, *, fee="0", realized=None,
          cost=None, market=M, **order_over):
    """One activity-feed trade row as production serves it: `type` plus a
    nested `trade`; our execution selected by isAggressor; the price is the
    YES-quoted wire price; `cost` is the venue's own figure (fee-inclusive
    cost for a buy, net proceeds for a sale)."""
    held, outcome, token = WORDS[intent]
    own, q, f = D(own_px), D(qty), D(fee)
    wire = own if held == "UP" else D(1) - own
    sale = "SELL_" in intent
    if cost is None:
        cost = q * own - f if sale else q * own + f
    order = {"id": "V-" + tid, "intent": intent, "outcomeSide": outcome,
             "side": token,
             "manualOrderIndicator": "MANUAL_ORDER_INDICATOR_MANUAL"}
    order.update(order_over)
    order = {k: v for k, v in order.items() if v is not None}
    mine = {"order": order, "lastShares": str(q),
            "lastPx": {"value": str(wire), "currency": "USD"},
            "commissionNotionalCollected": {"value": str(f),
                                            "currency": "USD"}}
    other = {"order": {"id": "CPTY-" + tid}, "lastShares": str(q),
             "lastPx": {"value": str(wire), "currency": "USD"},
             "commissionNotionalCollected": {"value": "0",
                                             "currency": "USD"}}
    body = {"id": tid, "marketSlug": market, "qty": str(q),
            "price": {"value": str(wire), "currency": "USD"},
            "cost": {"value": str(cost), "currency": "USD"},
            "isAggressor": True, "aggressorExecution": mine,
            "passiveExecution": other, "time": t}
    if realized is not None:
        body["realizedPnl"] = {"value": str(realized), "currency": "USD"}
        body["costBasis"] = {"value": "0", "currency": "USD"}
    return {"type": "activity_type_trade", "trade": body}


T1, T2, T3, T4 = ("2026-11-16T02:00:00Z", "2026-11-16T02:05:00Z",
                  "2026-11-16T02:10:00Z", "2026-11-16T02:15:00Z")


def round_trip_down():
    """Shape 1 (manual, the priority market): buy NO, sell all of it back
    before settlement. Buy 100 NO at 0.05 + 0.40 fee = 5.40; sell 100 at
    0.01 - 0.10 fee = 0.90 proceeds; the venue's realized -4.50."""
    return [trade("ORDER_INTENT_SELL_SHORT", "100", "0.01", "T-S", T2,
                  fee="0.10", realized="-4.50"),
            trade("ORDER_INTENT_BUY_SHORT", "100", "0.05", "T-B", T1,
                  fee="0.40")]


def round_trip_up():
    """Shape 2: buy YES in two fills, sell it in one."""
    return [trade("ORDER_INTENT_SELL_LONG", "10", "0.89", "T-S", T3,
                  realized="1.80"),
            trade("ORDER_INTENT_BUY_LONG", "6", "0.70", "T-B1", T2),
            trade("ORDER_INTENT_BUY_LONG", "4", "0.70", "T-B2", T1,
                  fee="0.10")]


def sale_then_pair():
    """Shape 3: buy YES, sell it flat, buy YES again, and buy NO: the
    position at settlement is a matched pair, whatever the outcome."""
    return [trade("ORDER_INTENT_BUY_SHORT", "5", "0.65", "T-N", T4,
                  realized="0.25"),
            trade("ORDER_INTENT_BUY_LONG", "5", "0.30", "T-B2", T3),
            trade("ORDER_INTENT_SELL_LONG", "5", "0.57", "T-S", T2,
                  realized="0"),
            trade("ORDER_INTENT_BUY_LONG", "5", "0.57", "T-B1", T1)]


def round_trip_then_open():
    """Shape 4: a NO round trip, then YES bought and held to settlement."""
    return [trade("ORDER_INTENT_BUY_LONG", "5", "0.37", "T-Y", T4),
            trade("ORDER_INTENT_SELL_SHORT", "5", "0.71", "T-S", T3,
                  fee="0.10", realized="1.85"),
            trade("ORDER_INTENT_BUY_SHORT", "5", "0.32", "T-B", T1)]


def result(rows, yes):
    fills, why = VBR.normalise(rows, M)
    assert why is None, why
    return VB.market_result(fills, yes, feed_complete=True)


# ------------------------------------------------------------- the shapes

class TestTheShapesItNowReads:

    def test_the_sell_table_is_the_manual_commitment_table(self):
        assert VBR.SELL_INTENTS == MC.SELL_INTENTS

    def test_row_action_words(self):
        rows = round_trip_down()
        assert [VBR.row_action(r) for r in rows] == ["SELL", "BUY"]
        assert [VBR.row_action(r) for r in round_trip_up()] \
            == ["SELL", "BUY", "BUY"]

    def test_a_no_round_trip_is_the_venue_realized(self):
        fills, why = VBR.normalise(round_trip_down(), M)
        assert why is None
        assert [(f["side"], f["action"]) for f in fills] \
            == [("DOWN", "SELL"), ("DOWN", "BUY")]
        assert [f["price"] for f in fills] == [D("0.01"), D("0.05")]
        for yes in (None, D(0), D(1)):          # closed: outcome-free
            res = VB.market_result(fills, yes, feed_complete=True)
            assert res["complete"] and res["sells"] == 1
            assert (res["up_qty"], res["dn_qty"]) == (D(0), D(0))
            assert res["pnl"] == D("-4.50")

    def test_a_yes_round_trip(self):
        res = result(round_trip_up(), D(1))
        assert res["pnl"] == D("1.80")          # 8.90 - 7.00 - 0.10 fee
        assert res["up_qty"] == D(0)

    def test_a_sale_then_a_matched_pair_is_outcome_independent(self):
        for yes in (None, D(0), D(1)):
            res = result(sale_then_pair(), yes)
            assert res["complete"], res["incomplete_reasons"]
            assert (res["up_qty"], res["dn_qty"]) == (D(5), D(5))
            assert res["pnl"] == D("0.25")     # 5 - (2.85-2.85+1.50+3.25)

    def test_a_round_trip_then_an_open_leg_needs_the_outcome(self):
        fills, why = VBR.normalise(round_trip_then_open(), M)
        assert why is None
        assert VB.market_result(fills, None, feed_complete=True)[
            "incomplete_reasons"] == ["SETTLEMENT_VALUE_UNKNOWN"]
        assert result(round_trip_then_open(), D(1))["pnl"] == D("5.00")
        assert result(round_trip_then_open(), D(0))["pnl"] == D("0.00")

    def test_a_buy_only_market_takes_the_unchanged_path(self, monkeypatch):
        called = []
        monkeypatch.setattr(VBR, "_signed_fills",
                            lambda *a: called.append(a) or ([], None))
        rows = [trade("ORDER_INTENT_BUY_LONG", "2", "0.40", "T-U", T1),
                trade("ORDER_INTENT_BUY_SHORT", "2", "0.55", "T-D", T2)]
        fills, why = VBR.normalise(rows, M)
        assert why is None and not called
        assert {f["action"] for f in fills} == {"BUY"}


# ----------------------------------------------- what stays unreadable

def _sale(rows):
    return rows[0]["trade"]["aggressorExecution"]["order"]


class TestWhatStaysUnreadable:

    @pytest.mark.parametrize("over", [
        {"outcomeSide": "OUTCOME_SIDE_YES"},      # SELL_SHORT of YES?
        {"side": "ORDER_SIDE_SELL"},              # the wrong token word
        {"outcomeSide": None},                    # a word missing
        {"side": None},
        {"outcomeSide": "OUTCOME_SIDE_UNSPECIFIED"},
        {"intent": "ORDER_INTENT_SELL"},          # not the venue's word
        {"intent": "ORDER_INTENT_SELL_SHORT_X"},
        {"action": "ORDER_ACTION_BUY"},           # contradicting verb
    ])
    def test_a_sale_whose_words_do_not_all_agree(self, over):
        rows = round_trip_down()
        order = _sale(rows)
        for k, v in over.items():
            if v is None:
                order.pop(k, None)
            else:
                order[k] = v
        assert VBR.row_action(rows[0]) == "UNKNOWN"
        fills, why = VBR.normalise(rows, M)
        assert why == "FILL_ACTION_UNREADABLE"
        assert fills == [{"side": None}]

    def test_a_sale_whose_money_reads_as_a_purchase(self):
        rows = round_trip_down()
        #: 100 x 0.01 + 0.10: the cost a BUY would carry
        rows[0] = trade("ORDER_INTENT_SELL_SHORT", "100", "0.01", "T-S", T2,
                        fee="0.10", realized="-4.50", cost="1.10")
        assert VBR.normalise(rows, M)[1] == "SELL:COST_CROSSCHECK_FAILED"

    def test_a_sale_without_the_venue_cost(self):
        rows = round_trip_down()
        del rows[0]["trade"]["cost"]
        assert VBR.normalise(rows, M)[1] == "SELL_MARKET_FILL_WITHOUT_COST"

    def test_a_buy_beside_a_sale_is_cost_checked_too(self):
        rows = round_trip_down()
        rows[1] = trade("ORDER_INTENT_BUY_SHORT", "100", "0.05", "T-B", T1,
                        fee="0.40", cost="4.60")       # fee subtracted
        assert VBR.normalise(rows, M)[1] == "BUY:COST_CROSSCHECK_FAILED"

    def test_the_venue_realized_must_agree(self):
        rows = round_trip_down()
        rows[0] = trade("ORDER_INTENT_SELL_SHORT", "100", "0.01", "T-S", T2,
                        fee="0.10", realized="-3.00")
        assert VBR.normalise(rows, M)[1] == "ROUND_TRIP_REALIZED_DISAGREES"

    def test_selling_more_than_was_bought_is_incomplete(self):
        rows = round_trip_down()[:1]
        rows[0] = trade("ORDER_INTENT_SELL_SHORT", "100", "0.01", "T-S", T2,
                        fee="0.10")
        fills, why = VBR.normalise(rows, M)
        assert why is None
        res = VB.market_result(fills, D(1), feed_complete=True)
        assert not res["complete"] and res["pnl"] is None
        assert "SOLD_MORE_THAN_BOUGHT:DOWN" in res["incomplete_reasons"]

    def test_one_unreadable_row_makes_the_whole_market_unreadable(self):
        rows = round_trip_up()
        rows[2]["trade"]["aggressorExecution"]["order"]["outcomeSide"] = \
            "OUTCOME_SIDE_UNSPECIFIED"
        fills, why = VBR.normalise(rows, M)
        assert why is not None and fills == [{"side": None}]


# ----------------------------------------------------- through the report

@pytest.fixture()
def store(tmp_path):
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    s.state["realized_attributed"] = "0"
    s.state["realized_unattributed"] = "0"
    s.state["realized_today"] = "0"
    return s


def test_the_report_states_an_unbooked_round_trip(store):
    rows = round_trip_down()
    out = VBR.build(store.state, {M: copy.deepcopy(rows)},
                    feed_complete=True, started_at=WALL)
    e = [x for x in out["entries"] if x["market"] == M][0]
    assert e["venue_unreadable_reason"] is None
    assert e["result"]["pnl"] == D("-4.50")
    assert e["comparison"]["class"] == VB.UNBOOKED
    assert e["comparison"]["downward_adjustment"] == D("-4.50")
    assert "FILL_ACTION_UNREADABLE" not in out["summary"].get(
        "incomplete_by_reason", {})
