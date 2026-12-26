"""Exercise first-check refusal through the transport with no external I/O."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from src import l5_pmus_transport as T, l5_preview_gate as PG


@pytest.mark.parametrize("side", ["UP", "DOWN"])
@pytest.mark.parametrize("fault", ["currency", "no_currency", "bare_price",
                                   "post_only", "numeric_flag", "null_flag",
                                   "exact", "flag_absent"])
def test_native_ioc_echo(side, fault):
    market = "cpc-btc-updown-5m-2030-01-01-1200z"
    intent = dict(side=side, action="BUY", mode="TAKER", post_only=False,
                  qty=".50", market=market, price=".47", reason="TAKER_OPEN_COMPLETE",
                  btc5m_first_check_ioc=True)
    paths = []

    def capture(method, path, body, api):
        paths.append(path)
        if path == "/v1/orders":
            return {"order_id": "offline"}
        order = deepcopy(body["request"])
        if fault == "currency":
            order["price"]["currency"] = "EUR"
        elif fault == "no_currency":
            del order["price"]["currency"]
        elif fault == "bare_price":
            order["price"] = order["price"]["value"]
        elif fault == "flag_absent":
            del order["participateDontInitiate"]
        elif fault in ("post_only", "numeric_flag", "null_flag"):
            order["participateDontInitiate"] = dict(post_only=True, numeric_flag=0,
                                                     null_flag=None)[fault]
        return {"order": order}

    session = SimpleNamespace(series="BTC5M", market_slug=market, _request=capture,
                              _require_armed=lambda: None)
    if fault in ("exact", "flag_absent"):
        assert T.PmusTransport.submit(session, intent) == {"order_id": "offline"}
        assert paths == ["/v1/order/preview", "/v1/orders"]
    else:
        with pytest.raises(PG.PreviewRefused):
            T.PmusTransport.submit(session, intent)
        assert paths == ["/v1/order/preview"]


@pytest.mark.parametrize("side", ["UP", "DOWN"])
@pytest.mark.parametrize("fault", [
    "side", "intent", "both", "null_side", "null_intent", "negative", "over",
    "nan", "non_numeric", "boolean", "sum", "new_missing_size", "pending_fill",
    "short_filled", "open_canceled", "bad_partial", "unknown_state",
    "valid_new", "valid_fill", "valid_partial", "valid_cancel", "valid_cancel_partial",
])
def test_native_ioc_derived_direction_and_quantities(side, fault):
    """Exercise both YES-denominated directions and terminal remainders."""
    from tests.test_l5_btc5m_first_check_wire import BASE, M
    paths = []
    yes = side == "UP"
    book = ["ORDER_SIDE_SELL", "ORDER_SIDE_BUY"]
    direction = ["ORDER_INTENT_BUY_SHORT", "ORDER_INTENT_BUY_LONG"]
    changes = {
        "side": dict(side=book[not yes]),
        "intent": dict(intent=direction[not yes]),
        "both": dict(side=book[not yes], intent=direction[not yes]),
        "null_side": dict(side=None),
        "null_intent": dict(intent=None),
        "negative": dict(cumQuantity="-.01"),
        "over": dict(leavesQuantity=".51"),
        "nan": dict(cumQuantity="NaN"),
        "non_numeric": dict(leavesQuantity="unknown"),
        "boolean": dict(cumQuantity=False),
        "sum": dict(state="ORDER_STATE_PARTIALLY_FILLED", cumQuantity=".25",
                    leavesQuantity=".26"),
        "new_missing_size": dict(leavesQuantity=".49"),
        "pending_fill": dict(cumQuantity=".25", leavesQuantity=".25"),
        "short_filled": dict(state="ORDER_STATE_FILLED", cumQuantity=".49", leavesQuantity=0),
        "open_canceled": dict(state="ORDER_STATE_CANCELED"),
        "bad_partial": dict(state="ORDER_STATE_PARTIALLY_FILLED", cumQuantity=".25",
                            leavesQuantity=".24"),
        "unknown_state": dict(state="ORDER_STATE_UNKNOWN"),
        "valid_new": {},
        "valid_fill": dict(state="ORDER_STATE_FILLED", cumQuantity=".50", leavesQuantity=0),
        "valid_partial": dict(state="ORDER_STATE_PARTIALLY_FILLED", cumQuantity=".25",
                              leavesQuantity=".25"),
        "valid_cancel": dict(state="ORDER_STATE_CANCELED", leavesQuantity=0),
        "valid_cancel_partial": dict(state="ORDER_STATE_CANCELED", cumQuantity=".25",
                                     leavesQuantity=0),
    }

    def capture(method, path, body, api):
        assert method == "POST"
        paths.append(path)
        if path == "/v1/orders":
            assert body == proposed[0]
            return {"order_id": "offline"}
        proposed.append(deepcopy(body["request"]))
        order = dict(proposed[0], side=book[yes], intent=direction[yes],
                     state="ORDER_STATE_PENDING_NEW", cumQuantity=0, leavesQuantity=.50)
        order.update(changes[fault])
        return {"order": order}

    proposed = []
    session = SimpleNamespace(series="BTC5M", market_slug=M, _request=capture,
                              _require_armed=lambda: None)
    request = dict(BASE, side=side)
    if fault.startswith("valid_"):
        assert T.PmusTransport.submit(session, request) == {"order_id": "offline"}
        assert paths == ["/v1/order/preview", "/v1/orders"]
    else:
        with pytest.raises(PG.PreviewRefused):
            T.PmusTransport.submit(session, request)
        assert paths == ["/v1/order/preview"]
        assert session.submit_stage == "PREVIEW_ECHO_VALIDATION"
        assert not session.order_post_attempted
