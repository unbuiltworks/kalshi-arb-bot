"""Default-off paired WebSocket observation mode; no network or orders."""
from decimal import Decimal as D
from src import pmus_sports_xv as X
from src import pmus_two_sided_ws as W
from src import pmus_sports_tape as T

SLUG = "aec-cbb-a-b-2026-12-06"
TOKEN = "test-token"

def setup(monkeypatch, reader=None, writer=True):
    clock = {"t": 100.0}
    monkeypatch.setattr(X.time, "time", lambda: clock["t"])
    rows = []
    def forbidden(*a, **k):
        raise AssertionError("no gateway quote polling in sync mode")
    us = {"depth": {"bid": D(".45"), "ask": D(".46"),
                    "bid_qty": D("20"), "ask_qty": D("30")},
          "age_s": .1, "source_ts": "raw-us-time", "conn_id": 7}
    p = X.XvPaper(lambda: [], forbidden, forbidden, lambda *a, **k: None,
                  sync_research=True,
                  sync_reader=reader if reader is not None else lambda s: us,
                  sync_writer=rows.append if writer else None)
    p.intl = X.IntlBook(clock=lambda: clock["t"])
    p.tokens = {SLUG: TOKEN}
    p.ws_state["connected"] = True
    p.intl.top[TOKEN] = {"bid": .46, "ask": .47, "t": 99.9, "xts": 99.8}
    return p, clock, rows

def test_capture_raw_sources_without_paper_trades(monkeypatch):
    p, c, rows = setup(monkeypatch)
    p.step(SLUG, TOKEN, c["t"])
    assert len(rows) == 1
    r = rows[0]
    assert r["us_source"] == "authenticated_ws"
    assert r["intl_source"] == "public_ws"
    assert r["us_source_ts"] == "raw-us-time"
    assert r["intl_source_ts"] == 99.8
    assert r["us_conn"] == 7
    assert not p.paper.open and not p.paper.results
    assert p.summary()["source"] == "WS_OBSERVATIONS_ONLY"
    p.step(SLUG, TOKEN, c["t"])
    assert len(rows) == 1

def test_missing_us_has_no_rest_fallback(monkeypatch):
    p, c, rows = setup(monkeypatch, reader=lambda s: None)
    p.step(SLUG, TOKEN, c["t"])
    assert not rows and p.sync_counts["us_missing"] == 1

def test_disconnected_stale_or_wrong_intl_never_records(monkeypatch):
    p, c, rows = setup(monkeypatch)
    p.ws_state["connected"] = False
    p.step(SLUG, TOKEN, c["t"])
    p.ws_state["connected"] = True
    p.step(SLUG, "wrong", c["t"])
    c["t"] += 4
    p.step(SLUG, TOKEN, c["t"])
    assert not rows and p.sync_counts["intl_missing"] == 3

def test_missing_writer_cannot_produce_paper_results(monkeypatch):
    p, c, rows = setup(monkeypatch, writer=False)
    p.step(SLUG, TOKEN, c["t"])
    assert not rows and p.sync_counts["writer_missing"] == 1
    assert not p.paper.open

def test_depth_timestamp_is_preserved_and_no_order_path(monkeypatch):
    monkeypatch.setenv("PMUS_XV_SYNC_WS_RESEARCH", "1")
    monkeypatch.delenv("PMUS_EDGE_TAKER_WS_DEPTH", raising=False)
    w = W.TwoSidedWs(clock=lambda: 10., fresh_s=3.)
    w.connected = True
    w.conn_id = 4
    w.set_slugs([SLUG])
    w.ingest({"transactTime": "venue-time", "marketData": {
        "marketSlug": SLUG, "bids": [{"px": ".45", "qty": "12"}],
        "offers": [{"px": ".46", "qty": "15"}]}}, now=10.)
    d = w.fresh_depth_evidence(SLUG, now=11.)
    assert d["source_ts"] == "venue-time"
    assert d["age_s"] == 1 and d["conn_id"] == 4
    assert d["depth"] == w.fresh_depth(SLUG, now=11.)

def test_research_cannot_spend_reserved_order_event_budget(tmp_path):
    tape = T.Tape(tmp_path, max_bytes_per_day=500, clock=lambda: 100.)
    tape.research({"slug": SLUG, "blob": "x"*500})
    assert tape.dropped == 1
    assert not list(tmp_path.glob("*.jsonl"))
    tape.event("ORDER", {"slug": SLUG})
    assert tape.written == 1
