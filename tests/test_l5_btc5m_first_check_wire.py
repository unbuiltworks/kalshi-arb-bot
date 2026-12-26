"""Exercise the production preview/submit method with an in-memory HTTP boundary."""
from decimal import Decimal as D
from types import SimpleNamespace
import pytest

from src import l5_order_body as OB, l5_pmus_transport as T, l5_preview_gate as PG

M = "cpc-btc-updown-5m-2030-01-01-1200z"
BASE = dict(side="UP", action="BUY", mode="TAKER", post_only=False, qty=".50",
            market=M, price=".47", reason="TAKER_OPEN_COMPLETE", btc5m_first_check_ioc=True)


def recorder(tif):
    calls = []

    def capture(method, path, body, api):
        assert method == "POST"
        calls.append((path, body))
        if path == "/v1/order/preview":
            echoed = dict(body["request"])
            if tif is None:
                echoed.pop("tif")
            else:
                echoed["tif"] = tif
            return {"order": echoed}
        assert path == "/v1/orders"
        return {"order_id": "fixture"}

    return SimpleNamespace(series="BTC5M", market_slug=M, _request=capture,
                           _require_armed=lambda: None), calls


@pytest.mark.parametrize("side,wire_price", [("UP", ".47"), ("DOWN", ".53")])
def test_only_first_check_recovery_uses_native_ioc(side, wire_price):
    transport, calls = recorder(OB.TIF_IOC)
    intent = dict(BASE, side=side)
    assert T.PmusTransport.submit(transport, intent) == {"order_id": "fixture"}
    (preview, wrapper), (post, body) = calls
    assert preview == "/v1/order/preview" and post == "/v1/orders"
    assert wrapper == {"request": body}
    assert body["type"] == "ORDER_TYPE_LIMIT" and body["tif"] == OB.TIF_IOC
    assert body["participateDontInitiate"] is False
    assert D(body["price"]["value"]) == D(wire_price) and body["quantity"] == .5
    assert "btc5m_first_check_ioc" not in body
    legacy = dict(intent)
    del legacy["btc5m_first_check_ioc"]
    assert OB.from_intent(legacy, M) == dict(body, tif=OB.TIF_GTC)
    maker = OB.from_intent(dict(legacy, mode="MAKER", post_only=True), M)
    assert maker["participateDontInitiate"] and maker["tif"] == OB.TIF_GTC


@pytest.mark.parametrize("changed", [None, OB.TIF_GTC, OB.TIF_FOK])
def test_mismatched_or_absent_preview_lifetime_never_posts(changed):
    transport, calls = recorder(changed)
    with pytest.raises(PG.PreviewRefused):
        T.PmusTransport.submit(transport, BASE)
    assert [c[0] for c in calls] == ["/v1/order/preview"]


@pytest.mark.parametrize("changes", [
    {"post_only": True}, {"mode": "MAKER"}, {"action": "SELL"}, {"market": "other"},
    {"reason": "OTHER"}, {"btc5m_first_check_ioc": "ON"}, {"side": "other"}])
def test_broken_ioc_marker_cannot_fall_back_to_gtc(changes):
    transport, calls = recorder(OB.TIF_IOC)
    with pytest.raises(ValueError):
        T.PmusTransport.submit(transport, dict(BASE, **changes))
    assert not calls
