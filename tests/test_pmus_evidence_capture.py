"""Evidence capture (src/pmus_evidence_capture.py): bounded, non-blocking,
memory-only logging. Nothing here may change a trading decision."""
import json
import socket
import threading
import time
import urllib.request
from decimal import Decimal as D

import pytest

from src import pmus_evidence_capture as EVC
from src import pmus_sports_live_fair as LF
from src import pmus_sports_xv as XV
from src.pmus_sports_tape import Tape

SLUG = "aec-nba-aaa-bbb-2026-12-01"


def _frame(slug=SLUG, n=6, ts=1796184844123):
    return {"marketData": {
        "marketSlug": slug, "transactTime": ts,
        "bids": [{"px": {"value": "%.2f" % (0.40 - i / 100)}, "qty": str(10 + i)}
                 for i in range(n)],
        "offers": [{"px": {"value": "%.2f" % (0.41 + i / 100)}, "qty": str(20 + i)}
                   for i in range(n)]}}


class SyncSink:
    """Runs hand-offs inline so a test can count them."""
    def __init__(self):
        self.calls = []

    def offer(self, fn, *args):
        self.calls.append((fn, args))
        return True

    def stats(self):
        return {"calls": len(self.calls)}


@pytest.fixture
def clean(monkeypatch):
    monkeypatch.setattr(EVC, "_tape", None)
    monkeypatch.setattr(EVC, "_active", frozenset())
    monkeypatch.setattr(EVC, "_fair_gate", EVC.RateGate(1.0))
    monkeypatch.setattr(EVC, "_book_gate", EVC.RateGate(1.0))
    sink = SyncSink()
    monkeypatch.setattr(EVC, "SINK", sink)
    return sink


@pytest.fixture
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched by evidence capture")
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(urllib.request, "urlopen", boom)


# ------------------------------------------------------------------ parsing
def test_frames_keep_depth_sizes_and_venue_ts():
    (slug, bids, asks, vts), = EVC.frames(_frame(), 5)
    assert slug == SLUG and vts == 1796184844123
    assert len(bids) == 5 and len(asks) == 5
    assert EVC.levels(bids, 2) == [["0.40", "10"], ["0.39", "11"]]
    assert EVC.levels(asks, 1) == [["0.41", "20"]]


def test_levels_accepts_price_quantity_schema():
    rows = [{"price": {"value": "0.85"}, "quantity": {"value": "40"}}]
    assert EVC.levels(rows) == [["0.85", "40"]]


# --------------------------------------------------------------------- tape
def test_tape_inactive_market_record_unchanged(tmp_path):
    a, b = Tape(tmp_path / "a", clock=lambda: 100.0), Tape(tmp_path / "b", clock=lambda: 100.0)
    b.active = frozenset({"aec-other"})
    a.book(_frame()); b.book(_frame())
    ra = (tmp_path / "a").glob("tape_*.jsonl").__next__().read_text()
    rb = (tmp_path / "b").glob("tape_*.jsonl").__next__().read_text()
    assert ra == rb
    rec = json.loads(ra)
    assert len(rec["bids"]) == 3 and "vts" not in rec
    assert b.depth == {}


def test_tape_active_market_keeps_depth_and_venue_ts(tmp_path, clean):
    t = Tape(tmp_path, clock=lambda: 100.0)
    t.active = frozenset({SLUG})
    t.book(_frame())
    rec = json.loads(next(tmp_path.glob("tape_*.jsonl")).read_text())
    assert len(rec["bids"]) == EVC.DEPTH and len(rec["asks"]) == EVC.DEPTH
    assert rec["vts"] == 1796184844123 and rec["t"] == 100.0
    assert t.depth[SLUG]["rt"] == 100.0
    assert EVC.levels(t.depth[SLUG]["bids"], 1) == [["0.40", "10"]]


def test_set_active_reaches_bound_tape(tmp_path, clean, monkeypatch):
    t = Tape(tmp_path)
    EVC.bind_tape(t)
    EVC.set_active([SLUG])
    assert t.active == frozenset({SLUG})
    EVC.set_active([])
    assert t.active == frozenset()


