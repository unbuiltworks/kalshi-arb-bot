"""One-shot calib upload: window guard, integrity, idempotency, failure
handling, no credential logging, nothing written, recording unaffected.
All network traffic goes to a local fake S3 server."""
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from src import l5_recorder_calib_upload as U
from src import pmus_btc5m_calib_capture as C

UTC = dt.timezone.utc
H0 = dt.datetime(2026, 12, 10, 23, tzinfo=UTC)
END = dt.datetime(2026, 12, 11, 7, tzinfo=UTC)
AK = "AKIA-TEST-ACCESS-zz91"
SK = "secret-TEST-key-never-log-q7"
REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- fake S3
class FakeS3:
    def __init__(self):
        self.objects = {}          # key -> (body, meta)
        self.uploads = {}          # uid -> (key, meta, {n: body})
        self.log = []              # (method, key, query)
        self.fail = []             # queue: int status or "drop"
        self.lock = threading.Lock()
        self.bad_payload = 0
        fake = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _go(self):
                u = urllib.parse.urlsplit(self.path)
                key = urllib.parse.unquote(u.path).split("/", 2)[2]
                q = dict(urllib.parse.parse_qsl(u.query,
                                                keep_blank_values=True))
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                with fake.lock:
                    fake.log.append((self.command, key, q))
                    f = fake.fail.pop(0) if fake.fail else None
                if f == "drop":
                    self.close_connection = True
                    self.connection.shutdown(2)
                    return
                if f:
                    return self._send(f)
                auth = self.headers.get("Authorization") or ""
                if f"Credential={AK}/" not in auth or SK in auth:
                    return self._send(403)
                if self.headers.get("x-amz-content-sha256") != \
                        hashlib.sha256(body).hexdigest():
                    fake.bad_payload += 1
                    return self._send(400)
                meta = {k.lower()[11:]: v for k, v in self.headers.items()
                        if k.lower().startswith("x-amz-meta-")}
                fake.handle(self, key, q, body, meta)

            do_HEAD = do_PUT = do_POST = do_DELETE = _go

            def _send(self, st, hdrs=(), body=b""):
                self.send_response(st)
                for k, v in hdrs:
                    self.send_header(k, v)
                if self.command != "HEAD" or "Content-Length" not in dict(
                        hdrs):
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

        self.H = H
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def handle(self, h, key, q, body, meta):
        m = h.command
        if m == "HEAD":
            if key not in self.objects:
                return h._send(404)
            b, mt = self.objects[key]
            return h._send(200, [("Content-Length", str(len(b)))] + [
                (f"x-amz-meta-{k}", v) for k, v in mt.items()])
        if m == "PUT" and "uploadId" in q:
            up = self.uploads.get(q["uploadId"])
            if not up:
                return h._send(404)
            up[2][int(q["partNumber"])] = body
            return h._send(200, [("ETag", '"%s"' %
                                  hashlib.md5(body).hexdigest())])
        if m == "PUT":
            self.objects[key] = (body, meta)
            return h._send(200)
        if m == "POST" and "uploads" in q:
            uid = f"u{len(self.uploads) + 1}"
            self.uploads[uid] = (key, meta, {})
            return h._send(200, body=(
                "<InitiateMultipartUploadResult><UploadId>%s</UploadId>"
                "</InitiateMultipartUploadResult>" % uid).encode())
        if m == "POST" and "uploadId" in q:
            k, mt, parts = self.uploads.pop(q["uploadId"])
            self.objects[k] = (b"".join(parts[i] for i in sorted(parts)), mt)
            return h._send(200, body=b"<CompleteMultipartUploadResult/>")
        if m == "DELETE" and "uploadId" in q:
            self.uploads.pop(q["uploadId"], None)
            return h._send(204)
        return h._send(400)

    def data_puts(self):
        return [x for x in self.log if x[0] == "PUT"]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def s3():
    f = FakeS3()
    yield f
    f.close()


def _cfg(fake):
    return {"endpoint": f"http://127.0.0.1:{fake.port}", "bucket": "bkt",
            "access_key": AK, "secret_key": SK, "region": "auto",
            "url_style": "path"}


