"""The journal's cash identity reads a market with a CLOSING SALE.

LIVE (2026-12-11 snapshot): CASH_IDENTITY_NOT_EVALUATED:
MARKET_UNREADABLE_AND_UNBOOKED, because `reconcile_cash` refused every market
with a sale. The venue-basis normaliser (6adac4bde) now reads a sale row by
row, fail-closed; the journal walks those rows as lots and books NOTHING.
Fixtures are SANITIZED: invented ids, round numbers, no account fields.
"""
from __future__ import annotations

import copy
import importlib.util
import os
from decimal import Decimal as D

import pytest

from src import l5_account_journal as AJ

_spec = importlib.util.spec_from_file_location(
    "_vfn", os.path.join(os.path.dirname(__file__),
                         "test_l5_venue_fill_normaliser.py"))
_vfn = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_vfn)
trade = _vfn.trade

M = _vfn.M
T = ["2026-11-16T02:%02d:00Z" % i for i in range(0, 60, 5)]
BL, BS = "ORDER_INTENT_BUY_LONG", "ORDER_INTENT_BUY_SHORT"
SL, SS = "ORDER_INTENT_SELL_LONG", "ORDER_INTENT_SELL_SHORT"
OPEN = D("100")


def state(yes=None, booked=None, market=M):
    s = {"cash_anchor": {"at_read_utc": "2026-11-16T00:00:00Z",
                         "at_read_balance": str(OPEN)},
         "retired_markets": {}}
    if yes is not None or booked is not None:
        row = {"t": "2026-11-16T03:00:00+00:00"}
        if yes is not None:
            row["yes_value"] = str(yes)
        if booked is not None:
            row["settlement_pnl"] = str(booked)
        s["retired_markets"][market] = row
    return s


FLOWS = {"rows": [], "unreadable_keys": []}


def cash(rows, closing, yes=None, booked=None, open_markets=(), market=M):
    return AJ.reconcile_cash(state(yes, booked, market), {market: rows},
                             FLOWS, feed_complete=True,
                             closing_cash=str(closing), order_holds="0",
                             open_markets=open_markets)


def closes_at(rows, expected_cash_change, **kw):
    out = cash(rows, OPEN + D(expected_cash_change), **kw)
    assert out["evaluated"] is True, out
    assert out["closes"] is True, out
    assert D(out["shortfall_usd"]) == 0 and D(out["surplus_usd"]) == 0
    assert out["markets_with_sales"] == 1
    assert out["markets_on_ledger_figure"] == 0
    return out


# --------------------------------------------------------------- shapes

