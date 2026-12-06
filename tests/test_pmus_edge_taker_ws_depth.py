"""Same-market atomic WS depth: no order transport, no network."""
from decimal import Decimal as D
from types import SimpleNamespace
import pytest
from src import pmus_two_sided_ws as W
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_edge_taker import _setup, _taker_sends
from tests.test_pmus_sports_continuous_controller import SLUG

def book(slug=SLUG, bid=".55", ask=".56", bq="12", aq="900"):
    return {"marketData": {"marketSlug": slug, "bestBid": {"value": bid},
            "bestAsk": {"value": ask},
            "bids": [{"px": {"value": bid}, "qty": bq}],
            "offers": [{"px": {"value": ask}, "qty": aq}]}}

def make_ws(monkeypatch):
    monkeypatch.setenv("PMUS_EDGE_TAKER_WS_DEPTH", "1")
    w = W.TwoSidedWs(clock=lambda: 10., fresh_s=3., log=lambda *a, **k: None)
    w.connected = True
    w.conn_id = 1
    w.set_slugs([SLUG, "other"])
    return w

def test_fractional_depth_and_same_price_size_update(monkeypatch):
    w = make_ws(monkeypatch)
    w.ingest(book(bq="12.35"), now=10.)
    assert w.fresh_depth(SLUG, now=11.)["bid_qty"] == D("12.35")
    w.ingest(book(bq="9.25"), now=11.)
    assert w.fresh_depth(SLUG, now=11.)["bid_qty"] == D("9.25")

def test_other_market_cannot_refresh_depth(monkeypatch):
    w = make_ws(monkeypatch)
    w.ingest(book(), now=10.)
    w.ingest(book(slug="other"), now=14.)
    assert w.fresh_depth(SLUG, now=14.) is None
    assert w.fresh_depth("other", now=14.) is not None

def test_disconnect_reconnect_and_unsubscribe_invalidate(monkeypatch):
    w = make_ws(monkeypatch)
    w.ingest(book(), now=10.)
    w.connected = False
    assert w.fresh_depth(SLUG, now=10.) is None
    w.connected = True
    w.conn_id += 1
    assert w.fresh_depth(SLUG, now=10.) is None
    w.ingest(book(), now=11.)
    assert w.fresh_depth(SLUG, now=11.) is not None
    w.set_slugs(["other"])
    w.set_slugs([SLUG, "other"])
    assert w.fresh_depth(SLUG, now=11.) is None

@pytest.mark.parametrize("change", [
    {"bestBid": {"value": ".54"}},
    {"bids": []},
    {"offers": [{"px": ".56", "qty": "0"}]},
    {"offers": [{"px": ".56", "qty": "NaN"}]},
    {"offers": [{"px": ".55", "qty": "1"}]},
    {"bids": [{"px": ".55", "qty": "2"}, {"px": ".55", "qty": "3"}]},
])
def test_bad_depth_invalidates_previous_snapshot(monkeypatch, change):
    w = make_ws(monkeypatch)
    w.ingest(book(), now=10.)
    bad = book()
    bad["marketData"].update(change)
    w.ingest(bad, now=11.)
    assert w.fresh_depth(SLUG, now=11.) is None

def test_bbo_only_never_carries_old_quantities(monkeypatch):
    w = make_ws(monkeypatch)
    w.ingest(book(), now=10.)
    w.ingest({"marketSlug": SLUG, "bestBid": ".55", "bestAsk": ".56"}, now=11.)
    assert w.fresh_depth(SLUG, now=11.) is None

def test_flag_off_keeps_depth_unavailable(monkeypatch):
    monkeypatch.delenv("PMUS_EDGE_TAKER_WS_DEPTH", raising=False)
    w = W.TwoSidedWs(clock=lambda: 10., fresh_s=3.)
    w.connected = True
    w.set_slugs([SLUG])
    w.ingest(book(), now=10.)
    assert w.fresh_depth(SLUG, now=10.) is None

def test_entry_uses_ws_even_if_rest_depth_mismatches(bb, monkeypatch):
    e, v, _ = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_WS_DEPTH", True)
    monkeypatch.setattr(M, "EDGE_TAKER_DEPTH_MATCH", True)
    w = make_ws(monkeypatch)
    w.ingest(book(), now=10.)
    monkeypatch.setattr(v, "ws", w, raising=False)
    monkeypatch.setattr(v, "top_depth", lambda s: {
        "bid": D(".54"), "ask": D(".56"), "bid_qty": D("1"), "ask_qty": D("1")})
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == [("YES", D(".56"), "BUY")]

def test_no_ws_depth_does_not_fall_back_to_rest(bb, monkeypatch):
    e, v, _ = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_WS_DEPTH", True)
    monkeypatch.setattr(v, "ws", SimpleNamespace(fresh_depth=lambda s: None),
                        raising=False)
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []

def test_recheck_both_touches_and_minimum_depth(bb, monkeypatch):
    e, v, _ = _setup(bb, monkeypatch)
    w = make_ws(monkeypatch)
    monkeypatch.setattr(v, "ws", w, raising=False)
    e.b.m(SLUG)["edge_taker"] = {"sig": ["YES", ".55", ".56", ".70"]}
    w.ingest(book(), now=10.)
    assert e._et_ws_depth_block(SLUG, "YES", D(".56"), D("1")) is None
    w.ingest(book(bid=".54"), now=10.)
    assert e._et_ws_depth_block(SLUG, "YES", D(".56"), D("1")) == "ws_entry_touch_changed"
    w.ingest(book(bq="2"), now=10.)
    assert e._et_ws_depth_block(SLUG, "YES", D(".56"), D("1")).startswith("thin_touch:")
    assert e._et_ws_depth_block(SLUG, "YES", D(".56"), D("3")) == "ws_depth_insufficient"

def test_no_side_complement_uses_both_touches(bb, monkeypatch):
    e, v, _ = _setup(bb, monkeypatch)
    w = make_ws(monkeypatch)
    monkeypatch.setattr(v, "ws", w, raising=False)
    e.b.m(SLUG)["edge_taker"] = {"sig": ["NO", ".55", ".56", ".30"]}
    w.ingest(book(), now=10.)
    assert e._et_ws_depth_block(SLUG, "NO", D(".45"), D("1")) is None
    w.ingest(book(ask=".57"), now=10.)
    assert e._et_ws_depth_block(SLUG, "NO", D(".45"), D("1")) == "ws_entry_touch_changed"
