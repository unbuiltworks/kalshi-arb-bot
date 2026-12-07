import gzip
import json
import threading
import time
from pathlib import Path

import pytest

from src import md_capture as mc

S = 10 ** 9


def book(slug, bids, asks, tt="2026-12-01T00:00:00.000001Z"):
    return {"marketData": {"marketSlug": slug, "transactTime": tt,
                           "bids": [{"px": {"value": p}, "qty": q} for p, q in bids],
                           "offers": [{"px": {"value": p}, "qty": q} for p, q in asks]}}


def trade(slug, px, qty, tid="t1", side="BUY", tt="2026-12-01T00:00:01Z"):
    return {"trade": {"marketSlug": slug, "price": {"value": px}, "qty": qty,
                      "tradeId": tid, "side": side, "tradeTime": tt}}


def test_schema_book_and_trade_both_clocks():
    n = mc.Normalizer(depth=2)
    recs = n.frame(book("m", [("0.40", "5"), ("0.39", "7"), ("0.38", "1")],
                        [("0.42", "3")]), 10 * S, 77)
    b = [r for r in recs if r["k"] == "book"][0]
    assert b["v"] == mc.SCHEMA_VERSION and b["m"] == "m"
    assert b["rw"] == 10 * S and b["rm"] == 77
    assert b["xt"] == mc.exch_ns("2026-12-01T00:00:00.000001Z") and b["xt"] % 1000 == 0
    assert b["xt_raw"] == "2026-12-01T00:00:00.000001Z"
    assert b["b"] == [["0.40", "5"], ["0.39", "7"]] and b["nb"] == 3 and b["bt"] is True
    assert b["a"] == [["0.42", "3"]] and b["at"] is False
    t = n.frame(trade("m", "0.42", "2"), 11 * S, 78)
    t = [r for r in t if r["k"] == "trade"][0]
    assert (t["px"], t["qty"], t["side"], t["id"]) == ("0.42", "2", "BUY", "t1")
    assert t["xt"] == mc.exch_ns("2026-12-01T00:00:01Z") and t["rm"] == 78


def test_exch_ns_formats():
    assert mc.exch_ns(1789752485939836352) == 1789752485939836352
    assert mc.exch_ns("1789752485939") == 1789752485939 * 10 ** 6
    assert mc.exch_ns(None) is None and mc.exch_ns("garbage") is None


def test_depth_zero_keeps_all_levels():
    n = mc.Normalizer(depth=0)
    lv = [(f"0.{i:02d}", "1") for i in range(90, 10, -1)]
    b = n.frame(book("m", lv, []), S, 1)[0]
    assert len(b["b"]) == 80 and b["bt"] is False


def test_gap_detection_reconnect_ooo_silence_seq():
    n = mc.Normalizer(depth=5, silence_ns=60 * S, resnap_ns=10 ** 18)
    n.frame(book("m", [("0.4", "1")], [("0.5", "1")], tt="2026-12-01T00:00:10Z"), 1 * S, 1)
    r = n.frame(book("m", [("0.4", "1")], [("0.5", "1")], tt="2026-12-01T00:00:05Z"), 2 * S, 2)
    g = [x for x in r if x["k"] == "gap"]
    assert g[0]["reason"] == "out_of_order" and r[-1]["ooo"] is True
    r = n.frame(book("m", [("0.4", "1")], [("0.5", "1")], tt="2026-12-01T00:01:00Z"), 100 * S, 3)
    g = [x for x in r if x["k"] == "gap"][0]
    assert g["reason"] == "silence" and (g["start_rw"], g["end_rw"]) == (2 * S, 100 * S)
    n.session("disconnect", 110 * S, 4)
    r = n.session("connect", 115 * S, 5)
    assert r[0]["reason"] == "reconnect" and (r[0]["start_rw"], r[0]["end_rw"]) == (110 * S, 115 * S)
    # sequence numbers honoured when present
    f = {"marketData": {"marketSlug": "s", "seq": 1, "bids": [], "offers": []}}
    n.frame(f, 120 * S, 6)
    f["marketData"]["seq"] = 4
    r = n.frame(f, 121 * S, 7)
    assert [x for x in r if x["k"] == "gap"][0]["reason"] == "seq"


def test_periodic_resnapshot_marker():
    n = mc.Normalizer(depth=5, resnap_ns=30 * S)
    r = n.frame(book("m", [("0.4", "1")], [("0.5", "1")]), 100 * S, 1)
    assert [x["k"] for x in r] == ["book", "resnap"]
    assert n.frame(trade("m", "0.5", "1"), 110 * S, 2)[-1]["k"] == "trade"
    r = n.frame(trade("m", "0.5", "1", tid="t2"), 131 * S, 3)
    rs = r[-1]
    assert rs["k"] == "resnap" and rs["age_ns"] == 31 * S and rs["a"] == [["0.5", "1"]]


def test_full_queue_never_blocks_and_counts_drops(tmp_path):
    cap = mc.MarketDataCapture(tmp_path, queue_max=3, start=False)
    t0 = time.monotonic()
    ok = [cap.offer(book("m", [("0.4", "1")], [("0.5", "1")]), i * S, i) for i in range(1000)]
    assert time.monotonic() - t0 < 1.0
    assert sum(ok) == 3 and cap.dropped == 997
    cap.stop()
    gaps = list(mc.iter_records(tmp_path, kinds=["gap"]))
    assert gaps and gaps[0]["reason"] == "queue_drop" and gaps[0]["n"] == 997
    assert gaps[0]["start_rw"] == 3 * S and gaps[0]["end_rw"] == 999 * S


