"""Owner #251 7592640485: an order not yet read terminal stays reserved,
including a cancel that may race a late fill, across pending settlement."""
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X


def _sess(orders, settled=(), inv=None):
    s = SimpleNamespace(_ledger={"orders": orders, "settled": list(settled)},
                        _ledger_ok=True)
    inv = inv or {}

    def inventory(m):
        return inv.get(m, {C.UP: {"cost": D("0"), "qty": D("0")},
                           C.DOWN: {"cost": D("0"), "qty": D("0")}})
    s.inventory = inventory
    s.pending_settlement = lambda: X.Btc5mExecutor.pending_settlement(s)
    return s


def _o(m, state, qty="1", filled="0", px="0.05", **kw):
    #: resting maker orders, stated as such: a working order whose row does
    #: not say it is post-only is counted with the taker fee on its remainder
    #: (tests/test_l5_btc5m_fee_net_stops.py)
    return dict(market=m, state=state, qty=qty, filled_qty=filled,
                price=px, **{"post_only": True, **kw})


def test_cancel_pending_order_in_other_market_is_reserved_in_full():
    s = _sess({"a": _o("w1", X.LIVE, cancel_requested=True)})
    assert X.Btc5mExecutor.pending_worst_case_usd(s, exclude="w2") == D("0.05")


def test_uncertain_order_reserved_and_excluded_market_not_counted():
    s = _sess({"a": _o("w1", X.UNCERTAIN), "b": _o("w2", X.LIVE)})
    assert X.Btc5mExecutor.pending_worst_case_usd(s, exclude="w2") == D("0.05")


def test_late_fill_moves_cost_from_open_to_filled_never_double_frees():
    inv = {"w1": {C.UP: {"cost": D("0.03"), "qty": D("0.6")},
                  C.DOWN: {"cost": D("0"), "qty": D("0")}}}
    # 0.6 of 1.0 filled at 0.05, cancel still pending on the remaining 0.4
    s = _sess({"a": _o("w1", X.LIVE, filled="0.6", cancel_requested=True)},
              inv=inv)
    assert X.Btc5mExecutor.pending_worst_case_usd(s) == D("0.03") + D("0.4") * D("0.05")


def test_terminal_order_releases_open_part_but_keeps_filled_until_settled():
    inv = {"w1": {C.UP: {"cost": D("0.03"), "qty": D("0.6")},
                  C.DOWN: {"cost": D("0"), "qty": D("0")}}}
    s = _sess({"a": _o("w1", X.CANCELLED, filled="0.6")}, inv=inv)
    assert X.Btc5mExecutor.pending_worst_case_usd(s) == D("0.03")
    s2 = _sess({"a": _o("w1", X.CANCELLED, filled="0.6")}, settled=["w1"],
               inv=inv)
    assert X.Btc5mExecutor.pending_worst_case_usd(s2) == D("0")


def test_unreadable_open_price_fails_closed():
    s = _sess({"a": _o("w1", X.LIVE, px=None)})
    with pytest.raises(X.PendingSettlementUnreadable):
        X.Btc5mExecutor.pending_worst_case_usd(s)


def test_room_after_reservation_never_exceeds_cap():
    room = D("0.087")
    s = _sess({"a": _o("w1", X.LIVE, qty="1", px="0.05", cancel_requested=True)})
    left = room - X.Btc5mExecutor.pending_worst_case_usd(s, exclude="w2")
    assert left == D("0.037")