def _row(kind, t, **kw):
    return (json.dumps({"kind": kind, "slug": "cpc-btc-updown-5m-a",
                        "recv_t": t, **kw}, separators=(",", ":"),
                       sort_keys=True) + "\n").encode()


def _seed(root, hours=8, per_hour=40, pad=0):
    d = Path(root) / C.CALIB_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    for i in range(-1, hours):
        h = H0 + dt.timedelta(hours=i)
        with open(d / C.calib_filename(h), "wb") as f:
            for j in range(per_hour):
                t = h.timestamp() + j * (3600 / per_hour)
                f.write(_row("depth", t, bids=["x" * pad]))
                f.write(_row("trade", t, price=0.5))
                f.write(_row("index", t))
    return d


def _tree(root):
    return sorted((str(p.relative_to(root)), p.stat().st_size,
                   p.stat().st_mtime_ns) for p in Path(root).rglob("*"))


def _up(root, fake, rng=None, sleeps=None, **kw):
    rng = rng or {"start": H0, "end": END, "kinds": ["depth", "trades"]}
    sl = sleeps.append if sleeps is not None else (lambda s: None)
    kw.setdefault("free_fn", lambda: (True, 10 ** 12))
    kw.setdefault("rate", 1e9)
    kw.setdefault("sleep", sl)
    return U.Uploader(root, rng, U.S3(_cfg(fake), sleep=sl), 5 << 30, **kw)


# ------------------------------------------------------------ flag parsing
def test_flag_off_is_noop(monkeypatch):
    monkeypatch.delenv(U.FLAG_ENV, raising=False)
    before = {t.name for t in threading.enumerate()}
    assert U.install(env={}) is None
    assert U.install(env={U.FLAG_ENV: "  "}) is None
    assert {t.name for t in threading.enumerate()} == before


def test_flag_off_main_path_parity(tmp_path):
    """With the flag unset nothing else in the recorder changes: the export
    stream is byte-identical and the Sink output is unchanged."""
    from src import l5_recorder_calib_export as X
    d = _seed(tmp_path, hours=2)
    p = {"kind": "depth", "row_kind": "depth", "start": H0,
         "end": H0 + dt.timedelta(hours=2), "market": None}
    files = X.candidate_files(tmp_path, p["start"], p["end"])
    a = b"".join(X.stream_rows(files, p, {}, rate=1e9))
    seen = []
    b = b"".join(X.stream_rows(files, p, {}, rate=1e9, on_chunk=seen.append))
    assert a == b and len(a) > 0
    assert b"".join(seen) == b"".join(f.read_bytes() for f in files)
    src = (REPO / "src" / "pmus_ws_evidence_recorder_enriched.py").read_text()
    assert "calib_upload.install()" in src
    assert d.is_dir()


@pytest.mark.parametrize("raw", [
    "2026-12-10T22:00:00Z/2026-12-11T07:00:00Z",
    "2026-12-10T23:00:00Z/2026-12-11T08:00:00Z",
    "2026-12-11T23:00:00Z/2026-12-12T07:00:00Z",
    '{"start":"2026-12-09T23:00:00Z","end":"2026-12-10T07:00:00Z"}',
    '{"start":"2026-12-10T23:00:00Z","end":"2026-12-11T07:00:00Z",'
    '"kinds":["index"]}',
    '{"start":"2026-12-10T23:00:00Z","end":"2026-12-11T07:00:00Z","x":1}',
    "2026-12-10T23:00:00+01:00/2026-12-11T07:00:00Z",
    "2026-12-11T07:00:00Z/2026-12-10T23:00:00Z",
    "garbage",
])
def test_outside_window_or_bad_flag_refused(raw, capsys):
    with pytest.raises(U.Refused):
        U.parse_flag(raw)
    env = {U.FLAG_ENV: raw, **{v: "x" for v in U.S3_ENV.values()}}
    env[U.S3_ENV["endpoint"]] = "https://t3.storageapi.dev"
    assert U.install(env=env) is None
    assert '"event": "refused"' in capsys.readouterr().out


