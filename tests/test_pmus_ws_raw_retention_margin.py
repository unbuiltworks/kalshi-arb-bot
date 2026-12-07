"""Raw tape retention margins: low watermark, volume free-space floor and
lossless gzip of closed hourly parts. All three are inert by default."""
import gzip
import json
from datetime import datetime, timezone

import pytest

from src import pmus_ws_evidence_recorder as R

NOW = datetime(2026, 12, 7, 20, 30, tzinfo=timezone.utc)


def part(root, hour, size=1000, day="20261207"):
    p = root / "raw" / f"pmus_ws_{day}_{hour:02d}.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    row = json.dumps({"kind": "ws", "t": f"2026-12-07T{hour:02d}:00:01+00:00",
                      "msg": {"h": hour, "p": "x" * (2 - len(str(hour)))}}
                     ) + "\n"
    n = max(1, size // len(row))
    p.write_text(row * n)
    return p


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in (R.RAW_MAX_BYTES_ENV, R.RAW_SWEEP_TO_PCT_ENV, R.RAW_MIN_FREE_ENV,
              R.RAW_GZIP_ENV, R.RAW_GZIP_AFTER_H_ENV):
        monkeypatch.delenv(k, raising=False)
    R.GZIP_BUSY.clear()


def total(root):
    return sum(p.stat().st_size for p in R.tape_parts(root))


def test_defaults_are_the_old_policy(tmp_path):
    parts = [part(tmp_path, h) for h in range(8, 21)]
    size = parts[0].stat().st_size
    out = R.sweep_raw_tapes(tmp_path, max_bytes=12 * size, now=NOW)
    assert out["deleted"] == ["pmus_ws_20261207_08.jsonl"]   # one part only
    assert out["kept_bytes"] == 12 * size
    assert "sweep_to_bytes" not in out and "min_free_bytes" not in out
    assert R.raw_gzip() is False and R.raw_sweep_to_pct() == 100.0
    assert R.raw_min_free_bytes() == 0
    assert R.start_gzip_worker(tmp_path) is False


def test_low_watermark_leaves_headroom_and_keeps_the_newest(tmp_path,
                                                            monkeypatch):
    parts = [part(tmp_path, h) for h in range(8, 21)]
    size = parts[0].stat().st_size
    monkeypatch.setenv(R.RAW_SWEEP_TO_PCT_ENV, "75")
    out = R.sweep_raw_tapes(tmp_path, max_bytes=12 * size, now=NOW)
    assert out["deleted"] == [f"pmus_ws_20261207_{h:02d}.jsonl"
                              for h in (8, 9, 10, 11)]       # oldest first
    assert out["kept_bytes"] == 9 * size <= out["sweep_to_bytes"]
    assert (tmp_path / "raw" / "pmus_ws_20261207_20.jsonl").exists()
    # inside the budget nothing is deleted, whatever the watermark
    again = R.sweep_raw_tapes(tmp_path, max_bytes=12 * size, now=NOW)
    assert again["deleted"] == []
    # nonsense values fall back to the old behaviour / a sane floor
    monkeypatch.setenv(R.RAW_SWEEP_TO_PCT_ENV, "abc")
    assert R.raw_sweep_to_pct() == 100.0
    monkeypatch.setenv(R.RAW_SWEEP_TO_PCT_ENV, "0")
    assert R.raw_sweep_to_pct() == 10.0
    monkeypatch.setenv(R.RAW_SWEEP_TO_PCT_ENV, "400")
    assert R.raw_sweep_to_pct() == 100.0


def test_current_part_is_never_deleted_even_alone_over_budget(tmp_path,
                                                              monkeypatch):
    cur = part(tmp_path, 20, size=5000)
    monkeypatch.setenv(R.RAW_SWEEP_TO_PCT_ENV, "50")
    monkeypatch.setenv(R.RAW_MIN_FREE_ENV, "999999999")
    out = R.sweep_raw_tapes(tmp_path, max_bytes=10, now=NOW,
                            usage={"total": 100, "used": 100, "free": 0})
    assert out["deleted"] == [] and cur.exists()
    R.append(tmp_path, {"kind": "ws", "t": "x", "msg": {}})  # writes go on
    assert R.daily_path(tmp_path).exists()


def test_min_free_floor_frees_the_volume_inside_the_budget(tmp_path,
                                                           monkeypatch):
    parts = [part(tmp_path, h) for h in range(15, 21)]
    size = parts[0].stat().st_size
    monkeypatch.setenv(R.RAW_MIN_FREE_ENV, str(2 * size + 10))
    out = R.sweep_raw_tapes(
        tmp_path, max_bytes=100 * size, now=NOW,
        usage={"total": 100 * size, "used": 100 * size - 10, "free": 10})
    assert out["deleted"] == ["pmus_ws_20261207_15.jsonl",
                              "pmus_ws_20261207_16.jsonl"]
    assert out["free_bytes_after"] >= out["min_free_bytes"]
    # enough free space: untouched
    out = R.sweep_raw_tapes(
        tmp_path, max_bytes=100 * size, now=NOW,
        usage={"total": 1, "used": 0, "free": 10 ** 12})
    assert out["deleted"] == []


def test_volume_usage_reports_real_numbers(tmp_path):
    part(tmp_path, 20)
    u = R.volume_usage(tmp_path)
    assert u["total"] > 0 and u["used"] + u["free"] <= u["total"]


def test_gzip_candidates_are_closed_hourly_parts_only(tmp_path, monkeypatch):
    for h in range(14, 21):
        part(tmp_path, h)
    daily = tmp_path / "raw" / "pmus_ws_20261206.jsonl"
    daily.write_text("{}\n")
    names = [p.name for p in R.gzip_candidates(tmp_path, NOW)]
    # default 3 h after close: 20 is being written, 19/18/17 are recent
    assert names == [f"pmus_ws_20261207_{h:02d}.jsonl" for h in (14, 15, 16)]
    monkeypatch.setenv(R.RAW_GZIP_AFTER_H_ENV, "0")          # floor: 1 hour
    names = [p.name for p in R.gzip_candidates(tmp_path, NOW)]
    assert names[-1] == "pmus_ws_20261207_18.jsonl"
    assert "pmus_ws_20261207_20.jsonl" not in names
    assert daily.name not in names


def test_gzip_part_is_lossless_and_verified(tmp_path):
    p = part(tmp_path, 14, size=200_000)
    raw = p.read_bytes()
    mtime = p.stat().st_mtime
    res = R.gzip_part(p)
    gz = p.with_name(p.name + ".gz")
    assert res["ok"] and not p.exists() and gz.exists()
    assert gzip.decompress(gz.read_bytes()) == raw           # every byte
    assert res["bytes_after"] < res["bytes_before"] == len(raw)
    assert abs(gz.stat().st_mtime - mtime) < 1               # age preserved
    assert not list((tmp_path / "raw").glob("*.tmp"))


def test_gzip_failure_keeps_the_source(tmp_path, monkeypatch):
    p = part(tmp_path, 14, size=50_000)
    raw = p.read_bytes()
    shas = iter(["source-sha", "archive-sha"])
    monkeypatch.setattr(R, "_sha256_stream", lambda fh: next(shas))
    res = R.gzip_part(p)
    assert res["ok"] is False and "does not match" in res["err"]
    assert p.read_bytes() == raw
    assert not p.with_name(p.name + ".gz").exists()
    assert not list((tmp_path / "raw").glob("*.tmp"))
    assert R.gzip_part(tmp_path / "raw" / "missing.jsonl")["ok"] is False


def test_compressed_parts_stay_readable_sweepable_and_budgeted(tmp_path,
                                                               monkeypatch):
    for h in range(12, 21):
        part(tmp_path, h, size=100_000)
    before = total(tmp_path)
    monkeypatch.setenv(R.RAW_GZIP_ENV, "1")
    done = R.compress_closed_parts(tmp_path, NOW, max_parts=99)
    assert [d["part"] for d in done] == [
        f"pmus_ws_20261207_{h:02d}.jsonl" for h in (12, 13, 14, 15, 16)]
    assert all(d["ok"] for d in done)
    names = [p.name for p in R.tape_parts(tmp_path)]
    assert names[0] == "pmus_ws_20261207_12.jsonl.gz"        # still ordered
    assert names[-1] == "pmus_ws_20261207_20.jsonl"
    assert total(tmp_path) < before / 2
    # hydration / analysis readers see the same rows as before
    rows = list(R.iter_recent_tape_rows(tmp_path, now=NOW.timestamp()))
    hours = [m["h"] for _t, m in rows]
    assert sorted(set(hours)) == list(range(12, 21)) and hours == sorted(hours)
    with R.open_tape_text(tmp_path / "raw" / names[0]) as fh:
        assert json.loads(fh.readline())["msg"]["h"] == 12
    text, take, truncated = R.read_tape_tail(tmp_path / "raw" / names[0], 300)
    assert take == 300 and truncated and text.endswith("\n")
    # the sweep counts compressed bytes and still deletes oldest first
    out = R.sweep_raw_tapes(tmp_path, max_bytes=total(tmp_path) - 1, now=NOW)
    assert out["deleted"] == ["pmus_ws_20261207_12.jsonl.gz"]


def test_sweep_never_deletes_a_part_being_compressed(tmp_path):
    for h in (14, 15, 20):
        part(tmp_path, h)
    R.GZIP_BUSY.add("pmus_ws_20261207_14.jsonl")
    out = R.sweep_raw_tapes(tmp_path, max_bytes=1, now=NOW)
    assert out["deleted"] == ["pmus_ws_20261207_15.jsonl"]
    assert (tmp_path / "raw" / "pmus_ws_20261207_14.jsonl").exists()


def test_gzip_worker_runs_off_thread_one_part_at_a_time(tmp_path,
                                                        monkeypatch, capsys):
    import time as _t
    old = datetime.now(timezone.utc).replace(minute=0, second=0,
                                             microsecond=0)
    from datetime import timedelta
    for back in (6, 7):
        d = old - timedelta(hours=back)
        p = tmp_path / "raw" / f"pmus_ws_{d:%Y%m%d_%H}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('{"kind":"ws"}\n' * 500)
    assert R.start_gzip_worker(tmp_path) is False            # flag off
    monkeypatch.setenv(R.RAW_GZIP_ENV, "1")
    assert R.start_gzip_worker(tmp_path) is True
    for _ in range(200):
        if not R.GZIP_STATS["running"]:
            break
        _t.sleep(0.02)
    gz = sorted(p.name for p in (tmp_path / "raw").glob("*.gz"))
    assert len(gz) == 1                                       # oldest only
    assert '"raw_gzip"' in capsys.readouterr().out