# ------------------------------------------------------------- rate bounds
def test_book_and_fair_lines_bounded_to_one_per_second(clean, monkeypatch):
    monkeypatch.setattr(EVC, "LOG_ON", True)
    monkeypatch.setattr(EVC, "_active", frozenset({SLUG}))
    got = {"ok": True, "p": D("0.4"), "lo": D("0.39"), "hi": D("0.41"),
           "source": "live:intl", "by_source": {"intl": {"mid": "0.4", "spread": "0.01", "age_s": 0.2}}}
    for i in range(1000):                       # 1000 calls over 5 s
        now = 1000.0 + i * 0.005
        EVC.on_fair(SLUG, got, now)
        EVC.on_book(SLUG, [], [], None, now)
        EVC.on_fair("aec-not-active", got, now)
    kinds = [a[0] for fn, a in clean.calls]
    assert kinds.count("FAIR_TAPE") == 5 and kinds.count("BOOK_TAPE") == 5


def test_log_lines_default_off(clean, monkeypatch):
    monkeypatch.setattr(EVC, "LOG_ON", False)
    monkeypatch.setattr(EVC, "_active", frozenset({SLUG}))
    EVC.on_fair(SLUG, {"ok": False, "why": "x", "by_source": {}}, 1.0)
    EVC.on_book(SLUG, [], [], None, 1.0)
    assert clean.calls == []          # no tape bound, no log: nothing


def test_sink_never_blocks_and_counts_drops():
    s = EVC.Sink(maxsize=3)
    gate = threading.Event()
    s.offer(gate.wait)                              # writer parks here
    time.sleep(0.05)
    t0 = time.monotonic()
    ok = [s.offer(lambda: None) for _ in range(50)]
    assert time.monotonic() - t0 < 0.5
    assert ok.count(True) == 3 and s.dropped == 47
    gate.set()


# ----------------------------------------------------------- order fields
class _KR:
    def note(self, slug, pm_market=None):
        pass

    def reading(self, slug):
        return {"bid": D("0.39"), "ask": D("0.40"), "age_s": 1.234}


def _guard(now):
    g = XV.IntlGuard(lambda p: None, lambda p: None)
    g.intl = XV.IntlBook(clock=lambda: now)
    g.resolved[SLUG] = "tok"
    g.intl.ingest({"event_type": "price_change", "timestamp": "1796184844000",
                   "price_changes": [{"asset_id": "tok", "side": "BUY", "price": "0.40",
                                      "size": "5", "best_bid": "0.40", "best_ask": "0.41"}]})
    return g


def test_order_fields_carry_fair_ages_and_touch_sizes(tmp_path, clean, no_network, monkeypatch):
    monkeypatch.setattr(EVC, "ORDER_ON", True)
    now = time.time()
    g = _guard(now - 0.7)
    g.intl.clock = lambda: now                     # 0.7 s since the frame
    lf = LF.LiveFair(g, kalshi=_KR())
    pr = lf.band(SLUG)
    assert pr is not None
    t = Tape(tmp_path)
    t.active = frozenset({SLUG})
    t.book(_frame())
    EVC.bind_tape(t)
    ev = EVC.order_fields(SLUG, lf, g, None)["ev"]
    f = ev["fair"]
    assert f["ok"] and f["src"] == "live:intl" and f["p"] and f["lo"] and f["hi"]
    assert set(f["age"]) == {"intl", "kalshi"} and f["age"]["kalshi"] == 1.2
    assert f["ago_s"] is not None and f["ago_s"] >= 0
    assert ev["intl_now"]["age_s"] == 0.7 and ev["intl_now"]["xts"] == 1796184844.0
    assert ev["kalshi_now"]["age_s"] == 1.23
    assert ev["book"]["bid"] == "0.40" and ev["book"]["bid_sz"] == "10"
    assert ev["book"]["ask"] == "0.41" and ev["book"]["ask_sz"] == "20"


def test_order_fields_off_or_unknown_is_empty(clean, monkeypatch):
    assert EVC.order_fields(SLUG, None, None, None) == {}
    class Bare:                                    # fakes without the fields
        intl = object()
    assert EVC.order_fields(SLUG, object(), Bare(), object()) == {}
    monkeypatch.setattr(EVC, "ORDER_ON", False)
    g = _guard(time.time())
    assert EVC.order_fields(SLUG, None, g, None) == {}


def test_live_fair_band_unchanged_and_stamped(clean):
    now = time.time()
    g = _guard(now)
    lf = LF.LiveFair(g)
    a = lf.band(SLUG)
    assert a is not None and SLUG in lf.last_t
    got = LF.combine(lf.readings(SLUG))
    assert (a["p"], a["lo"], a["hi"]) == (got["p"], got["lo"], got["hi"])