def test_allowed_window_accepted():
    r = U.parse_flag("2026-12-10T23:00:00Z/2026-12-11T07:00:00Z")
    assert (r["start"], r["end"], r["kinds"]) == (H0, END,
                                                  ["depth", "trades"])
    r = U.parse_flag('{"start":"2026-12-11T01:00:00Z",'
                     '"end":"2026-12-11T02:00:00Z","kinds":["trades"]}')
    assert r["kinds"] == ["trades"]


def test_missing_s3_vars_refused(capsys):
    t = U.install(env={U.FLAG_ENV: "2026-12-10T23:00:00Z/2026-12-11T07:00:00Z"})
    assert t is None
    assert "missing_s3_vars" in capsys.readouterr().out


def test_sigv4_known_vector():
    """AWS documented example (GET object, us-east-1)."""
    h = U.sign("GET", "examplebucket.s3.amazonaws.com", "/test.txt", {},
               {"range": "bytes=0-9"},
               "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
               "AKIAIOSFODNN7EXAMPLE",
               "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1",
               dt.datetime(2013, 5, 24, tzinfo=UTC))
    assert h["authorization"].endswith(
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6"
        "036bdb41")


# ------------------------------------------------------------ upload
def test_upload_integrity_and_manifest(tmp_path, s3, capsys):
    d = _seed(tmp_path)
    assert _up(tmp_path, s3).run() == "complete"
    pre = U.prefix_for({"start": H0, "end": END})
    man = json.loads(s3.objects[f"{pre}/MANIFEST.json"][0])
    assert len(man["files"]) == 2 * 9             # hour before start + 8
    for e in man["files"]:
        body, meta = s3.objects[f"{pre}/{e['key']}"]
        assert len(body) == e["bytes"]
        assert hashlib.sha256(body).hexdigest() == e["sha256"] == \
            meta["sha256"]
        src = d / e["source_file"]
        assert hashlib.sha256(src.read_bytes()).hexdigest() == \
            e["source_sha256"] == meta["source-sha256"]
        assert body.count(b"\n") == e["rows"]
    assert man["total_rows"] == 2 * 8 * 40
    assert f"{pre}/COMPLETE.json" in s3.objects
    # retrieval-side verifier on a downloaded copy
    dl = tmp_path.parent / (tmp_path.name + "_dl")
    for k, (b, _) in s3.objects.items():
        if k.startswith(pre + "/"):
            p = dl / k[len(pre) + 1:]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b)
    r = subprocess.run([sys.executable, "-I",
                        str(REPO / "scripts" / "verify_calib_download.py"),
                        str(dl)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout
    first = man["files"][0]["key"]
    (dl / first).write_bytes((dl / first).read_bytes() + b"{}\n")
    r = subprocess.run([sys.executable, "-I",
                        str(REPO / "scripts" / "verify_calib_download.py"),
                        str(dl)], capture_output=True, text=True)
    assert r.returncode == 1 and "BAD" in r.stdout


def test_multipart_parts(tmp_path, s3, monkeypatch):
    monkeypatch.setattr(U, "PART_BYTES", 5000)
    _seed(tmp_path, hours=1, per_hour=200, pad=50)
    rng = {"start": H0, "end": H0 + dt.timedelta(hours=1), "kinds": ["depth"]}
    assert _up(tmp_path, s3, rng=rng).run() == "complete"
    parts = [x for x in s3.log if x[0] == "PUT" and "partNumber" in x[2]]
    assert len(parts) > 3
    pre = U.prefix_for(rng)
    man = json.loads(s3.objects[f"{pre}/MANIFEST.json"][0])
    for e in man["files"]:
        assert hashlib.sha256(s3.objects[f"{pre}/{e['key']}"][0]
                              ).hexdigest() == e["sha256"]


def test_restart_idempotent(tmp_path, s3, capsys):
    _seed(tmp_path)
    assert _up(tmp_path, s3).run() == "complete"
    n = len(s3.log)
    assert _up(tmp_path, s3).run() == "complete"
    assert s3.log[n:] == [("HEAD", U.prefix_for(
        {"start": H0, "end": END}) + "/COMPLETE.json", {})]
    assert '"already": true' in capsys.readouterr().out


def test_restart_after_partial_skips_existing(tmp_path, s3):
    _seed(tmp_path)
    s3.fail = []
    up = _up(tmp_path, s3)
    # fail closed partway: every request after the 20th gets a 403
    orig = up.s3._once
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] > 20:
            return 403, {}, b""
        return orig(*a, **k)

    up.s3._once = flaky
    assert U.run_guarded(up) == "failed"
    done = [k for k in s3.objects if k.endswith(".jsonl")]
    assert done
    s3.log.clear()
    assert _up(tmp_path, s3).run() == "complete"
    created = {x[1] for x in s3.log if x[0] == "POST" and "uploads" in x[2]}
    assert not created & set(done)               # existing objects skipped


def test_existing_object_with_wrong_checksum_reuploaded(tmp_path, s3):
    _seed(tmp_path, hours=1)
    rng = {"start": H0, "end": H0 + dt.timedelta(hours=1), "kinds": ["depth"]}
    pre = U.prefix_for(rng)
    key = f"{pre}/depth/{C.calib_filename(H0)[:-6]}.depth.jsonl"
    s3.objects[key] = (b"stale\n", {"sha256": "0" * 64})
    assert _up(tmp_path, s3, rng=rng).run() == "complete"
    assert s3.objects[key][0] != b"stale\n"


def test_checksum_mismatch_retried_then_refused(tmp_path, s3, monkeypatch,
                                                capsys):
    _seed(tmp_path, hours=1)
    rng = {"start": H0, "end": H0 + dt.timedelta(hours=1), "kinds": ["depth"]}
    up = _up(tmp_path, s3, rng=rng)
    orig = up._scan
    n = {"i": 0}

    def scan(path, p, sink=None):
        r = orig(path, p, sink)
        n["i"] += 1
        if sink is not None and n["i"] <= 3:   # first upload pass "changes"
            r = dict(r, sha256="f" * 64)
        return r

    up._scan = scan
    assert up.run() == "complete"               # one retry fixes it
    assert "retry_object" in capsys.readouterr().out
    assert not s3.uploads                       # aborted upload cleaned up

    s3b = FakeS3()
    try:
        up = _up(tmp_path, s3b, rng=rng)
        orig2 = up._scan
        up._scan = lambda path, p, sink=None: (
            dict(orig2(path, p, sink), sha256="e" * 64) if sink is not None
            else orig2(path, p, sink))
        assert U.run_guarded(up) == "failed"
        assert "checksum_mismatch" in capsys.readouterr().out
        assert not [k for k in s3b.objects if k.endswith(".jsonl")]
        assert not any(k.endswith("COMPLETE.json") for k in s3b.objects)
        assert not s3b.uploads
    finally:
        s3b.close()


def test_network_failure_backoff_then_fail_closed(tmp_path, s3, capsys):
    _seed(tmp_path, hours=1)
    rng = {"start": H0, "end": H0 + dt.timedelta(hours=1), "kinds": ["depth"]}
    sleeps = []
    s3.fail = [503, "drop", 500]                # transient: recovered
    assert _up(tmp_path, s3, rng=rng, sleeps=sleeps).run() == "complete"
    assert sleeps[:3] == [2.0, 4.0, 8.0]
    s3b = FakeS3()
    try:
        s3b.fail = [503] * 100
        sleeps = []
        up = _up(tmp_path, s3b, rng=rng, sleeps=sleeps)
        assert U.run_guarded(up) == "failed"
        assert sleeps == [2.0, 4.0, 8.0, 16.0, 32.0]
        out = capsys.readouterr().out
        assert '"event": "failed"' in out and "gave_up" in out
        assert not s3b.objects
    finally:
        s3b.close()


def test_refuses_low_free_space(tmp_path, s3, capsys):
    _seed(tmp_path, hours=1)
    sleeps = []
    up = _up(tmp_path, s3, sleeps=sleeps, free_fn=lambda: (False, 1))
    assert U.run_guarded(up) == "refused"
    assert len(sleeps) == U.FREE_WAIT_TRIES
    assert not [x for x in s3.log if x[0] != "HEAD"]
    assert "refused_low_free" in capsys.readouterr().out


def test_free_ok_needs_margin(tmp_path, monkeypatch):
    import shutil as sh
    from collections import namedtuple
    Du = namedtuple("Du", "total used free")
    monkeypatch.setattr(sh, "disk_usage", lambda p: Du(1, 1, (5 << 30)
                                                       + U.FREE_MARGIN - 1))
    assert U.free_ok(tmp_path, 5 << 30)[0] is False
    monkeypatch.setattr(sh, "disk_usage", lambda p: Du(1, 1, (5 << 30)
                                                       + U.FREE_MARGIN))
    assert U.free_ok(tmp_path, 5 << 30)[0] is True


def test_refuses_open_hour(tmp_path, s3):
    _seed(tmp_path, hours=1)
    up = _up(tmp_path, s3, now=lambda: END - dt.timedelta(minutes=10))
    assert U.run_guarded(up) == "refused"
    assert not s3.log


def test_credentials_never_logged(tmp_path, s3, capsys):
    _seed(tmp_path, hours=1)
    rng = {"start": H0, "end": H0 + dt.timedelta(hours=1), "kinds": ["depth"]}
    s3.fail = [500, "drop"]
    _up(tmp_path, s3, rng=rng).run()
    s3b = FakeS3()
    try:
        s3b.fail = ["drop"] * 50
        U.run_guarded(_up(tmp_path, s3b, rng=rng))
    finally:
        s3b.close()
    env = {U.FLAG_ENV: "nope", U.S3_ENV["access_key"]: AK,
           U.S3_ENV["secret_key"]: SK}
    U.install(env=env)
    out = capsys.readouterr()
    for s in (AK, SK):
        assert s not in out.out and s not in out.err


def test_nothing_written_to_data_dir(tmp_path, s3):
    _seed(tmp_path)
    before = _tree(tmp_path)
    assert _up(tmp_path, s3).run() == "complete"
    assert _tree(tmp_path) == before


def test_writer_not_stalled_during_upload(tmp_path, s3):
    _seed(tmp_path, hours=2, per_hour=400, pad=200)
    sink = C.Sink(tmp_path, 1 << 30, 0, free_fn=lambda p: 1 << 40)
    gaps, stop = [], threading.Event()

    def writer():
        last = time.monotonic()
        while not stop.is_set():
            assert sink.write({"kind": "depth", "recv_t": time.time()})
            now = time.monotonic()
            gaps.append(now - last)
            last = now
            time.sleep(0.005)

    w = threading.Thread(target=writer)
    w.start()
    rng = {"start": H0, "end": H0 + dt.timedelta(hours=2),
           "kinds": ["depth", "trades"]}
    t0 = time.monotonic()
    try:
        assert _up(tmp_path, s3, rng=rng, rate=400_000,
                   sleep=time.sleep).run() == "complete"
    finally:
        stop.set()
        w.join()
    assert time.monotonic() - t0 > 1.0          # the upload really ran paced
    assert len(gaps) > 50 and max(gaps) < 0.25
    assert sink.refused == 0


def test_install_thread_runs_and_idles(tmp_path, s3, monkeypatch, capsys):
    _seed(tmp_path, hours=1)
    monkeypatch.setattr(U, "free_ok", lambda root, mf: (True, 1 << 40))
    monkeypatch.setattr(U.X, "RATE_BYTES_S", 1e9)
    env = {U.FLAG_ENV: '{"start":"2026-12-10T23:00:00Z",'
                       '"end":"2026-12-11T00:00:00Z","kinds":["trades"]}',
           U.S3_ENV["endpoint"]: f"http://127.0.0.1:{s3.port}",
           U.S3_ENV["bucket"]: "bkt", U.S3_ENV["access_key"]: AK,
           U.S3_ENV["secret_key"]: SK, U.S3_ENV["url_style"]: "path"}
    t = U.install(root=tmp_path, env=env)
    assert t is not None and t.daemon and t.name == "l5-calib-upload"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not any(
            k.endswith("COMPLETE.json") for k in s3.objects):
        time.sleep(0.05)
    assert any(k.endswith("COMPLETE.json") for k in s3.objects)
    assert t.is_alive()                          # idles, does not exit/repeat


def test_dockerfile_copies_upload_module():
    df = (REPO / "deploy" / "pmus_ws_recorder" / "Dockerfile").read_text()
    for m in ("l5_recorder_calib_export.py", "l5_recorder_calib_upload.py"):
        assert f"COPY src/{m} src/{m}" in df
