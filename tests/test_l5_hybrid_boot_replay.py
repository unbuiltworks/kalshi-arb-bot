"""PMUS_L5_HYBRID_REPLAY_ON_BOOT: one-shot read-only replay of the lane's
own tape directory, one summary line, capped, off by default."""
import json
import os
import time
from pathlib import Path

from src import l5_hybrid_boot_replay as B


def _tape(d: Path, n_extra=0):
    d.mkdir(parents=True, exist_ok=True)
    rows = [
        {"k": "book", "t": 1.0, "slug": "a", "bids": [["0.64", 10]],
         "asks": [["0.66", 10]]},
        {"k": "ev", "t": 2.0, "kind": "FILL", "slug": "a", "side": "YES",
         "px": "0.60", "qty": "10"},
        {"k": "book", "t": 12.0, "slug": "a", "bids": [["0.80", 10]],
         "asks": [["0.82", 10]]},
    ] + [{"k": "book", "t": 20.0 + i, "slug": "b",
          "bids": [["0.4%d" % (i % 9), 5]], "asks": [["0.55", 5]]}
         for i in range(n_extra)]
    (d / "tape_20261206.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows) + "not json\n")
    return d


def test_off_by_default(tmp_path):
    assert B.enabled({}) is False
    assert B.start(tmp_path, lambda *a, **k: 1 / 0, env={}) is None


def test_summary_on_fixture(tmp_path):
    d = _tape(tmp_path / "tape")
    before = {p: p.stat().st_mtime_ns for p in d.iterdir()}
    s = B.run(d, env={})
    assert s["records"] == 3 and s["stopped_by"] is None
    assert s["ACTUAL"]["label"] == "ACTUAL" and s["ACTUAL"]["fills"] == 1
    h = s["HYPOTHETICAL_EXECUTABLE"]
    assert h["label"] == "HYPOTHETICAL_EXECUTABLE"
    assert "not added to ACTUAL" in h["note"]
    assert s["latency_ms"]["p50"] is not None and s["evaluations"] >= 2
    assert {p: p.stat().st_mtime_ns for p in d.iterdir()} == before  # RO
    json.dumps(s, default=str)


def test_caps(tmp_path):
    d = _tape(tmp_path / "tape", n_extra=50)
    s = B.run(d, env={"PMUS_L5_HYBRID_REPLAY_MAX_RECORDS": "10"})
    assert s["records"] == 10 and s["stopped_by"] == "max_records"
    s = B.run(d, env={"PMUS_L5_HYBRID_REPLAY_MAX_S": "0"})
    assert s["records"] == 0 and s["stopped_by"] == "max_s"
    s = B.run(d, env={"PMUS_L5_HYBRID_REPLAY_MAX_BYTES": "50"})
    assert s["stopped_by"] == "max_bytes"
    assert B.run(tmp_path / "missing", env={})["records"] == 0


def test_background_one_line_never_raises(tmp_path):
    d = _tape(tmp_path / "tape")
    got = []
    th = B.start(d, lambda kind, **kw: got.append((kind, kw)),
                 env={"PMUS_L5_HYBRID_REPLAY_ON_BOOT": "1"})
    assert th is not None and th.daemon
    th.join(10)
    assert [k for k, _ in got] == [B.KIND] and "error" not in got[0][1]
    bad = []
    th = B.start(tmp_path / "x", lambda kind, **kw: bad.append(kw),
                 env={"PMUS_L5_HYBRID_REPLAY_ON_BOOT": "1",
                      "PMUS_L5_HYBRID_REPLAY_MAX_FILES": "oops"})
    th.join(10)
    assert len(bad) == 1


def test_no_order_path():
    import ast
    tree = ast.parse(Path(B.__file__).read_text())
    mods = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import)
            for a in n.names} | {n.module for n in ast.walk(tree)
                                 if isinstance(n, ast.ImportFrom)}
    assert mods <= {"__future__", "json", "os",
                    "threading", "time", "decimal", "pathlib", "typing", "src"}
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert not names & {"place", "cancel", "post", "submit", "write_text"}
