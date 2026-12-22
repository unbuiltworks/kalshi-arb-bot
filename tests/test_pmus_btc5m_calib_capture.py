"""BTC5m calibration capture: off-parity, timestamp/strike/settle semantics,
event-driven depth, public-trade labelling, storage guards. No network."""
import json
import types

import pytest

from src import pmus_btc5m_calib_capture as C
from src import pmus_ws_evidence_recorder as base

WS = 1796907600          # 2026-12-10T13:00:00Z
WE = WS + 300
SLUG = "cpc-btc-updown-5m-2026-12-10-1300z"


def _rows(root):
    out = []
    for p in sorted((root / "calib").glob("*.jsonl")):
        out += [json.loads(x) for x in p.read_text().splitlines()]
    return out


def _fake_http(candles, settled=False):
    def http(path):
        if path.startswith("/v1/asset-prices/history"):
            return {"series": [{"candles": candles}]}, \
                "Thu, 10 Dec 2026 13:04:30 GMT"
        terms = {"indexSymbol": "BRTI",
                 "windowStart": "2026-12-10T13:00:00Z",
                 "windowEnd": "2026-12-10T13:05:00Z",
                 "priceToBeat": {"value": "48221.52", "currency": "USD"}}
        if settled:
            terms["settlementPrice"] = {"value": "48536.52"}
        return {"market": {"slug": path.rsplit("/", 1)[1], "closed": settled,
                           "outcomePrices": '["1","0"]',
                           "assetPriceTerms": terms}}, None
    return http


def test_off_parity(monkeypatch, tmp_path):
    monkeypatch.delenv(C.FLAG_ENV, raising=False)
    monkeypatch.setenv("PMUS_WS_ROOT", str(tmp_path))
    before = base.apply_events
    assert C.install(base) is None
    assert base.apply_events is before
    assert not (tmp_path / "calib").exists()
    for v in ("0", "true", "yes", " 2"):
        monkeypatch.setenv(C.FLAG_ENV, v)
        assert C.install(base) is None
        assert base.apply_events is before


def test_on_wrapper_preserves_state_output(monkeypatch, tmp_path):
    monkeypatch.setenv(C.FLAG_ENV, "1")
    monkeypatch.setenv("PMUS_WS_ROOT", str(tmp_path))
    fake = types.SimpleNamespace(apply_events=base.apply_events,
                                 _walk_market_events=base._walk_market_events)
    monkeypatch.setattr(C.Capture, "run_forever", lambda self: None)
    cap = C.install(fake)
    msg = {"marketData": {"marketSlug": SLUG,
                          "bids": [{"px": {"value": "0.48"}, "qty": "10"}],
                          "offers": [{"px": {"value": "0.52"}, "qty": "7"}]}}
    s_on, s_off = {}, {}
    fake.apply_events(s_on, msg, 1.0)
    base.apply_events(s_off, msg, 1.0)
    assert s_on == s_off
    assert cap is not None


def test_index_strike_model_settle(tmp_path):
    clock = [WE + 10.0]
    candles = [{"timestamp": t, "close": "%.2f" % (48000 + t - WS),
                "tickCount": 60} for t in range(WS - 120, WE + 1)]
    candles.append({"timestamp": WE + 1, "close": "1", "tickCount": 59})
    cap = C.Capture(C.Sink(tmp_path, 10 ** 9, 0, lambda p: 10 ** 12),
                    http=_fake_http(candles, settled=True),
                    clock=lambda: clock[0])
    cap.poll_market(SLUG)
    cap.poll_index()
    rows = _rows(tmp_path)
    kinds = {r["kind"] for r in rows}
    assert {"strike", "index", "clock", "model"} <= kinds
    idx = [r for r in rows if r["kind"] == "index"]
    assert all(r["tick_count"] == 60 for r in idx)          # partial dropped
    model = [r for r in rows if r["kind"] == "model"]
    # the last model row is the settlement candle: windowEnd-1, 0 left
    assert model[-1]["event_ts"] == WE - 1
    assert model[-1]["seconds_left"] == 0
    assert all(r["slug"] == SLUG for r in model)
    cap.poll_market(SLUG)
    st = [r for r in _rows(tmp_path) if r["kind"] == "settle"]
    assert len(st) == 1
    assert st[0]["own_candle_we_m1"] == 48000 + 299
    cap.poll_market(SLUG)
    assert len([r for r in _rows(tmp_path) if r["kind"] == "settle"]) == 1