class TestEachSaleShape:

    def test_no_round_trip_sell_short(self):
        rows = _vfn.round_trip_down()           # -5.40 + 0.90
        sl = AJ.sale_ledger(rows, M)
        assert sl["ok"] and sl["remaining"] == {"UP": 0, "DOWN": 0}
        assert sl["proceeds_usd"] == D("0.90")
        assert sl["realized_on_sales_usd"] == D("-4.50")
        closes_at(rows, "-4.50", yes=1)

    def test_yes_round_trip_sell_long(self):
        rows = _vfn.round_trip_up()             # 7.10 cost, 8.90 proceeds
        sl = AJ.sale_ledger(rows, M)
        assert sl["realized_on_sales_usd"] == D("1.80")
        closes_at(rows, "1.80", yes=0)

    def test_round_trip_needs_no_outcome(self):
        closes_at(_vfn.round_trip_down(), "-4.50")

    def test_partial_close_then_settlement_pays_the_rest(self):
        rows = [trade(BL, "10", "0.40", "B1", T[0], fee="0.10"),
                trade(SL, "4", "0.60", "S1", T[1], fee="0.04",
                      realized="0.72")]  # 2.36 - 4 x 0.41
        sl = AJ.sale_ledger(rows, M)
        assert sl["remaining"]["UP"] == D("6")
        assert sl["remaining_basis_usd"] == D("2.46")
        # -4.10 + 2.36 + 6 x 1
        closes_at(rows, "4.26", yes=1)
        closes_at(rows, "-1.74", yes=0)

    def test_partial_close_unknown_outcome_is_a_range(self):
        rows = [trade(BL, "10", "0.40", "B1", T[0]),
                trade(SL, "4", "0.60", "S1", T[1], realized="0.80")]
        out = cash(rows, OPEN + D("-1.60"))
        assert out["markets_with_outcome_range"] == 1
        assert out["closes"] is True
        assert out["trading_cash_since_anchor_usd"] == ["-1.60", "4.40"]

    def test_partial_close_still_held_is_spent_only(self):
        rows = [trade(BL, "10", "0.40", "B1", T[0]),
                trade(SL, "4", "0.60", "S1", T[1], realized="0.80")]
        closes_at(rows, "-1.60", open_markets=[M])

    def test_sale_then_rebuy_held_to_settlement(self):
        rows = _vfn.round_trip_then_open()      # NO round trip, YES held
        sl = AJ.sale_ledger(rows, M)
        assert sl["remaining"] == {"UP": D(5), "DOWN": 0}
        # -1.60 + 3.45 - 1.85 + 5
        closes_at(rows, "5.00", yes=1)

    def test_sale_then_rebuy_same_side_resets_the_basis(self):
        rows = [trade(BL, "5", "0.57", "B1", T[0]),
                trade(SL, "5", "0.57", "S1", T[1], realized="0"),
                trade(BL, "5", "0.30", "B2", T[2]),
                trade(SL, "5", "0.50", "S2", T[3], realized="1.00")]
        assert AJ.sale_ledger(rows, M)["realized_on_sales_usd"] == D("1.00")
        closes_at(rows, "1.00")

    def test_paired_residual_held_to_settlement(self):
        rows = _vfn.sale_then_pair()            # UP 5 + DOWN 5 at the end
        sl = AJ.sale_ledger(rows, M)
        assert sl["remaining"] == {"UP": D(5), "DOWN": D(5)}
        # -2.85 + 2.85 - 1.50 - 3.25 + 5 = 0.25, whatever the outcome
        closes_at(rows, "0.25")
        closes_at(rows, "0.25", yes=0)

    def test_readable_sale_uses_venue_cash_not_the_booking(self):
        out = closes_at(_vfn.round_trip_down(), "-4.50", booked="-469")
        assert out["markets_on_ledger_figure"] == 0

    def test_a_shortfall_is_stated_not_closed(self):
        out = cash(_vfn.round_trip_down(), OPEN + D("-4.60"))
        assert out["evaluated"] and out["closes"] is False
        assert D(out["shortfall_usd"]) == D("0.10")

    def test_within_tolerance_closes(self):
        out = cash(_vfn.round_trip_down(), OPEN + D("-4.54"))
        assert out["closes"] is True
        assert AJ.CASH_TOLERANCE_USD == D("0.05")


# ---------------------------------------------------------- fail-closed

def _refused(rows, why_prefix, booked=None):
    sl = AJ.sale_ledger(rows, M)
    assert sl["ok"] is False and str(sl["reason"]).startswith(why_prefix), sl
    out = cash(rows, OPEN, booked=booked)
    if booked is None:
        assert out["evaluated"] is False
        assert out["why"] == "MARKET_UNREADABLE_AND_UNBOOKED"
        assert out["market"] == M
    else:
        assert out["markets_on_ledger_figure"] == 1
        assert "markets_with_sales" not in out
    return out


