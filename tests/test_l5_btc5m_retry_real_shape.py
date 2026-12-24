"""The zero-fill retry's confirmation against the venue's RECORDED response.

The field set below is what `/v1/order/{id}` returned for cancelled, unfilled
BTC5m limit orders (good-till-cancel, cancelled by exact id) in the GET-only
recovery run of 2026-12-22. Identifiers and market names are replaced; field
names, types and enum values are as recorded. The recovery order is sent as
the same order type and cancelled the same way.

This pins that a legitimate cancelled order is accepted on both sides, so a
later change to the confirmation cannot silently turn every real response
into a refusal, and that each deviation from the recorded shape still refuses.
It is not evidence about any future response: if the venue changes a field,
the retry refuses and does not proceed.
"""
from __future__ import annotations

import pytest

from src import l5_btc5m_execution as X

C = X.C
VID, MKT = "ID0000000001", "mkt-btc-updown-5m"


def recorded(side, wire, qty):
    up = side == C.UP
    money = lambda v: {"value": v, "currency": "USD"}     # noqa: E731
    return {
        "id": VID, "marketSlug": MKT,
        "side": "ORDER_SIDE_BUY" if up else "ORDER_SIDE_SELL",
        "type": "ORDER_TYPE_LIMIT", "price": money(wire), "quantity": qty,
        "cumQuantity": 0, "leavesQuantity": 0,
        "tif": "TIME_IN_FORCE_GOOD_TILL_CANCEL", "goodTillTime": None,
        "intent": "ORDER_INTENT_BUY_LONG" if up else "ORDER_INTENT_BUY_SHORT",
        "marketMetadata": {"slug": MKT, "outcome": "Yes" if up else "No"},
        "state": "ORDER_STATE_CANCELED",
        "commissionNotionalTotalCollected": money("0.0000"),
        "commissionsBasisPoints": "0", "makerCommissionsBasisPoints": "0",
        "avgPx": money("0.0000"), "cashOrderQty": money("0.0000"),
        "insertTime": "2026-12-22T02:55:07.979577885Z",
        "createTime": "2026-12-22T02:55:07.978004395Z",
        "outcomeSide": "OUTCOME_SIDE_YES" if up else "OUTCOME_SIDE_NO",
        "action": "ORDER_ACTION_BUY",
        "manualOrderIndicator": "MANUAL_ORDER_INDICATOR_AUTOMATIC",
        "lastTransactTime": "2026-12-22T02:55:17.261157285Z",
        "estimatedAmount": money("0.345"), "principal": money("0.345"),
        "estimatedCommission": money("0"),
    }


def row(side, own, qty):
    return {"venue_order_id": VID, "market": MKT, "qty": qty, "side": side,
            "price": own}


@pytest.mark.parametrize("side,wire,own,qty", [
    (C.DOWN, "0.31", "0.69", 0.5),      # as recorded: DOWN quoted on the YES side
    (C.UP, "0.61", "0.61", 0.5),
    (C.UP, "0.08", "0.08", 0.11),
    (C.DOWN, "0.4", "0.60", 0.02),      # the venue drops a trailing zero
    (C.UP, "0.33", "0.33", 0.5),        # the 01:40Z recovery price
    (C.DOWN, "0.67", "0.33", 0.5),
])
def test_the_recorded_cancelled_shape_is_accepted(side, wire, own, qty):
    got = recorded(side, wire, qty)
    assert X._retry_order_fault(got, row(side, own, str(qty))) is None
    assert X._retry_read_fault(got, row(side, own, str(qty))) is None


@pytest.mark.parametrize("change,why", [
    ({"id": "ID0000000002"}, "ORDER_ID_MISMATCH"),
    ({"marketSlug": "another-market"}, "ORDER_MARKET_MISMATCH"),
    ({"quantity": 0.25}, "ORDER_QUANTITY_MISMATCH"),
    ({"side": "ORDER_SIDE_BUY"}, "ORDER_SIDE_MISMATCH"),
    ({"intent": "ORDER_INTENT_BUY_LONG"}, "ORDER_SIDE_MISMATCH"),
    ({"outcomeSide": "OUTCOME_SIDE_YES"}, "ORDER_SIDE_MISMATCH"),
    ({"action": "ORDER_ACTION_SELL"}, "ORDER_SIDE_MISMATCH"),
    ({"price": {"value": "0.33", "currency": "USD"}}, "ORDER_LIMIT_MISMATCH"),
    ({"avgPx": {"value": "0.3300", "currency": "USD"}}, "ZERO_FILL_CONTRADICTION"),
    ({"commissionNotionalTotalCollected": {"value": "0.0100", "currency": "USD"}},
     "ZERO_FILL_CONTRADICTION"),
    ({"state": "ORDER_STATE_FILLED"}, "NOT_CANCELLED"),
    ({"state": "ORDER_STATE_PARTIALLY_FILLED"}, "NOT_CANCELLED"),
    ({"cumQuantity": 0.1}, "FILL_NOT_ZERO"),
    ({"leavesQuantity": 0.5}, "LEAVES_NOT_ZERO"),
    ({"leavesQuantity": None}, "LEAVES_NOT_ZERO"),
])
def test_each_deviation_from_the_recorded_shape_refuses(change, why):
    got = recorded(C.DOWN, "0.67", 0.5)
    got.update(change)
    assert X._retry_read_fault(got, row(C.DOWN, "0.33", "0.5")) == why


@pytest.mark.parametrize("missing,why", [
    ("id", "ORDER_ID_MISMATCH"),
    ("leavesQuantity", "LEAVES_NOT_ZERO"),
    ("cumQuantity", "FILL_NOT_ZERO"),
    ("state", "NOT_CANCELLED"),
])
def test_a_missing_required_field_refuses(missing, why):
    got = recorded(C.UP, "0.33", 0.5)
    del got[missing]
    assert X._retry_read_fault(got, row(C.UP, "0.33", "0.5")) == why


def test_the_recorded_shape_is_what_the_transport_hands_over():
    """`transport.order` unwraps the venue's {"order": {...}} envelope; the
    confirmation is written against the inner object."""
    from src import l5_pmus_transport as T
    inner = recorded(C.UP, "0.33", 0.5)
    asked = []

    class _T(T.PmusTransport):
        def __init__(self):                                # no network, no keys
            pass

        def _get(self, path):
            asked.append(path)
            return {"order": dict(inner)}

    got = _T().order(VID)
    assert asked == ["/v1/order/%s" % VID]
    assert got == inner
    assert X._retry_read_fault(got, row(C.UP, "0.33", "0.5")) is None