def test_producer_not_blocked_by_stalled_writer(tmp_path):
    cap = mc.MarketDataCapture(tmp_path, queue_max=10, start=False)
    gate = threading.Event()
    cap.sink.write_lines = lambda lines: gate.wait() or True   # stuck disk
    th = threading.Thread(target=cap._run, daemon=True)
    th.start()
    t0 = time.monotonic()
    for i in range(5000):
        cap.offer({"x": i}, i, i)
    assert time.monotonic() - t0 < 1.0 and cap.dropped > 0
    gate.set()
    cap._stop.set()
    th.join(5)


def test_rotation_and_total_bytes_bound(tmp_path):
    cap = mc.MarketDataCapture(tmp_path, file_max_bytes=2000, max_total_bytes=10000,
                               rotate_s=3600, start=False)
    import random
    rnd = random.Random(1)
    for i in range(400):
        lv = [(f"{rnd.random():.6f}", f"{rnd.random()*1000:.4f}") for _ in range(20)]
        cap.offer(book(f"m{i%7}", lv, lv), i * S, i)
        if i % 10 == 9:
            cap.drain_once(timeout=0)
    cap.stop()
    parts = cap.sink.parts()
    assert len(parts) > 1 and cap.sink.deleted_parts > 0
    # budget may be exceeded by at most the open part at sweep time
    assert sum(p.stat().st_size for p in parts) <= 10000 + 2 * 2000 + 4096
    for p in parts:
        with gzip.open(p) as fh:
            for line in fh:
                json.loads(line)


def test_time_rotation(tmp_path):
    clock = [1000.0]
    sink = mc.RotatingGzipSink(tmp_path, 10 ** 9, 60, 10 ** 12, clock=lambda: clock[0])
    sink.write_lines([b'{"k":"x","rw":1}\n'])
    clock[0] += 61
    sink.write_lines([b'{"k":"x","rw":2}\n'])
    sink.close()
    assert len(sink.parts()) == 2


def test_disk_full_never_raises(tmp_path):
    cap = mc.MarketDataCapture(tmp_path, start=False)

    def boom(*a, **k):
        raise OSError(28, "No space left on device")
    cap.sink._open = boom
    cap.offer(book("m", [("0.4", "1")], [("0.5", "1")]), S, 1)
    cap.drain_once(timeout=0)
    s = cap.stats()
    assert s["write_errors"] == 2 and s["dropped_writes"] >= 1 and "ENOSPC" not in str(type(s))
    cap.stop()


def test_writer_thread_roundtrip_and_causal_replay(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    ca = mc.MarketDataCapture(a, resnap_s=10 ** 6)
    cb = mc.MarketDataCapture(b, resnap_s=10 ** 6)
    ca.offer(book("x", [("0.40", "10")], [("0.42", "4"), ("0.43", "10")]), 1 * S, 1)
    cb.offer(book("y", [("0.10", "1")], [("0.20", "1")]), 2 * S, 2)
    ca.offer(trade("x", "0.42", "4"), 3 * S, 3)
    ca.offer(book("x", [("0.44", "10")], [("0.46", "10")]), 4 * S, 4)
    ca.offer(book("x", [("0.50", "10")], [("0.52", "10")]), 40 * S, 5)
    ca.stop()
    cb.stop()
    evs = list(mc.replay([a, b], reorder_window=2))
    rws = [e.recv_ns for e in evs]
    assert rws == sorted(rws)
    assert [(e.kind, e.market) for e in evs][:3] == [("book", "x"), ("book", "y"), ("trade", "x")]
    tr = evs[2]
    assert tr.asks == [["0.42", "4"], ["0.43", "10"]]   # book known at t=3s only

    rows = list(mc.hypothetical_taker_markouts(
        mc.replay([a, b], markets=["x"]),
        lambda e: ("buy", 6) if e.kind == "trade" else None, horizons_s=(1, 30)))
    assert len(rows) == 1
    r = rows[0]
    assert r["label"] == mc.HYPOTHETICAL_LABEL and "fill" not in r
    assert r["entry_vwap"] == pytest.approx((0.42 * 4 + 0.43 * 2) / 6)
    assert r["markouts"]["1.0"] == pytest.approx(0.45 - r["entry_vwap"])
    assert r["markouts"]["30.0"] == pytest.approx(0.51 - r["entry_vwap"])


def test_truncated_gzip_tail_is_tolerated(tmp_path):
    cap = mc.MarketDataCapture(tmp_path, start=False)
    for i in range(50):
        cap.offer(book("m", [("0.4", "1")], [("0.5", "1")]), i * S, i)
    cap.stop()
    p = cap.sink.parts()[0]
    data = p.read_bytes()
    p.write_bytes(data[: len(data) - 7])
    list(mc.iter_records(tmp_path))          # must not raise


def test_from_env_off_by_default(monkeypatch, tmp_path):
    monkeypatch.delenv(mc.ENABLE_ENV, raising=False)
    assert mc.from_env(tmp_path) is None
    monkeypatch.setenv(mc.ENABLE_ENV, "1")
    cap = mc.from_env(tmp_path)
    assert cap is not None and cap.sink.root == tmp_path / "md"
    cap.stop()


def test_recorder_image_copies_md_capture():
    df = Path(__file__).resolve().parents[1] / "deploy/pmus_ws_recorder/Dockerfile"
    assert "COPY src/md_capture.py src/md_capture.py" in df.read_text()
