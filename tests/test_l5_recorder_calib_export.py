"""Read-only calib export: security, limits, and flag-off parity."""
import datetime as dt
import gzip
import http.client
import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest

from src import l5_recorder_calib_export as X
from src import pmus_btc5m_calib_capture as C
from src import pmus_ws_evidence_recorder as base

TOK = "s3cret-test-token"
UTC = dt.timezone.utc
H0 = dt.datetime(2026, 12, 10, 23, tzinfo=UTC)


def _row(kind, slug, t, **kw):
    return (json.dumps({"kind": kind, "slug": slug, "recv_t": t, **kw},
                       separators=(",", ":"), sort_keys=True) + "\n").encode()


def _seed(root: Path, hours=3, per_hour=50):
    d = root / C.CALIB_SUBDIR
    d.mkdir(parents=True)
    for i in range(hours):
        h = H0 + dt.timedelta(hours=i)
        with open(d / C.calib_filename(h), "wb") as f:
            for j in range(per_hour):
                t = h.timestamp() + j * 60
                f.write(_row("depth", "cpc-btc-updown-5m-a", t, bids=[]))
                f.write(_row("trade", "cpc-btc-updown-5m-b", t, price=0.5))
                f.write(_row("index", None, t))
    return d


def _snapshot(d: Path):
    return sorted((p.name, p.stat().st_size, p.stat().st_mtime_ns,
                   p.is_symlink()) for p in d.iterdir())


def _port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def server(monkeypatch, tmp_path):
    started = []

    def start(token=TOK):
        if token is None:
            monkeypatch.delenv(X.TOKEN_ENV, raising=False)
        else:
            monkeypatch.setenv(X.TOKEN_ENV, token)
        srv = base.serve_status_doc(tmp_path, _port())
        started.append(srv)
        return srv.server_address[1]
    yield start
    for s in started:
        s.shutdown()
        s.server_close()