def test_engine_order_line_unchanged_without_evidence_sources(tmp_path, capsys, clean):
    from tests.test_pmus_sports_two_sided import FakeVenue
    from src import pmus_sports_two_sided as M
    v = FakeVenue()
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    e.place("aec-x", "NO", D("0.50"), D("1"), "test")
    line = [ln for ln in capsys.readouterr().out.splitlines() if '"kind":"ORDER"' in ln][-1]
    assert '"ev"' not in line


def test_engine_order_line_carries_evidence(tmp_path, capsys, clean, no_network):
    from tests.test_pmus_sports_two_sided import FakeVenue
    from src import pmus_sports_two_sided as M
    v = FakeVenue()
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    g = _guard(time.time())
    g.resolved["aec-x"] = "tok"
    e.guard = g
    e.place("aec-x", "NO", D("0.50"), D("1"), "test")
    line = [ln for ln in capsys.readouterr().out.splitlines() if '"kind":"ORDER"' in ln][-1]
    ev = json.loads(line.split(" ", 1)[1])["ev"]
    assert ev["intl_now"]["bid"] == 0.40 and ev["intl_now"]["ask"] == 0.41


# ---- decision-time completeness (dev/sports-recorder-coverage) -------------
def test_queue_fields_yes_bid_side():
    bids = [["0.42", "5"], ["0.41", "7"], ["0.40", "10"], ["0.39", "3"]]
    q = EVC.queue_fields("YES", "0.40", bids, [])
    assert q["book_side"] == "bid" and q["depth_ahead"] == "12"
    assert q["at_px"] == "10" and q["queue_pos_est"] == "22" and q["complete"]


def test_queue_fields_no_maps_to_yes_ask_and_flags_incomplete():
    asks = [["0.55", "4"], ["0.56", "6"]]
    q = EVC.queue_fields("NO", "0.43", [], asks)      # YES ask 0.57
    assert q["ref_px"] == "0.57" and q["depth_ahead"] == "10"
    assert q["at_px"] == "0" and q["complete"] is False
    assert EVC.queue_fields("X", "0.4", [], []) is None
    assert EVC.queue_fields("YES", None, [], []) is None


def test_event_state_compact():
    assert EVC.event_state_compact(None) is None
    es = EVC.event_state_compact({"type": "nba", "live": True, "score": "10-8",
                                  "nested": {"a": 1}})
    assert es == {"type": "nba", "live": True, "score": "10-8"}


def test_order_fields_carry_queue_event_state_and_fair_age(tmp_path, clean, monkeypatch):
    monkeypatch.setattr(EVC, "ORDER_ON", True)
    t = Tape(tmp_path)
    t.active = frozenset({SLUG})
    t.book(_frame())                       # bids 0.40(10),0.39(11)...
    EVC.bind_tape(t)
    ev = EVC.order_fields(SLUG, None, None, None, side="YES", px="0.39",
                          event_state={"type": "nba", "period": 3})["ev"]
    assert ev["queue"]["depth_ahead"] == "10" and ev["queue"]["at_px"] == "11"
    assert ev["queue"]["queue_pos_est"] == "21"
    assert ev["event_state"] == {"type": "nba", "period": 3}


def test_fair_age_is_compute_age_plus_source_age(tmp_path, clean, monkeypatch):
    monkeypatch.setattr(EVC, "ORDER_ON", True)

    class LFk:
        last = {SLUG: {"ok": True, "source": "intl", "p": 0.5,
                       "by_source": {"intl": {"age_s": 1.5, "mid": 0.5}}}}
        last_t = {SLUG: time.time() - 2.0}
    f = EVC.order_fields(SLUG, LFk(), None, None)["ev"]["fair"]
    assert 3.4 <= f["age_s"] <= 3.7


def test_settlement_outcome_reaches_the_tape(tmp_path):
    t = Tape(tmp_path)
    t.event("SETTLEMENT_RECORDED", {"slug": SLUG, "px": "1"})
    rows = [json.loads(l) for p in tmp_path.glob("tape_*") for l in open(p)]
    assert rows[0]["kind"] == "SETTLEMENT_RECORDED" and rows[0]["px"] == "1"
