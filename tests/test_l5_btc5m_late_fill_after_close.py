"""Audit (2026-12-11): can a fill on a resting or cancel-pending BTC5m order
that lands AFTER the window's close be missed?

Prompted by the sports defect (aec-itfwo-carlee-varpan, 17 Nov: a market
released flat, then a resting order filled 5 contracts that never became a
FILL row). These tests pin the BTC5m behaviour that prevents the same
class of loss: the ledger keeps every non-terminal order OPEN (a PENDING
cancel ends nothing), `poll()` reads every OPEN order in EVERY market (not
only the current window's), and `settle()` / `recover_settlements` record
nothing while an order of that market is still OPEN.

Offline, scripted venue. Mechanism only; no live behaviour is changed.
"""
from __future__ import annotations

from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    FIRST, MARKET, OTHER_5M, Rig, Venue, armed, clean_env, opened, rig)


def _close_with_cancel_pending(rig):
    """Window closes with v1 still resting: the venue accepted the cancel
    but has not applied it for many reads."""
    opened(rig)
    rig.venue.lag["v1"] = 10 ** 6
    rep = rig.ex.end_of_window(MARKET)
    assert [s["venue_order_id"] for s in rep["still_open"]] == ["v1"]
    assert list(rig.ex.live_orders()) and \
        rig.ex.orders()[next(iter(rig.ex.orders()))]["state"] in X.OPEN
    return rep


def test_late_fill_on_cancel_pending_order_is_booked_by_the_next_poll(
        rig, armed):
    _close_with_cancel_pending(rig)
    # nothing filled yet: settlement must not be recorded
    early = rig.ex.settle(MARKET, True)
    assert early["provisional"] is True and MARKET not in rig.disk()["settled"]
    # the fill lands after the close
    rig.venue.fill("v1")
    got = rig.ex.poll()
    assert [f["venue_order_id"] for f in got["fills"]] == ["v1"]
    assert rig.ex.inventory(MARKET)["UP"]["qty"] == FIRST[2]
    assert rig.ex.live_orders() == {}
    assert MARKET in rig.ex.pending_settlement()
    won = rig.ex.settle(MARKET, True)
    assert won["provisional"] is False
    assert won["redemption_total"] == FIRST[2]


def test_next_windows_step_books_the_previous_windows_late_fill(
        rig, armed, monkeypatch):
    """The live loop's own path: step() on the NEXT market polls first,
    and poll() is ledger-wide, not market-scoped."""
    _close_with_cancel_pending(rig)
    rig.venue.fill("v1", "0.10")                    # partial, still pending
    rep = rig.tick(300).step(market=OTHER_5M)
    assert any(f["venue_order_id"] == "v1" for f in rep["fills"])
    assert rig.ex.inventory(MARKET)["UP"]["qty"] == D("0.10")
    rig.venue.fill("v1")                            # remainder
    rig.ex.poll()
    assert rig.ex.inventory(MARKET)["UP"]["qty"] == FIRST[2]   # booked once


def test_late_fill_survives_a_restart_between_close_and_fill(rig, armed):
    _close_with_cancel_pending(rig)
    ex = rig.restart()
    assert list(ex.live_orders())                  # still OPEN on disk
    rig.venue.fill("v1")
    ex.poll()
    assert ex.inventory(MARKET)["UP"]["qty"] == FIRST[2]


class _PendingCancelVenue(Venue):
    """The venue says PENDING_CANCEL with quantity left: not terminal."""

    def order(self, oid):
        row = super().order(oid)
        if oid in self.retired and row["state"] != "ORDER_STATE_FILLED":
            row["state"] = "ORDER_STATE_PENDING_CANCEL"
            row["leavesQuantity"] = str(D(row["quantity"]) -
                                        D(row["cumQuantity"]))
        return row


def test_pending_cancel_state_stays_open_and_its_fill_is_booked(
        tmp_path, armed):
    rig = Rig(tmp_path, venue=_PendingCancelVenue())
    opened(rig)
    rep = rig.ex.end_of_window(MARKET)
    assert [s["venue_order_id"] for s in rep["still_open"]] == ["v1"]
    assert rig.ex.settle(MARKET, False)["provisional"] is True
    rig.venue.fill("v1")
    rig.ex.poll()
    assert rig.ex.inventory(MARKET)["UP"]["qty"] == FIRST[2]
    assert rig.ex.live_orders() == {}


def test_settlement_recovery_records_nothing_while_an_order_is_open(
        rig, armed):
    _close_with_cancel_pending(rig)
    rig.venue.fill("v1", "0.10")
    rig.ex.poll()

    class T:
        @staticmethod
        def settlement(market):
            return {"terminal": True, "settlement_px": D(1),
                    "not_terminal_reason": None}
    out = R.recover_settlements(rig.ex, lambda m: T())
    assert [x["why"] for x in out["left"]] == ["PROVISIONAL"]
    assert MARKET not in rig.disk()["settled"]
    rig.venue.fill("v1")
    rig.ex.poll()
    out = R.recover_settlements(rig.ex, lambda m: T())
    assert [x["market"] for x in out["recovered"]] == [MARKET]
    assert rig.disk()["settled"][MARKET]["redemption_total"] == str(FIRST[2])
