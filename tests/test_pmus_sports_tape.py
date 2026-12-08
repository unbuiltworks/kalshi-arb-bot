import json

from src import pmus_sports_tape as TP


def test_book_levels_keep_top3_as_served():
    msg = {"marketSlug": "aec-x", "bids": [{"px": "0.4", "qty": "10"}] * 5,
           "offers": [{"px": "0.5", "qty": "3"}]}
    (slug, b, a), = TP.book_levels(msg)
    assert slug == "aec-x" and len(b) == 3 and a[0]["qty"] == "3"


def test_tape_throttles_dedupes_and_records_events(tmp_path):
    t = [1000.0]
    tape = TP.Tape(tmp_path, clock=lambda: t[0], book_min_gap_s=1.0)
    f = {"marketSlug": "aec-x", "bids": [{"px": "0.4"}], "offers": [{"px": "0.5"}]}
    tape.book(f); tape.book(f)                     # duplicate
    t[0] += 0.2
    tape.book({**f, "bids": [{"px": "0.41"}]})    # within gap
    t[0] += 2
    tape.book({**f, "bids": [{"px": "0.42"}]})
    tape.event("FILL", {"slug": "aec-x", "px": "0.4"})
    tape.event("heartbeat", {})                    # not a tape kind
    lines = [json.loads(l) for l in open(next(tmp_path.glob("tape_*.jsonl")))]
    assert [l["k"] for l in lines] == ["book", "book", "ev"]
    assert lines[2]["kind"] == "FILL"


def test_tape_size_cap_and_never_raises(tmp_path):
    tape = TP.Tape(tmp_path, max_bytes_per_day=60)
    for i in range(10):
        tape.event("ORDER", {"i": i})
    assert tape.dropped > 0 and tape.errors == 0
    bad = TP.Tape(tmp_path / "x" / "\0bad")
    bad.event("ORDER", {})                         # unwritable: swallowed
    assert bad.errors == 1


def test_tape_prunes_old_days(tmp_path):
    for d in ("20261101", "20261102", "20261103"):
        (tmp_path / f"tape_{d}.jsonl").write_text("{}\n")
    tape = TP.Tape(tmp_path, keep_days=2)
    tape.event("ORDER", {})
    assert len(list(tmp_path.glob("tape_*.jsonl"))) == 2


# ---- 2026-11-18: the cap must never silence events or stranded markets ----
def _frame(slug, bid):
    return {"marketSlug": slug, "bids": [{"px": str(bid), "qty": "5"}],
            "offers": [{"px": str(bid + 0.02), "qty": "5"}]}


def test_ordinary_books_stop_at_their_share_but_events_continue(tmp_path):
    from src.pmus_sports_tape import Tape
    t = {"now": 1_800_000_000.0}
    tape = Tape(tmp_path, max_bytes_per_day=2000, book_min_gap_s=0,
                clock=lambda: t["now"])
    for i in range(200):
        t["now"] += 1
        tape.book(_frame("aec-a", 0.40 + (i % 50) / 1000))
    size_books = sum(p.stat().st_size for p in tmp_path.glob("tape_*"))
    assert size_books <= 2000 * Tape.BOOK_SHARE
    assert tape.dropped > 0
    before = tape.written
    tape.event("FILL", {"slug": "aec-a", "px": "0.4"})
    assert tape.written == before + 1 and tape.dropped_events == 0


def test_stranded_market_books_are_kept_after_the_book_share(tmp_path):
    from src.pmus_sports_tape import Tape
    t = {"now": 1_800_000_000.0}
    tape = Tape(tmp_path, max_bytes_per_day=4000, book_min_gap_s=0,
                clock=lambda: t["now"])
    for i in range(300):
        t["now"] += 1
        tape.book(_frame("aec-a", 0.40 + (i % 50) / 1000))
    n0 = tape.written
    tape.priority.add("aec-s")
    t["now"] += 1
    tape.book(_frame("aec-s", 0.30))
    assert tape.written == n0 + 1             # essential frame still written
    t["now"] += 1
    tape.book(_frame("aec-a", 0.33))
    assert tape.written == n0 + 1             # ordinary frame still dropped


def test_events_have_a_hard_ceiling(tmp_path):
    from src.pmus_sports_tape import Tape
    tape = Tape(tmp_path, max_bytes_per_day=500, clock=lambda: 1.8e9)
    for i in range(200):
        tape.event("FILL", {"slug": "aec-a", "i": i})
    size = sum(p.stat().st_size for p in tmp_path.glob("tape_*"))
    assert size <= 500 * Tape.EVENT_HARD_X
    assert tape.dropped_events > 0


# ---- storage options (dev/sports-recorder-coverage); default OFF ----------
def _pm(slug, bid, ask, n=3, q="10"):
    return {"marketSlug": slug,
            "bids": [{"px": {"value": "%.2f" % (bid - i / 100), "currency": "USD"},
                      "qty": q} for i in range(n)],
            "offers": [{"px": {"value": "%.2f" % (ask + i / 100), "currency": "USD"},
                        "qty": q} for i in range(n)]}