def _get(port, path, token=TOK, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = dict(headers or {})
    if token is not None:
        h["Authorization"] = "Bearer " + token
    c.request("GET", path, headers=h)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, dict(r.getheaders()), body


Q = ("/calib-export?kind=depth&start=2026-12-10T23:00:00Z"
     "&end=2026-12-11T01:00:00Z")


# ------------------------------------------------------------ flag off
def test_disabled_is_bare_404_like_unknown_path(server, tmp_path):
    _seed(tmp_path)
    port = server(token=None)
    a = _get(port, Q)
    b = _get(port, "/no-such-path")
    assert a[0] == b[0] == 404 and a[2] == b[2] == b""
    assert sorted(k for k in a[1] if k not in ("Date",)) == \
        sorted(k for k in b[1] if k not in ("Date",))


def test_empty_token_disables(server, tmp_path):
    _seed(tmp_path)
    port = server(token="   ")
    assert _get(port, Q)[0] == 404


def test_flag_off_server_class_unchanged(monkeypatch, tmp_path):
    from http.server import HTTPServer
    from socketserver import ThreadingMixIn
    monkeypatch.delenv(X.TOKEN_ENV, raising=False)
    srv = base.serve_status_doc(tmp_path, _port())
    try:
        assert isinstance(srv, HTTPServer)
        assert not isinstance(srv, ThreadingMixIn)
    finally:
        srv.shutdown()
        srv.server_close()


def test_sink_output_unchanged(tmp_path):
    s = C.Sink(tmp_path, 10 ** 9, 0, free_fn=lambda p: 10 ** 12)
    s.write({"kind": "x", "recv_t": 1})
    now = dt.datetime.now(UTC)
    files = list((tmp_path / "calib").iterdir())
    assert [f.name for f in files] in (
        [f"btc5m_{now:%Y%m%d_%H}.jsonl"],
        [f"btc5m_{now - dt.timedelta(hours=1):%Y%m%d_%H}.jsonl"])
    assert files[0].read_bytes() == b'{"kind":"x","recv_t":1}\n'


def test_dockerfile_copies_src():
    df = (Path(__file__).resolve().parents[1] / "Dockerfile").read_text()
    assert "COPY src/ src/" in df
    # the recorder service builds from its OWN Dockerfile, which copies
    # modules one by one: the export module must be listed there too
    rec = (Path(__file__).resolve().parents[1] / "deploy" / "pmus_ws_recorder"
           / "Dockerfile").read_text()
    assert ("COPY src/l5_recorder_calib_export.py "
            "src/l5_recorder_calib_export.py") in rec
    assert (Path(__file__).resolve().parents[1] / "src"
            / "l5_recorder_calib_export.py").is_file()


# ------------------------------------------------------------ auth
def test_missing_and_wrong_token(server, tmp_path, capsys):
    _seed(tmp_path)
    port = server()
    assert _get(port, Q, token=None)[0] == 401
    assert _get(port, Q, token="wrong")[0] == 401
    assert _get(port, Q, token=TOK + "x")[0] == 401
    st, _, _ = _get(port, Q, token=None, headers={"Authorization": TOK})
    assert st == 401
    assert TOK not in capsys.readouterr().out


def test_compare_is_constant_time(monkeypatch):
    monkeypatch.setenv(X.TOKEN_ENV, TOK)
    calls = []
    real = X.hmac.compare_digest

    def spy(a, b):
        calls.append((a, b))
        return real(a, b)
    monkeypatch.setattr(X.hmac, "compare_digest", spy)
    assert X.authorized("Bearer " + TOK)
    assert not X.authorized("Bearer nope")
    assert len(calls) == 2


# ------------------------------------------------------------ happy path
def test_export_filters_kind_range_market(server, tmp_path, capsys):
    _seed(tmp_path)
    port = server()
    st, h, body = _get(port, Q)
    assert st == 200 and h.get("Transfer-Encoding") == "chunked"
    rows = [json.loads(x) for x in body.splitlines()]
    assert len(rows) == 100 and {r["kind"] for r in rows} == {"depth"}
    lo, hi = H0.timestamp(), H0.timestamp() + 7200
    assert all(lo <= r["recv_t"] < hi for r in rows)
    st, _, body = _get(port, Q.replace("depth", "trades")
                       + "&market=cpc-btc-updown-5m-b")
    assert st == 200 and len(body.splitlines()) == 100
    st, _, body = _get(port, Q + "&market=cpc-btc-updown-5m-b")
    assert st == 200 and body == b""
    for _ in range(50):                  # audit prints after the last chunk
        if X._BUSY.acquire(blocking=False):
            X._BUSY.release()
            break
        time.sleep(0.02)
    time.sleep(0.1)
    out = capsys.readouterr().out
    audits = [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
              if ln.startswith("L5_RECORDER_EXPORT ")]
    assert len(audits) == 3 and audits[0]["complete"] is True
    assert audits[0]["bytes_sent"] > 0 and "duration_s" in audits[0]
    assert TOK not in out


def test_gzip_on_the_fly(server, tmp_path):
    _seed(tmp_path)
    port = server()
    _, _, plain = _get(port, Q)
    st, h, body = _get(port, Q, headers={"Accept-Encoding": "gzip"})
    assert st == 200 and h.get("Content-Encoding") == "gzip"
    assert gzip.decompress(body) == plain


def test_rows_are_byte_identical_to_files(server, tmp_path):
    d = _seed(tmp_path)
    port = server()
    _, _, body = _get(port, Q)
    want = b"".join(ln for f in sorted(d.iterdir())
                    for ln in f.read_bytes().splitlines(keepends=True)
                    if b'"kind":"depth"' in ln
                    and H0.timestamp() <= json.loads(ln)["recv_t"]
                    < H0.timestamp() + 7200)
    assert body == want


# ------------------------------------------------------------ validation
@pytest.mark.parametrize("qs,why", [
    ("kind=depth&start=2026-12-10T23:00:00Z&end=2026-12-11T12:00:01Z",
     "range_too_long"),
    ("kind=depth&start=2026-12-11T00:00:00Z&end=2026-12-10T23:00:00Z",
     "empty_range"),
    ("kind=book&start=2026-12-10T23:00:00Z&end=2026-12-11T00:00:00Z",
     "bad_kind"),
    ("kind=depth&start=2026-12-10T23:00:00&end=2026-12-11T00:00:00Z",
     "start_not_utc"),
    ("kind=depth&start=2026-12-10T23:00:00%2B01:00"
     "&end=2026-12-11T00:00:00Z", "start_not_utc"),
    ("kind=depth&start=garbage&end=2026-12-11T00:00:00Z", "bad_start"),
    ("kind=depth&start=2026-12-10T23:00:00Z&end=2026-12-11T00:00:00Z"
     "&market=../../etc/passwd", "bad_market"),
    ("kind=depth&start=2026-12-10T23:00:00Z&end=2026-12-11T00:00:00Z"
     "&market=%2Fetc%2Fpasswd", "bad_market"),
    ("kind=depth&start=2026-12-10T23:00:00Z&end=2026-12-11T00:00:00Z"
     "&market=a%00b", "bad_market"),
    ("kind=depth&start=2026-12-10T23:00:00Z&end=2026-12-11T00:00:00Z"
     "&path=/etc/passwd", "bad_query"),
    ("kind=depth&kind=trades&start=2026-12-10T23:00:00Z"
     "&end=2026-12-11T00:00:00Z", "bad_query"),
])
def test_rejects_bad_params(server, tmp_path, qs, why):
    _seed(tmp_path)
    port = server()
    st, _, body = _get(port, "/calib-export?" + qs)
    assert st == 400 and json.loads(body)["error"] == why


@pytest.mark.parametrize("path", [
    "/calib-export/../calib/btc5m_20261210_23.jsonl",
    "/calib%2Dexport?kind=depth",
    "/calib-export%2F..%2F..%2Fetc%2Fpasswd",
    "/calib/btc5m_20261210_23.jsonl",
    "//etc/passwd",
])
def test_traversal_and_encoded_paths_404(server, tmp_path, path):
    _seed(tmp_path)
    port = server()
    st, _, body = _get(port, path)
    assert st == 404 and b"recv_t" not in body


def test_symlink_escape_skipped(server, tmp_path):
    d = _seed(tmp_path, hours=1)
    outside = tmp_path / "outside.jsonl"
    outside.write_bytes(_row("depth", "secret", H0.timestamp() + 3700))
    target = d / C.calib_filename(H0 + dt.timedelta(hours=1))
    os.symlink(outside, target)
    port = server()
    _, _, body = _get(port, Q)
    assert b"secret" not in body
    assert len(body.splitlines()) == 50
    files = X.candidate_files(tmp_path, H0, H0 + dt.timedelta(hours=2))
    assert all(f.parent == d.resolve() for f in files)


def test_calib_dir_symlink_inside_ok_only_regular_files(tmp_path):
    d = _seed(tmp_path, hours=1)
    (d / C.calib_filename(H0 + dt.timedelta(hours=1))).mkdir()
    files = X.candidate_files(tmp_path, H0, H0 + dt.timedelta(hours=2))
    assert [f.name for f in files] == [C.calib_filename(H0)]


# ------------------------------------------------------------ limits
def test_concurrency_limit_429(server, tmp_path):
    _seed(tmp_path)
    port = server()
    assert X._BUSY.acquire(blocking=False)
    try:
        st, h, _ = _get(port, Q)
        assert st == 429 and h.get("Retry-After")
    finally:
        X._BUSY.release()
    assert _get(port, Q)[0] == 200


def test_rate_limit_paces_reads(tmp_path):
    _seed(tmp_path, hours=2, per_hour=400)
    p = X.parse_params("kind=depth&start=2026-12-10T23:00:00Z"
                       "&end=2026-12-11T01:00:00Z")
    files = X.candidate_files(tmp_path, p["start"], p["end"])
    total = sum(f.stat().st_size for f in files)
    rate = total / 0.6
    stats: dict = {}
    t0 = time.monotonic()
    list(X.stream_rows(files, p, stats, rate=rate, chunk=4096))
    took = time.monotonic() - t0
    assert stats["complete"] and stats["bytes_read"] == total
    assert took >= 0.5


def test_timeout_truncates_without_terminal_chunk(tmp_path):
    _seed(tmp_path, hours=2, per_hour=400)
    p = X.parse_params("kind=depth&start=2026-12-10T23:00:00Z"
                       "&end=2026-12-11T01:00:00Z")
    files = X.candidate_files(tmp_path, p["start"], p["end"])
    stats: dict = {}
    list(X.stream_rows(files, p, stats, rate=50_000, chunk=4096,
                       deadline=time.monotonic() + 0.2))
    assert stats["complete"] is False and stats["why"] == "timeout"


def test_other_endpoints_served_during_export(server, tmp_path, monkeypatch):
    _seed(tmp_path, hours=2, per_hour=400)
    monkeypatch.setattr(X, "RATE_BYTES_S", 100_000)
    port = server()
    t = threading.Thread(target=_get, args=(port, Q))
    t.start()
    time.sleep(0.2)
    t0 = time.monotonic()
    st, _, _ = _get(port, "/status")
    assert time.monotonic() - t0 < 1.0 and st in (200, 503)
    t.join(30)


# ------------------------------------------------------------ write path
def test_writer_keeps_writing_and_no_writes_from_export(server, tmp_path,
                                                        monkeypatch):
    d = _seed(tmp_path, hours=2, per_hour=400)
    before = _snapshot(d)
    monkeypatch.setattr(X, "RATE_BYTES_S", 150_000)
    port = server()
    # export alone: data dir snapshot unchanged
    st, _, body = _get(port, Q)
    assert st == 200 and body
    assert _snapshot(d) == before
    assert not list(tmp_path.rglob("*.tmp")) and not list(
        tmp_path.rglob("*.gz"))
    # export while a simulated recorder writer appends via the real Sink
    sink = C.Sink(tmp_path, 10 ** 10, 0, free_fn=lambda p: 10 ** 12)
    done = threading.Event()
    gaps = []

    def writer():
        last = time.monotonic()
        while not done.is_set():
            assert sink.write({"kind": "depth", "slug": "w", "recv_t": 1})
            now = time.monotonic()
            gaps.append(now - last)
            last = now
            time.sleep(0.001)
    w = threading.Thread(target=writer)
    w.start()
    n0 = sink.written
    t0 = time.monotonic()
    st, _, _ = _get(port, Q)
    took = time.monotonic() - t0
    done.set()
    w.join(10)
    assert st == 200 and took > 0.3
    assert sink.written - n0 > took * 100        # kept writing throughout
    assert max(gaps) < 0.25                      # never stalled