class TestFailClosed:

    def test_missing_buy_row(self):
        rows = [r for r in _vfn.round_trip_up()
                if r["trade"]["id"] != "T-B2"]
        _refused(rows, "SOLD_MORE_THAN_BOUGHT")

    def test_selling_more_than_bought(self):
        rows = [trade(BL, "5", "0.40", "B1", T[0]),
                trade(SL, "6", "0.50", "S1", T[1], realized="0.50")]
        _refused(rows, "SOLD_MORE_THAN_BOUGHT")

    def test_sold_before_bought_even_if_it_nets_flat(self):
        rows = [trade(SL, "5", "0.50", "S1", T[0], realized="0"),
                trade(BL, "5", "0.40", "B1", T[1])]
        _refused(rows, "SOLD_MORE_THAN_BOUGHT")

    def test_unknown_intent(self):
        rows = _vfn.round_trip_down()
        rows[0]["trade"]["aggressorExecution"]["order"]["intent"] = \
            "ORDER_INTENT_SELL_SOMETHING"
        _refused(rows, "FILL_ACTION_UNREADABLE")

    def test_side_disagreement(self):
        rows = _vfn.round_trip_down()
        rows[0]["trade"]["aggressorExecution"]["order"]["side"] = \
            "ORDER_SIDE_SELL"
        _refused(rows, "FILL_ACTION_UNREADABLE")

    def test_outcome_side_absent(self):
        rows = _vfn.round_trip_down()
        del rows[0]["trade"]["aggressorExecution"]["order"]["outcomeSide"]
        _refused(rows, "FILL_ACTION_UNREADABLE")

    def test_cost_mismatch(self):
        rows = [trade(BL, "10", "0.40", "B1", T[0]),
                trade(SL, "4", "0.60", "S1", T[1], realized="0.80",
                      cost="2.50")]
        _refused(rows, "SELL:COST_CROSSCHECK_FAILED")

    def test_venue_realized_disagrees_on_a_partial_close(self):
        rows = [trade(BL, "10", "0.40", "B1", T[0]),
                trade(SL, "4", "0.60", "S1", T[1], realized="0.95")]
        _refused(rows, "SALE_REALIZED_DISAGREES")

    def test_venue_realized_disagrees_on_a_round_trip(self):
        rows = _vfn.round_trip_down()
        rows[0]["trade"]["realizedPnl"]["value"] = "-3.00"
        _refused(rows, "ROUND_TRIP_REALIZED_DISAGREES")

    def test_sale_without_venue_realized_that_realizes_something(self):
        rows = [trade(BL, "10", "0.40", "B1", T[0]),
                trade(SL, "4", "0.60", "S1", T[1])]
        _refused(rows, "SALE_WITHOUT_VENUE_REALIZED")

    def test_sale_while_other_side_held(self):
        rows = [trade(BL, "5", "0.40", "B1", T[0]),
                trade(BS, "5", "0.50", "B2", T[1]),
                trade(SL, "5", "0.40", "S1", T[2], realized="0")]
        _refused(rows, "SALE_WHILE_OTHER_SIDE_HELD")

    def test_same_time_buy_and_sale(self):
        rows = [trade(BL, "5", "0.40", "B1", T[0]),
                trade(BL, "5", "0.40", "B2", T[1]),
                trade(SL, "5", "0.40", "S1", T[1], realized="0")]
        _refused(rows, "SAME_TIME_BUY_AND_SALE")

    def test_repeated_trade_id(self):
        rows = [trade(BL, "5", "0.40", "B1", T[0]),
                trade(SL, "5", "0.40", "B1", T[1], realized="0")]
        _refused(rows, "ID_REPEATED")

    def test_a_refused_sale_falls_back_to_the_booking_as_before(self):
        rows = [trade(BL, "5", "0.40", "B1", T[0]),
                trade(SL, "6", "0.50", "S1", T[1], realized="0.50")]
        out = _refused(rows, "SOLD_MORE_THAN_BOUGHT", booked="-1.00")
        assert out["trading_cash_since_anchor_usd"] == ["-1.00", "-1.00"]

    def test_the_refusal_names_the_sale_reason(self):
        rows = [trade(BL, "5", "0.40", "B1", T[0]),
                trade(SL, "4", "0.60", "S1", T[1], realized="0.95")]
        assert cash(rows, OPEN)["sale_reason"] == "SALE_REALIZED_DISAGREES"