def test_candle_window_assignment():
    cap = C.Capture(C.Sink("/nonexistent", 0, 0), http=lambda p: None)
    cap.strikes = {SLUG: {"slug": SLUG}, C.window_slug(WS - 300): {"x": 1}}
    assert cap._live_strike(WS) == {"slug": SLUG}
    assert cap._live_strike(WE - 1) == {"slug": SLUG}
    assert cap._live_strike(WS - 1) == {"x": 1}     # prior window's settle


def test_depth_on_change_only_and_public_trades(tmp_path):
    cap = C.Capture(C.Sink(tmp_path, 10 ** 9, 0, lambda p: 10 ** 12),
                    http=lambda p: None)
    book = {"marketSlug": SLUG,
            "bids": [{"px": "0.4%d" % i, "qty": "1"} for i in range(8)],
            "offers": [{"px": "0.6%d" % i, "qty": "1"} for i in range(8)]}
    w = base._walk_market_events
    cap.observe(book, 1.0, w)
    cap.observe(book, 2.0, w)                      # unchanged -> no row
    book2 = dict(book, bids=[{"px": "0.47", "qty": "3"}] + book["bids"])
    cap.observe(book2, 3.0, w)
    cap.observe({"marketSlug": "other-market", "bids": book["bids"]}, 4.0, w)
    cap.observe({"marketSlug": SLUG, "price": "0.5", "qty": "2",
                 "side": "BUY"}, 5.0, w)
    rows = _rows(tmp_path)
    depth = [r for r in rows if r["kind"] == "depth"]
    assert [r["recv_t"] for r in depth] == [1.0, 3.0]
    assert all(len(r["bids"]) == 5 for r in depth)
    tr = [r for r in rows if r["kind"] == "trade"]
    assert len(tr) == 1 and tr[0]["public"] is True
    blob = json.dumps(rows)
    for banned in ("order_id", "account", "wallet", "api_key"):
        assert banned not in blob


def test_budget_and_free_floor_refuse(tmp_path):
    s = C.Sink(tmp_path, 200, 0, lambda p: 10 ** 12)
    assert s.write({"kind": "x", "pad": "a" * 50})
    assert not s.write({"kind": "x", "pad": "a" * 200})
    s2 = C.Sink(tmp_path / "b", 10 ** 9, 100, lambda p: 99)
    assert not s2.write({"kind": "x"})
    assert s2.refused == 1


def test_dockerfile_ships_module():
    txt = open("deploy/pmus_ws_recorder/Dockerfile").read()
    assert "COPY src/pmus_btc5m_calib_capture.py" in txt


def test_status_reports_counts_without_ids(tmp_path):
    from src import pmus_btc5m_calib_capture as c
    sink = c.Sink(tmp_path, 10_000, 0, free_fn=lambda p: 123)
    cap = c.Capture(sink, http=lambda p: ({}, None))
    assert sink.write({"k": 1})
    st = cap.status()
    assert st["written"] == 1 and st["refused"] == 0
    assert st["free_bytes"] == 123 and st["max_bytes"] == 10_000
    assert set(st) == {"written", "refused", "bytes", "max_bytes",
                       "free_bytes", "min_free", "strikes", "settled",
                       "index_points"}


def test_depth_throttle_keeps_touch_changes(tmp_path):
    from src import pmus_btc5m_calib_capture as c
    sink = c.Sink(tmp_path, 10**9, 0, free_fn=lambda p: 10**12)
    cap = c.Capture(sink, http=lambda p: ({}, None))
    slug = "cpc-btc-updown-5m-2026-12-10-1430z"

    def book(bid2, bid1="0.50"):
        def walk(msg, events):
            events.append({"kind": "book", "slug": slug,
                           "bids": [[bid1, "10"], ["0.49", bid2]],
                           "asks": [["0.52", "10"]]})
        return walk
    cap.observe({}, 100.0, book("5"))     # first: written
    cap.observe({}, 100.2, book("6"))     # deeper churn <1s: skipped
    cap.observe({}, 100.4, book("6", "0.51"))  # touch change: written
    cap.observe({}, 101.5, book("7", "0.51"))  # deeper churn >=1s: written
    assert sink.written == 3


