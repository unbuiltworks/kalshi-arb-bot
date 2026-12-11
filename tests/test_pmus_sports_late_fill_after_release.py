"""LIVE 2026-11-17 aec-itfwo-carlee-varpan: the market was released flat,
then a resting order of ours filled 5 contracts that never became a FILL
row (INVENTORY_RECONCILE: venue net 5, book 0; book $4.00 too high).

1. A fill arriving on an order of a market already marked done/released is
   recorded (FILL row, position, cost), and a flat-released market holding
   contracts again is made active.
2. A market is not released while an order is open, cancel-pending, or a
   submission is unresolved.
"""
from decimal import Decimal as D

import pytest

from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_two_sided import FakeVenue

S = "aec-x"


@pytest.fixture
def eng(tmp_path):
    v = FakeVenue()
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    e._sleep = lambda s: None
    e.b.m(S)
    return e, v


def _place(e, side="YES", px="0.80", qty="5"):
    e.place(S, side, D(px), D(qty), "rn1_open")
    return max(e.b.m(S)["orders"])


def _release_flat(e):
    mk = e.b.m(S)
    mk["done"] = True
    mk["released_flat"] = 1.0


def test_fill_after_market_marked_flat_is_recorded(eng, capsys):
    e, v = eng
    oid = _place(e)
    _release_flat(e)                      # book still has the order open
    assert S not in e.active()
    v.orders[oid].update(filled=D("5"), open=False)   # fills after release
    assert e.poll_released_orders() == 1
    mk = e.b.m(S)
    assert D(mk["pos"]["YES"]) == D("5")
    assert D(mk["cost"]["YES"]) == D("4.00")
    assert mk["orders"][oid]["open"] is False
    out = capsys.readouterr().out
    assert '"FILL"' in out
    assert "LATE_FILL_AFTER_RELEASE" in out
    assert S in e.active()                 # inventory managed again


def test_partial_late_fill_then_rest_while_cancel_pending(eng):
    """Closed market (never reactivated): the order is read on every pass
    while its cancel is pending, and each new fill is recorded once."""
    e, v = eng
    oid = _place(e)
    e.b.m(S).update(done=True, closed=True)
    v.orders[oid].update(filled=D("2"), open=True)    # cancel still pending
    assert e.poll_released_orders() == 1
    assert e.b.m(S)["orders"][oid]["open"] is True
    v.orders[oid].update(filled=D("5"), open=False)
    assert e.poll_released_orders() == 1
    assert D(e.b.m(S)["pos"]["YES"]) == D("5")        # counted once
    assert e.poll_released_orders() == 0


def test_closed_market_records_fill_but_stays_closed(eng):
    e, v = eng
    oid = _place(e)
    mk = e.b.m(S)
    mk["done"] = True
    mk["closed"] = True
    v.orders[oid].update(filled=D("5"), open=False)
    assert e.poll_released_orders() == 1
    assert D(mk["pos"]["YES"]) == D("5")
    assert S not in e.active()


def test_orphan_adopted_into_released_market_then_filled(eng):
    """The order is unknown to the book, venue-open in a released market:
    the sweep adopts it, its cancel stays pending, and it then fills."""
    e, v = eng
    v.orders["ox"] = {"slug": S, "side": "YES", "px": D("0.80"),
                      "qty": D("5"), "filled": D(0), "open": True}
    _release_flat(e)
    v.cancel = lambda oid: True            # cancel accepted, not applied
    e.v.cancel_fast = None
    e.orphan_sweep([{"id": "ox", "marketSlug": S,
                     "manualOrderIndicator":
                         "MANUAL_ORDER_INDICATOR_AUTOMATIC"}])
    assert e.b.m(S)["orders"]["ox"]["open"] is True
    v.orders["ox"].update(filled=D("5"), open=False)
    assert e.poll_released_orders() == 1
    assert D(e.b.m(S)["pos"]["YES"]) == D("5")


def test_release_blocked_while_order_open_or_cancel_pending(eng):
    e, v = eng
    assert e.release_blocker(S) is None
    oid = _place(e)
    assert e.release_blocker(S) == "order_open_or_cancel_pending"
    e.b.m(S)["orders"][oid]["open"] = False
    assert e.release_blocker(S) is None


def test_release_blocked_while_submission_unresolved(eng):
    e, v = eng
    rid = e.reserve_order(S, "YES", "0.80", "5", "rn1_open")
    assert e.release_blocker(S) == "submission_unresolved"
    e.release_reservation(rid)
    assert e.release_blocker(S) is None


def test_status_pending_cancel_stays_open(eng):
    e, v = eng
    real = M.Venue.status_from

    class _Micro:
        @staticmethod
        def authoritative_fill(o, q, accept_partial=True):
            return None

    class _V:
        micro = _Micro()
    st = real(_V(), {"state": "ORDER_STATE_PENDING_CANCEL"})
    assert st["open"] is True