# ------------------------------------------------- nothing else changes

class TestNothingElseChanges:

    def test_buy_only_market_unchanged(self):
        rows = [trade(BL, "10", "0.40", "B1", T[0], fee="0.10"),
                trade(BS, "10", "0.50", "B2", T[1])]
        out = cash(rows, OPEN + D("0.90"), yes=1)
        assert out == {
            "evaluated": True, "why": None, "opening_cash_usd": "100",
            "opening_at_utc": "2026-11-16T00:00:00+00:00",
            "closing_cash_usd": "100.90", "order_holds_usd": "0",
            "external_flows_since_anchor_usd": "0",
            "trading_cash_since_anchor_usd": ["0.90", "0.90"],
            "expected_closing_usd": ["100.90", "100.90"],
            "residual_usd": ["0.00", "0.00"],
            "shortfall_usd": "0", "surplus_usd": "0", "closes": True,
            "markets": 1, "markets_on_ledger_figure": 0,
            "markets_with_outcome_range": 0, "tolerance_usd": "0.05"}

    def test_buy_only_unreadable_refusal_unchanged(self):
        rows = _vfn.round_trip_down()[1:]
        rows[0]["trade"]["aggressorExecution"]["order"]["intent"] = \
            "ORDER_INTENT_SELL_X"
        out = cash(rows, OPEN)
        assert out["why"] == "MARKET_UNREADABLE_AND_UNBOOKED"
        assert "sale_reason" not in out

    def test_nothing_is_booked_or_raised(self):
        st = state(yes=1, booked="-469")
        before = copy.deepcopy(st)
        AJ.reconcile_cash(st, {M: _vfn.round_trip_down()}, FLOWS,
                          feed_complete=True, closing_cash="95.50",
                          order_holds="0", open_markets=())
        assert st == before


class TestThroughTheJournal:

    def test_journal_rows_reach_the_identity_intact(self, tmp_path):
        import datetime as dt
        j = AJ.Journal(str(tmp_path / "j"))
        j.ingest(_vfn.round_trip_then_open(),
                 now=dt.datetime(2026, 11, 20, tzinfo=dt.timezone.utc))
        by = AJ.rows_by_market(j.current())
        assert list(by) == [M]
        out = AJ.reconcile_cash(state(yes=1), by, FLOWS, feed_complete=True,
                                closing_cash="105.00", order_holds="0",
                                open_markets=())
        assert out["closes"] is True and out["markets_with_sales"] == 1


class TestRecentUnbookedPath:

    def _ml(self, rows):
        import datetime as dt
        st = {"accounting_rebase_log": [{"t": "2026-11-16T00:30:00+00:00",
                                         "attributed": "0",
                                         "unattributed": "0"}],
              "retired_markets": {}}
        return AJ.market_ledger(
            st, {M: rows}, feed_complete=True,
            now=dt.datetime(2026, 11, 16, 2, 30, tzinfo=dt.timezone.utc),
            corrections={"entries": []})

    def test_a_read_sale_is_reserved_at_its_worst_not_unquantified(self):
        ml = self._ml(_vfn.round_trip_down())
        assert ml["unquantified"] == []
        assert [(i["market"], i["usd"]) for i in ml["items"]] \
            == [(M, D("-4.50"))]
        assert ml["applied"] == [] and ml["corrections_usd"] == 0

    def test_a_refused_sale_stays_unquantified(self):
        rows = [trade(BL, "5", "0.40", "B1", T[0]),
                trade(SL, "6", "0.50", "S1", T[1], realized="0.50")]
        ml = self._ml(rows)
        assert ml["unquantified"][0]["market"] == M
        assert ml["items"] == []