def test_depth_throttle_scoped_to_calib_depth_only(monkeypatch, tmp_path):
    """Throttled depth bursts never drop trades, settle rows, the base
    recorder's state (Sports/BTC5m markets, BBO, trades) or touch changes."""
    monkeypatch.setenv(C.FLAG_ENV, "1")
    monkeypatch.setenv("PMUS_WS_ROOT", str(tmp_path))
    monkeypatch.setattr(C.Capture, "run_forever", lambda self: None)
    fake = types.SimpleNamespace(apply_events=base.apply_events,
                                 _walk_market_events=base._walk_market_events)
    cap = C.install(fake)
    sports = "aec-nba-lal-bos-2026-12-10"
    s_on, s_off = {}, {}
    t = 10.0
    for i in range(50):                     # 50 deeper-only changes in 0.5s
        for slug in (SLUG, sports):
            msg = {"marketData": {"marketSlug": slug,
                   "bids": [{"px": {"value": "0.48"}, "qty": "10"},
                            {"px": {"value": "0.47"}, "qty": str(i + 1)}],
                   "offers": [{"px": {"value": "0.52"}, "qty": "7"}]}}
            fake.apply_events(s_on, msg, t)
            base.apply_events(s_off, msg, t)
        tr = {"marketSlug": SLUG, "price": "0.5", "qty": "1", "side": "BUY"}
        fake.apply_events(s_on, tr, t)
        base.apply_events(s_off, tr, t)
        t += 0.01
    assert s_on == s_off                    # base recorder streams unchanged
    rows = _rows(tmp_path)
    assert sum(r["kind"] == "depth" for r in rows) == 1
    assert sum(r["kind"] == "trade" for r in rows) == 50
    assert all(r["slug"] == SLUG for r in rows)
    cap.observe({"marketSlug": SLUG,
                 "bids": [{"px": "0.49", "qty": "1"}],
                 "offers": [{"px": "0.52", "qty": "7"}]}, t, base._walk_market_events)
    assert sum(r["kind"] == "depth" for r in _rows(tmp_path)) == 2
    cap.http = _fake_http([], settled=True)
    cap.clock = lambda: WE + 200
    cap.poll_market(SLUG)
    assert any(r["kind"] == "settle" for r in _rows(tmp_path))


@pytest.mark.parametrize("fields,expected", [
    ({"taker": {"side": "ORDER_SIDE_SELL"}}, "SELL"),
    ({"taker": {"side": "BUY"}}, "BUY"),
    ({"side": "SELL"}, "SELL"),
    ({"takerSide": "ORDER_SIDE_BUY", "taker": {"side": "BUY"}}, "BUY"),
    ({"taker": {"intent": "ORDER_INTENT_BUY_SHORT"}}, None),
    ({"side": "BUY", "taker": {"side": "ORDER_SIDE_SELL"}}, None),
    ({"side": "BUY", "maker": {"side": "BUY"}}, None),
    ({"maker": {"side": "BUY"}}, None),
    ({"taker": {"side": "UNKNOWN"}}, None),
    ({"taker": {"side": {"value": "BUY"}}}, None),
])
def test_calib_only_explicit_aggressor(fields, expected):
    rows = []
    cap = C.Capture(types.SimpleNamespace(write=rows.append))
    trade = {"marketSlug": SLUG, "price": {"value": "0.45"},
             "quantity": {"value": "0.50"}, **fields}
    cap.observe({"trade": trade}, 1.0, base._walk_market_events)
    assert len(rows) == 1 and rows[0]["public"] is True
    assert rows[0]["taker_side"] == expected
    assert not {"maker", "taker", "intent"} & rows[0].keys()