def _drive(tape, t, frames):
    for f in frames:
        t["now"] += 1
        tape.book(f)


def test_default_files_unchanged_names(tmp_path):
    tape = TP.Tape(tmp_path)
    assert tape.compress == "" and tape.encoding == "full"
    tape.event("ORDER", {})
    assert [p.name.endswith(".jsonl") for p in tmp_path.iterdir()] == [True]


def test_delta_encoding_roundtrips_to_full_rows(tmp_path):
    t = {"now": 1_800_000_000.0}
    frames = [_pm("aec-a", 0.40, 0.45), _pm("aec-a", 0.41, 0.45),
              _pm("aec-a", 0.41, 0.46), _pm("aec-b", 0.30, 0.35)]
    full = TP.Tape(tmp_path / "f", clock=lambda: t["now"], book_min_gap_s=0)
    _drive(full, t, frames)
    t["now"] = 1_800_000_000.0
    d = TP.Tape(tmp_path / "d", clock=lambda: t["now"], book_min_gap_s=0,
                encoding="delta")
    _drive(d, t, frames)
    raw = [json.loads(l) for l in open(next((tmp_path / "d").glob("tape_*")))]
    assert [r["k"] for r in raw] == ["book", "bd", "bd", "book"]
    assert "a" not in raw[1] and "b" in raw[1] and "b" not in raw[2]
    got = list(TP.iter_rows(tmp_path / "d"))
    ref = list(TP.iter_rows(tmp_path / "f"))
    assert [(r["slug"], r["bids"]) for r in got] == [
        (r["slug"], TP._compact_levels(r["bids"])) for r in ref]
    assert got[2]["asks"] == [["0.46", "10"], ["0.47", "10"], ["0.48", "10"]]
    assert (tmp_path / "d" / next((tmp_path / "d").glob("tape_*")).name
            ).stat().st_size < next((tmp_path / "f").glob("tape_*")).stat().st_size


def test_gzip_tape_readable_and_cap_on_compressed_bytes(tmp_path):
    t = {"now": 1_800_000_000.0}
    tape = TP.Tape(tmp_path, clock=lambda: t["now"], book_min_gap_s=0,
                   compress="gzip", max_bytes_per_day=4000)
    for i in range(400):
        t["now"] += 1
        tape.book(_pm("aec-a", 0.30 + (i % 40) / 100, 0.75))
    tape.event("FILL", {"slug": "aec-a"})
    tape.close()
    (p,) = list(tmp_path.glob("tape_*.jsonl.gz"))
    rows = list(TP.iter_rows(tmp_path))
    assert rows[-1]["kind"] == "FILL" and len(rows) == tape.written
    raw_bytes = sum(len(json.dumps(r)) for r in rows)
    assert p.stat().st_size <= 4000 * 2 and raw_bytes > p.stat().st_size * 3


def test_gzip_truncated_tail_is_tolerated(tmp_path):
    t = {"now": 1_800_000_000.0}
    tape = TP.Tape(tmp_path, clock=lambda: t["now"], book_min_gap_s=0,
                   compress="gzip")
    tape.event("ORDER", {"i": 1})
    tape.flush()
    (p,) = list(tmp_path.glob("tape_*.gz"))
    data = p.read_bytes()                      # no trailer: crash mid-stream
    p.write_bytes(data)
    assert [r["i"] for r in TP.iter_rows(tmp_path)] == [1]


def test_rolling_total_retention_keeps_current_day(tmp_path):
    for d in ("20261101", "20261102", "20261103"):
        (tmp_path / f"tape_{d}.jsonl").write_text("x" * 1000)
    tape = TP.Tape(tmp_path, keep_days=0, max_total_bytes=1500)
    tape.event("ORDER", {})
    names = sorted(p.name for p in tmp_path.iterdir())
    assert "tape_20261101.jsonl" not in names and "tape_20261102.jsonl" not in names
    assert len(names) == 2


def test_delta_chain_survives_dropped_row(tmp_path):
    t = {"now": 1_800_000_000.0}
    tape = TP.Tape(tmp_path, clock=lambda: t["now"], book_min_gap_s=0,
                   encoding="delta", max_bytes_per_day=100_000)
    tape.book(_pm("aec-a", 0.40, 0.45))
    tape.max_bytes = 1                          # every book row now dropped
    t["now"] += 1
    tape.book(_pm("aec-a", 0.41, 0.45))
    tape.max_bytes = 100_000
    t["now"] += 1
    tape.book(_pm("aec-a", 0.41, 0.46))
    rows = list(TP.iter_rows(tmp_path))
    assert rows[-1]["bids"][0] == ["0.41", "10"]   # bids re-sent after the drop
