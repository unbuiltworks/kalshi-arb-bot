"""One-shot export upload of completed hours (calib + md parts): flag-off
parity, window validation, manifest/sha256 correctness, read-only sources,
idempotency/retry, failure isolation, no credential logging. All network
traffic goes to a local fake S3 server."""
import datetime as dt
import gzip
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.parse
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from src import l5_recorder_calib_upload as U
from src import md_capture as M
from src import pmus_btc5m_calib_capture as C

UTC = dt.timezone.utc
H0 = dt.datetime(2026, 12, 12, 19, tzinfo=UTC)
END = dt.datetime(2026, 12, 13, 6, tzinfo=UTC)
NOW = END + dt.timedelta(minutes=10)
AK = "AKIA-TEST-ACCESS-zz91"
SK = "secret-TEST-key-never-log-q7"
REPO = Path(__file__).resolve().parents[1]
SLUG = "cpc-btc-updown-5m-a"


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

            do_GET = do_HEAD = do_PUT = do_POST = do_DELETE = _go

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
        if m == "GET":
            if key not in self.objects:
                return h._send(404)
            return h._send(200, body=self.objects[key][0])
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


def _env(fake, raw):
    return {U.FLAG_ENV: raw,
            U.S3_ENV["endpoint"]: f"http://127.0.0.1:{fake.port}",
            U.S3_ENV["bucket"]: "bkt", U.S3_ENV["access_key"]: AK,
            U.S3_ENV["secret_key"]: SK, U.S3_ENV["url_style"]: "path"}


def _crow(kind, t, **kw):
    return (json.dumps({"kind": kind, "slug": SLUG, "recv_t": t, **kw},
                       separators=(",", ":"), sort_keys=True)
            + "\n").encode()


def _seed_calib(root, start=H0, hours=11, per_hour=20, pad=0):
    d = Path(root) / U.CALIB_SUBDIR
    d.mkdir(parents=True, exist_ok=True)
    for i in range(-1, hours + 1):          # includes hour before + after
        h = start + dt.timedelta(hours=i)
        with open(d / U.calib_filename(h), "wb") as f:
            for j in range(per_hour):
                t = h.timestamp() + j * (3600 / per_hour)
                f.write(_crow("depth", t, bids=[["0.5", "x" * pad]]))
                f.write(_crow("trade", t, price=0.5, qty=3,
                              event_time=int(t * 1000) - 50))
                f.write(_crow("index", t))
    return d


def _mrec(k, rw_s, **kw):
    rw = int(rw_s * 1e9)
    r = {"v": 1, "k": k, "m": SLUG, "rw": rw, "rm": rw, "xt": rw - 10 ** 7,
         "xt_raw": None}
    r.update(kw)
    return json.dumps(r, separators=(",", ":"), default=str).encode() + b"\n"


def _seed_md(root, start=H0 - dt.timedelta(hours=1), hours=13, step=30.0,
             open_last=False):
    """One part per hour opened at hh:00:05, records every `step` s, a gap
    record each hour, a resnap each 300 s. If open_last, the newest part is
    left half-written (sync-flushed, not closed), like the live writer."""
    d = Path(root) / "md"
    d.mkdir(parents=True, exist_ok=True)
    for i in range(hours):
        t0 = start.timestamp() + i * 3600 + 5
        name = (f"md_{dt.datetime.fromtimestamp(t0, UTC):%Y%m%dT%H%M%S}"
                f"_77_{i + 1:05d}.jsonl.gz")
        lines = []
        t = t0
        while t < t0 + 3600 - 1:
            lines.append(_mrec("book", t, b=[["0.51", "10"], ["0.50", "7"]],
                               a=[["0.53", "4"]], nb=2, na=1))
            lines.append(_mrec("trade", t + 1, px="0.52", qty="3.5",
                               side="buy", id=f"t{int(t)}"))
            if int(t - t0) % 300 < step:
                lines.append(_mrec("resnap", t + 2, age_ns=5))
            t += step
        lines.append(_mrec("gap", t0 + 100, reason="silence",
                           start_rw=int((t0 + 10) * 1e9),
                           end_rw=int((t0 + 100) * 1e9), xt=None))
        if open_last and i == hours - 1:
            co = zlib.compressobj(6, zlib.DEFLATED, 31)
            body = co.compress(b"".join(lines)) + co.flush(zlib.Z_SYNC_FLUSH)
            (d / name).write_bytes(body)   # gzip trailer never written
        else:
            (d / name).write_bytes(gzip.compress(b"".join(lines)))
    return d


def _seed(root, **kw):
    _seed_calib(root, **kw)
    _seed_md(root)


def _tree(root):
    out = []
    for p in sorted(Path(root).rglob("*")):
        st = p.stat()
        out.append((str(p.relative_to(root)), st.st_size, st.st_mtime_ns,
                    st.st_ino, st.st_mode,
                    hashlib.sha256(p.read_bytes()).hexdigest()
                    if p.is_file() else None))
    return out


def _rng(start=H0, end=END, sources=("calib", "md")):
    return {"start": start, "end": end, "sources": list(sources)}


def _up(root, fake, rng=None, sleeps=None, **kw):
    sl = sleeps.append if sleeps is not None else (lambda s: None)
    kw.setdefault("free_fn", lambda: (True, 10 ** 12))
    kw.setdefault("rate", 1e9)
    kw.setdefault("sleep", sl)
    kw.setdefault("now", lambda: NOW)
    return U.Uploader(root, rng or _rng(), U.S3(_cfg(fake), sleep=sl),
                      5 << 30, **kw)


def _pre(rng=None):
    return U.prefix_for(rng or _rng())


def _manifest(fake, rng=None):
    return json.loads(fake.objects[f"{_pre(rng)}/MANIFEST.json"][0])


# ------------------------------------------------------- flag off = live
def test_flag_off_is_noop(monkeypatch):
    monkeypatch.delenv(U.FLAG_ENV, raising=False)
    before = {t.name for t in threading.enumerate()}
    called = []
    monkeypatch.setattr(U.S3, "_once", lambda *a, **k: called.append(a))
    monkeypatch.setattr(U, "read_source", lambda *a, **k: called.append(a))
    assert U.install(env={}) is None
    assert U.install(env={U.FLAG_ENV: "  "}) is None
    assert {t.name for t in threading.enumerate()} == before
    assert called == []


def test_flag_off_subprocess_no_thread_no_socket(tmp_path):
    """Fresh interpreter, flag unset, S3 vars set: install() is None, no
    thread, no socket created, nothing written."""
    code = (
        "import socket, threading, sys\n"
        "made=[]\n"
        "orig=socket.socket.__init__\n"
        "def spy(self,*a,**k):\n made.append(1); orig(self,*a,**k)\n"
        "socket.socket.__init__=spy\n"
        "from src import l5_recorder_calib_upload as U\n"
        "n=threading.active_count()\n"
        "assert U.install()is None\n"
        "assert threading.active_count()==n and not made\n"
        "print('OK')\n")
    env = {k: v for k, v in os.environ.items() if k != U.FLAG_ENV}
    env.update({v: "x" for v in U.S3_ENV.values()})
    env["PMUS_WS_ROOT"] = str(tmp_path)
    r = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.strip() == "OK", r.stderr
    assert list(tmp_path.iterdir()) == []


def test_only_delta_vs_live_is_install_hook():
    """The recorder entrypoint differs from 0e7513b92 only by the guarded
    install() call (checked textually so the test needs no git history)."""
    src = (REPO / "src" / "pmus_ws_evidence_recorder_enriched.py").read_text()
    assert src.count("calib_upload.install()") == 1
    i = src.index("calib_upload.install()")
    assert src.index("calib.install(base)") < i < src.index(
        "return base.main()")


def test_calib_naming_matches_live_sink(tmp_path):
    sink = C.Sink(tmp_path, 1 << 20, 0, free_fn=lambda p: 1 << 40)
    assert sink.write({"kind": "depth", "recv_t": 1.0})
    (f,) = (tmp_path / U.CALIB_SUBDIR).iterdir()
    now = dt.datetime.now(UTC)
    assert f.name in {U.calib_filename(now),
                      U.calib_filename(now - dt.timedelta(hours=1))}


def test_dockerfile_copies_upload_module():
    df = (REPO / "deploy" / "pmus_ws_recorder" / "Dockerfile").read_text()
    assert ("COPY src/l5_recorder_calib_upload.py "
            "src/l5_recorder_calib_upload.py") in df
    assert "COPY src/md_capture.py src/md_capture.py" in df


# ------------------------------------------------------- window validation
@pytest.mark.parametrize("raw,why", [
    ("2026-12-12T20:00:00Z/2026-12-13T06:00:00Z", "required_start"),
    ("2026-12-12T19:00:00Z/2026-12-14T20:00:00Z", "span_too_long"),
    ("2026-12-11T05:00:00Z/2026-12-13T06:00:00Z", "span_too_long"),
    ("2026-12-12T19:30:00Z/2026-12-13T06:00:00Z", "not_whole_hour"),
    ("2026-12-12T19:00:00Z/2026-12-13T06:00:01Z", "not_whole_hour"),
    ("2026-12-12T19:00:00+01:00/2026-12-13T06:00:00Z", "not_utc"),
    ("2026-12-12T19:00:00/2026-12-13T06:00:00Z", "not_utc"),
    ("2026-12-13T06:00:00Z/2026-12-12T19:00:00Z", "empty_range"),
    ("2026-12-09T19:00:00Z/2026-12-10T19:00:00Z", "start_too_early"),
    ("2026-12-12T17:00:00Z/2026-12-12T19:00:00Z", "required_start"),
    ("garbage", "bad_flag_range"),
    ("a/b/c", "bad_flag_range"),
    ("2026-12-12T19:00:00Z/", "bad_end"),
    ('{"start":"2026-12-12T19:00:00Z"', "bad_flag_json"),
    ('{"start":"2026-12-12T19:00:00Z","end":"2026-12-13T06:00:00Z",'
     '"x":1}', "bad_flag_keys"),
    ('{"start":"2026-12-12T19:00:00Z","end":"2026-12-13T06:00:00Z",'
     '"sources":["etc"]}', "bad_sources"),
    ('{"start":"2026-12-12T19:00:00Z","end":"2026-12-13T06:00:00Z",'
     '"sources":[]}', "bad_sources"),
    ('{"start":19,"end":"2026-12-13T06:00:00Z"}', "bad_start"),
])
def test_bad_window_refused(raw, why, capsys):
    with pytest.raises(U.Refused) as e:
        U.parse_flag(raw)
    assert why in str(e.value)
    env = {U.FLAG_ENV: raw, **{v: "x" for v in U.S3_ENV.values()}}
    env[U.S3_ENV["endpoint"]] = "https://t3.storageapi.dev"
    assert U.install(env=env) is None
    out = capsys.readouterr().out
    assert '"event": "refused"' in out


def test_good_windows_accepted():
    r = U.parse_flag("2026-12-12T19:00:00Z/2026-12-13T06:00:00Z")
    assert (r["start"], r["end"], r["sources"]) == (H0, END,
                                                    ["calib", "md"])
    r = U.parse_flag('{"start":"2026-12-12T18:00:00Z",'
                     '"end":"2026-12-14T18:00:00Z","sources":["md"]}')
    assert r["sources"] == ["md"] and r["end"] - r["start"] == U.MAX_SPAN


def test_open_hour_refused(tmp_path, s3):
    _seed(tmp_path)
    for now in (END - dt.timedelta(minutes=30), END,
                END + dt.timedelta(seconds=U.SETTLE_S - 1)):
        with pytest.raises(U.Refused, match="range_not_closed"):
            _up(tmp_path, s3, now=lambda n=now: n).run()
    assert s3.log == []                       # nothing contacted
    U.check_closed(_rng(), END + dt.timedelta(seconds=U.SETTLE_S))


def test_install_refuses_open_hour(capsys):
    end = dt.datetime.now(UTC).replace(minute=0, second=0, microsecond=0) \
        + dt.timedelta(hours=1)
    raw = f"2026-12-12T19:00:00Z/{end:%Y-%m-%dT%H}:00:00Z"
    env = {U.FLAG_ENV: raw, **{v: "x" for v in U.S3_ENV.values()}}
    env[U.S3_ENV["endpoint"]] = "https://t3.storageapi.dev"
    env[U.S3_ENV["url_style"]] = "path"
    assert U.install(env=env) is None
    out = capsys.readouterr().out
    assert "range_not_closed" in out or "span_too_long" in out


def test_missing_s3_vars_refused(capsys):
    t = U.install(env={U.FLAG_ENV: "2026-12-12T19:00:00Z/2026-12-13T06:00:00Z"})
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


# ------------------------------------------------------- source selection
def test_md_part_selection(tmp_path):
    d = _seed_md(tmp_path)
    got = [p.name for p in U.md_files(d, H0, END)]
    # the 18:00:05 part is kept: its successor opens after `start`, so it
    # can hold records from 19:00:00..19:00:05
    assert got[0].startswith("md_20261212T180005")
    assert got[-1].startswith("md_20261213T050005")
    assert len(got) == 12
    (d / "md_bogus.jsonl.gz").write_bytes(b"x")
    (d / "../outside.jsonl.gz").write_bytes(b"x")
    os.symlink(tmp_path / "outside.jsonl.gz",
               d / "md_20261212T200000_1_00001.jsonl.gz")
    assert [p.name for p in U.md_files(d, H0, END)] == got


def test_calib_selection_whitelist(tmp_path):
    d = _seed_calib(tmp_path)
    names = [p.name for p in U.calib_files(tmp_path, H0, END)]
    assert names[0] == U.calib_filename(H0 - dt.timedelta(hours=1))
    assert names[-1] == U.calib_filename(END - dt.timedelta(hours=1))
    assert len(names) == 12


# ------------------------------------------------------- upload + manifest
def _calib_expected(root, lo, hi):
    out = []
    for p in U.calib_files(root, H0, END):
        for ln in p.read_bytes().splitlines(keepends=True):
            if lo <= json.loads(ln)["recv_t"] < hi:
                out.append(ln)
    return out


def test_upload_manifest_and_sha256(tmp_path, s3, capsys):
    _seed(tmp_path)
    assert _up(tmp_path, s3).run() == "complete"
    man = _manifest(s3)
    pre = _pre()
    assert man["schema"] == 2 and len(man["hours"]) == 11
    assert {e["source"] for e in man["files"]} == {"calib", "md"}
    lo, hi = H0.timestamp(), END.timestamp()
    calib_rows, md_rows = [], []
    for e in man["files"]:
        body, meta = s3.objects[f"{pre}/{e['key']}"]
        assert len(body) == e["bytes"]
        assert hashlib.sha256(body).hexdigest() == e["sha256"]
        src = Path(tmp_path, "calib" if e["source"] == "calib" else "md",
                   e["source_file"]).read_bytes()
        assert hashlib.sha256(src).hexdigest() == e["source_sha256"] \
            == meta["source-sha256"]
        assert e["source_bytes"] == len(src)
        rows = (gzip.decompress(body) if e["source"] == "md"
                else body).splitlines(keepends=True)
        assert len(rows) == e["records"] == sum(
            h["records"] for h in e["hours"].values())
        (md_rows if e["source"] == "md" else calib_rows).extend(rows)
        side = json.loads(s3.objects[f"{pre}/{e['key']}.stats.json"][0])
        assert side == e
    assert calib_rows == _calib_expected(tmp_path, lo, hi)
    # md: every record with rw in window, unmodified, none outside
    want = [ln for r in sorted((tmp_path / "md").iterdir())
            for ln in gzip.decompress(r.read_bytes()).splitlines(True)
            if lo <= json.loads(ln)["rw"] / 1e9 < hi]
    assert md_rows == want
    kinds = {json.loads(x)["k"] for x in md_rows}
    assert kinds == {"book", "trade", "resnap", "gap"}
    tr = next(json.loads(x) for x in md_rows if b'"trade"' in x)
    assert tr["qty"] == "3.5" and tr["xt"] and tr["rw"]
    # per-hour aggregate: every hour present for both sources
    for src in ("calib", "md"):
        assert sorted(man["by_hour"][src]) == man["hours"]
    h = man["by_hour"]["md"]["2026-12-12T19Z"]
    assert h["gaps"] == 1 and h["resnaps"] >= 11
    assert h["first_xt"] < h["first_recv"] and h["last_xt"] < h["last_recv"]
    assert man["total_bytes"] == sum(e["bytes"] for e in man["files"])
    done = json.loads(s3.objects[f"{pre}/COMPLETE.json"][0])
    assert done["manifest_sha256"] == hashlib.sha256(
        s3.objects[f"{pre}/MANIFEST.json"][0]).hexdigest()
    assert s3.bad_payload == 0
    out = capsys.readouterr().out
    assert AK not in out and SK not in out


def test_multipart_parts(tmp_path, s3, monkeypatch):
    monkeypatch.setattr(U, "PART_BYTES", 5000)
    _seed_calib(tmp_path, hours=2, per_hour=50, pad=100)
    rng = _rng(end=H0 + dt.timedelta(hours=2), sources=["calib"])
    assert _up(tmp_path, s3, rng=rng).run() == "complete"
    parts = [x for x in s3.log if x[0] == "PUT" and "partNumber" in x[2]]
    assert len(parts) > 3
    for e in _manifest(s3, rng)["files"]:
        b = s3.objects[f"{_pre(rng)}/{e['key']}"][0]
        assert hashlib.sha256(b).hexdigest() == e["sha256"]


def test_open_md_part_truncated_gzip_tail(tmp_path, s3):
    """The newest part is still being written (no gzip trailer): records
    in the window are exported, the flag gz_tail_truncated is set."""
    _seed_calib(tmp_path)
    _seed_md(tmp_path, hours=13, open_last=True)
    assert _up(tmp_path, s3).run() == "complete"
    man = _manifest(s3)
    last = [e for e in man["files"] if e["source"] == "md"][-1]
    assert last["gz_tail_truncated"] and last["records"] > 0
    assert last["decode_error"] is None


def test_corrupt_md_part_recorded_not_fatal(tmp_path, s3):
    _seed_calib(tmp_path)
    d = _seed_md(tmp_path)
    victim = sorted(d.iterdir())[3]
    b = bytearray(victim.read_bytes())
    b[200:260] = b"\x00" * 60
    os.chmod(victim, 0o644)
    victim.write_bytes(bytes(b))
    assert _up(tmp_path, s3).run() == "complete"
    e = next(e for e in _manifest(s3)["files"]
             if e["source_file"] == victim.name)
    assert e["decode_error"]


# ------------------------------------------------------- read-only sources
def test_source_files_untouched(tmp_path, s3):
    _seed(tmp_path)
    before = _tree(tmp_path)
    assert _up(tmp_path, s3).run() == "complete"
    assert _up(tmp_path, s3).run() == "complete"
    assert _tree(tmp_path) == before          # names, size, mtime, inode,
    #                                           mode, content


def test_opens_are_read_only(tmp_path, s3, monkeypatch):
    _seed(tmp_path)
    flags = []
    real = os.open

    def spy(path, fl, *a, **k):
        flags.append(fl)
        return real(path, fl, *a, **k)

    monkeypatch.setattr(U.os, "open", spy)
    assert _up(tmp_path, s3).run() == "complete"
    assert flags and all(f & (os.O_WRONLY | os.O_RDWR | os.O_CREAT
                              | os.O_TRUNC | os.O_APPEND) == 0 for f in flags)
    assert all(f & os.O_NOFOLLOW for f in flags)


# ------------------------------------------------------- idempotency/retry
def test_restart_idempotent(tmp_path, s3, capsys):
    _seed(tmp_path)
    assert _up(tmp_path, s3).run() == "complete"
    n = len(s3.log)
    capsys.readouterr()
    assert _up(tmp_path, s3).run() == "complete"
    assert len(s3.log) == n + 1              # only HEAD COMPLETE.json
    assert '"already": true' in capsys.readouterr().out


def test_restart_after_partial_skips_identical(tmp_path, s3):
    _seed(tmp_path)
    assert _up(tmp_path, s3).run() == "complete"
    man1 = _manifest(s3)
    pre = _pre()
    del s3.objects[f"{pre}/COMPLETE.json"]
    del s3.objects[f"{pre}/MANIFEST.json"]
    victim = man1["files"][2]["key"]
    del s3.objects[f"{pre}/{victim}"]
    s3.log.clear()
    assert _up(tmp_path, s3).run() == "complete"
    uploaded = {k for m, k, q in s3.log if m == "POST" and "uploads" in q}
    assert uploaded == {f"{pre}/{victim}"}
    assert _manifest(s3) == man1


def test_changed_source_or_bad_sidecar_reuploaded(tmp_path, s3):
    _seed(tmp_path)
    assert _up(tmp_path, s3).run() == "complete"
    pre = _pre()
    man = _manifest(s3)
    for k in ("COMPLETE.json", "MANIFEST.json"):
        del s3.objects[f"{pre}/{k}"]
    k0, k1 = man["files"][0]["key"], man["files"][1]["key"]
    s3.objects[f"{pre}/{k0}.stats.json"] = (b"{bad", {})
    b, meta = s3.objects[f"{pre}/{k1}"]
    s3.objects[f"{pre}/{k1}"] = (b, {**meta, "source-sha256": "0" * 64})
    s3.log.clear()
    assert _up(tmp_path, s3).run() == "complete"
    uploaded = {k for m, k, q in s3.log if m == "POST" and "uploads" in q}
    assert uploaded == {f"{pre}/{k0}", f"{pre}/{k1}"}


def test_source_changed_between_passes_retried(tmp_path, s3, monkeypatch):
    _seed(tmp_path)
    up = _up(tmp_path, s3)
    real = up._source_hash
    calls = []

    def flaky(path):
        n, h = real(path)
        calls.append(path)
        return (n, "f" * 64) if len(calls) == 1 else (n, h)

    monkeypatch.setattr(up, "_source_hash", flaky)
    assert up.run() == "complete"
    assert any(m == "DELETE" for m, k, q in s3.log)     # aborted once
    assert not s3.uploads


def test_network_failure_backoff_then_fail_closed(tmp_path, s3, capsys):
    _seed(tmp_path)
    sleeps = []
    s3.fail = [503] * 100
    up = _up(tmp_path, s3, sleeps=sleeps)
    assert U.run_guarded(up) == "failed"
    assert sleeps[:U.RETRIES] == [min(U.BACKOFF_MAX_S, U.BACKOFF_S * 2 ** i)
                                  for i in range(U.RETRIES)]
    out = capsys.readouterr().out
    assert '"event": "failed"' in out and SK not in out and AK not in out


def test_transient_errors_recovered(tmp_path, s3):
    _seed(tmp_path)
    s3.fail = [503, "drop", 500, 429]
    assert _up(tmp_path, s3).run() == "complete"
    assert f"{_pre()}/COMPLETE.json" in s3.objects


def test_refuses_low_free_space(tmp_path, s3, capsys):
    _seed(tmp_path)
    up = _up(tmp_path, s3, free_fn=lambda: (False, 123))
    assert U.run_guarded(up) == "refused"
    assert "low_free_space" in capsys.readouterr().out


def test_credentials_never_logged(tmp_path, s3, capsys):
    _seed(tmp_path)
    s3.fail = [403]
    assert U.run_guarded(_up(tmp_path, s3)) == "failed"
    assert _up(tmp_path, s3).run() == "complete"
    out = capsys.readouterr()
    for v in (AK, SK):
        assert v not in out.out and v not in out.err


# ------------------------------------------------------- recording unaffected
def test_writers_not_stalled_and_failure_isolated(tmp_path, s3):
    """Calib Sink and md capture keep writing while the upload runs paced
    and then fails; no write error, no refusal."""
    _seed_calib(tmp_path, hours=2, per_hour=300, pad=200)
    _seed_md(tmp_path, hours=3)
    live = tmp_path / "live"
    sink = C.Sink(live, 1 << 30, 0, free_fn=lambda p: 1 << 40)
    mdc = M.MarketDataCapture(live / "md", start=False)
    mdc.start()
    gaps, stop = [], threading.Event()

    def writer():
        last = time.monotonic()
        while not stop.is_set():
            assert sink.write({"kind": "depth", "recv_t": time.time()})
            mdc.offer({"type": "trade", "x": 1})
            now = time.monotonic()
            gaps.append(now - last)
            last = now
            time.sleep(0.005)

    w = threading.Thread(target=writer)
    w.start()
    rng = _rng(end=H0 + dt.timedelta(hours=2))
    t0 = time.monotonic()
    try:
        assert _up(tmp_path, s3, rng=rng, rate=600_000,
                   sleep=time.sleep).run() == "complete"
        s3.fail = [500] * 100
        dead = _up(tmp_path, s3, rng=_rng(end=H0 + dt.timedelta(hours=1)))
        assert U.run_guarded(dead) == "failed"
    finally:
        stop.set()
        w.join()
        mdc.stop()
    assert time.monotonic() - t0 > 0.5
    assert len(gaps) > 50 and max(gaps) < 0.25
    assert sink.refused == 0
    st = mdc.stats()
    assert st["write_errors"] == 0 and st["dropped_queue_full"] == 0
    assert st["dropped_writes"] == 0 and st["offered"] > 50


def test_install_thread_runs_and_idles(tmp_path, s3, monkeypatch, capsys):
    _seed(tmp_path)
    monkeypatch.setattr(U, "free_ok", lambda root, mf: (True, 1 << 40))
    monkeypatch.setattr(U, "RATE_BYTES_S", 1e9)
    monkeypatch.setattr(U, "MD_RATE_BYTES_S", 1e9)
    t = U.install(root=tmp_path, env=_env(
        s3, "2026-12-12T19:00:00Z/2026-12-12T21:00:00Z"))
    assert t is not None and t.daemon and t.name == "l5-calib-upload"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not any(
            k.endswith("COMPLETE.json") for k in s3.objects):
        time.sleep(0.05)
    assert any(k.endswith("COMPLETE.json") for k in s3.objects)
    assert t.is_alive()                          # idles, does not repeat


# ------------------------------------------------------- verifier
def _download(fake, rng, dest):
    pre = _pre(rng) + "/"
    for k, (b, _) in fake.objects.items():
        if k.startswith(pre):
            p = dest / k[len(pre):]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b)


def _verify(dest, *extra):
    return subprocess.run([sys.executable, "-I",
                           str(REPO / "scripts" / "verify_calib_download.py"),
                           str(dest), *extra], capture_output=True,
                          text=True, timeout=120)


CAMPS = ["--campaign", "c1=2026-12-12T19:00:00Z/2026-12-12T23:00:00Z",
         "--campaign", "c3=2026-12-13T01:00:00Z/2026-12-13T06:00:00Z"]


def test_verifier_ok(tmp_path, s3):
    _seed(tmp_path / "vol")
    assert _up(tmp_path / "vol", s3).run() == "complete"
    dl = tmp_path / "dl"
    _download(s3, _rng(), dl)
    r = _verify(dl, *CAMPS)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "c1 covered" in r.stdout and "c3 covered" in r.stdout


def test_verifier_detects_problems(tmp_path, s3):
    _seed(tmp_path / "vol")
    assert _up(tmp_path / "vol", s3).run() == "complete"
    dl = tmp_path / "dl"
    _download(s3, _rng(), dl)
    man = json.loads((dl / "MANIFEST.json").read_text())
    md0 = next(e for e in man["files"] if e["source"] == "md")["key"]
    p = dl / md0
    p.write_bytes(p.read_bytes()[:-3] + b"xyz")
    r = _verify(dl)
    assert r.returncode == 1 and "sha256 mismatch" in r.stdout
    r = _verify(dl, "--campaign", "c9=2026-12-13T05:00:00Z/2026-12-13T08:00:00Z")
    assert r.returncode == 1 and "c9 NOT covered" in r.stdout


def test_verifier_flags_unexplained_gap(tmp_path, s3):
    _seed_calib(tmp_path / "vol")
    d = _seed_md(tmp_path / "vol")
    # remove 20 minutes of records from one part, no gap marker
    victim = sorted(d.iterdir())[4]                  # 22:00 part
    lines = gzip.decompress(victim.read_bytes()).splitlines(True)
    t0 = json.loads(lines[0])["rw"] / 1e9
    keep = [ln for ln in lines if not t0 + 600 <= json.loads(ln)["rw"] / 1e9
            < t0 + 1800 or json.loads(ln)["k"] == "gap"]
    victim.write_bytes(gzip.compress(b"".join(keep)))
    assert _up(tmp_path / "vol", s3).run() == "complete"
    dl = tmp_path / "dl"
    _download(s3, _rng(), dl)
    r = _verify(dl)
    assert r.returncode == 1 and "unexplained gap" in r.stdout
    # the same hole covered by a gap marker is explained
    keep.append(_mrec("gap", t0 + 1800, reason="reconnect",
                      start_rw=int((t0 + 590) * 1e9),
                      end_rw=int((t0 + 1810) * 1e9), xt=None))
    victim.write_bytes(gzip.compress(b"".join(keep)))
    s3.objects.clear()
    assert _up(tmp_path / "vol", s3).run() == "complete"
    dl2 = tmp_path / "dl2"
    _download(s3, _rng(), dl2)
    r = _verify(dl2)
    assert r.returncode == 0, r.stdout


# ------------------------------------------- exact Campaign 8 window (c8)
C8 = '{"start":"2026-12-14T05:00:00Z","end":"2026-12-14T08:00:00Z","sources":["calib"]}'
C8_S = dt.datetime(2026, 12, 14, 5, tzinfo=U.UTC)
C8_E = dt.datetime(2026, 12, 14, 8, tzinfo=U.UTC)


def test_c8_exact_window_accepted():
    assert U.EXACT_WINDOWS == ((C8_S, C8_E, ("calib",)),)
    r = U.parse_flag(C8)
    assert (r["start"], r["end"], r["sources"]) == (C8_S, C8_E, ["calib"])
    assert U.prefix_for(r).startswith(U.KEY_ROOT + "/")
    U.check_closed(r, C8_E + dt.timedelta(seconds=U.SETTLE_S))
    with pytest.raises(U.Refused, match="range_not_closed"):
        U.check_closed(r, C8_E + dt.timedelta(seconds=U.SETTLE_S - 1))


@pytest.mark.parametrize("raw", [
    "2026-12-14T05:00:00Z/2026-12-14T08:00:00Z",          # default sources = calib + md
    C8.replace('["calib"]', '["calib","md"]'),
    C8.replace('["calib"]', '["md"]'),
    C8.replace("T05", "T04"), C8.replace("T05", "T06"),
    C8.replace("T08", "T07"), C8.replace("T08", "T09"),
    C8.replace("12-14T05", "12-13T05"),
    C8.replace("12-14T05", "12-15T05").replace("12-14T08", "12-15T08"),
    C8.replace("12-14", "12-20"),
    '{"start":"2026-12-12T20:00:00Z","end":"2026-12-12T23:00:00Z","sources":["calib"]}',
])
def test_c8_other_new_windows_and_sources_still_refused(raw, capsys):
    with pytest.raises(U.Refused, match="does_not_cover_required_start"):
        U.parse_flag(raw)
    env = {U.FLAG_ENV: raw, **{v: "x" for v in U.S3_ENV.values()}}
    env[U.S3_ENV["endpoint"]] = "https://t3.storageapi.dev"
    assert U.install(env=env) is None
    assert '"event": "refused"' in capsys.readouterr().out


def test_c8_open_hour_and_missing_bucket_refused_without_thread(capsys):
    env = {U.FLAG_ENV: C8}
    assert U.install(env=env) is None                      # no bucket variables
    assert "missing_s3_vars" in capsys.readouterr().out
    assert U.install(env={}) is None and capsys.readouterr().out == ""   # off path: silent no-op


def test_c8_uploads_only_calib_rows_inside_window_and_leaves_sources_untouched(tmp_path, s3):
    _seed_calib(tmp_path, start=C8_S, hours=3, per_hour=4)      # files 04Z..08Z
    _seed_md(tmp_path, start=C8_S - dt.timedelta(hours=1), hours=5)
    cdir = tmp_path / U.CALIB_SUBDIR
    with open(cdir / U.calib_filename(C8_S - dt.timedelta(hours=1)), "ab") as f:
        f.write(_crow("trade", C8_S.timestamp() + 0.25))        # late row in the 04Z file, received 05Z
    before = _tree(tmp_path)
    rng = U.parse_flag(C8)
    now = lambda: C8_E + dt.timedelta(hours=1)
    assert _up(tmp_path, s3, rng=rng, now=now).run() == "complete"
    assert _tree(tmp_path) == before                           # no write, delete or touch on the volume
    pre = _pre(rng)
    assert pre == "recorder-export/20261214T0500Z_20261214T0800Z"
    keys = sorted(s3.objects)
    assert all(k.startswith(pre + "/") for k in keys) and not any("/md/" in k for k in keys)
    data = [k for k in keys if k.endswith(".jsonl")]
    assert [k.rsplit("/", 1)[1] for k in data] == [U.calib_filename(C8_S + dt.timedelta(hours=h))
                                                    for h in (-1, 0, 1, 2)]
    lo, hi, n = C8_S.timestamp(), C8_E.timestamp(), 0
    for k in data:
        body = s3.objects[k][0]
        for line in body.splitlines():
            assert lo <= json.loads(line)["recv_t"] < hi
            n += 1
    assert n == 1 + 3 * 4 * 3                                   # the late 04Z row plus three full hours
    man = _manifest(s3, rng)
    assert f"{pre}/COMPLETE.json" in s3.objects
    ents = [e for e in man["files"] if e["key"].endswith(".jsonl")]
    assert len(ents) == 4
    for e in ents:
        assert hashlib.sha256(s3.objects[pre + "/" + e["key"]][0]).hexdigest() == e["sha256"]
    puts = len(s3.data_puts())
    assert _up(tmp_path, s3, rng=rng, now=now).run() == "complete"
    assert len(s3.data_puts()) == puts                          # idempotent: nothing uploaded again
    with pytest.raises(U.Refused, match="range_not_closed"):
        _up(tmp_path, FakeNone, rng=rng, now=lambda: C8_E).run()


class FakeNone:                                                # an open hour must contact nothing
    port = 1


def test_c8_original_window_rules_unchanged():
    r = U.parse_flag("2026-12-12T19:00:00Z/2026-12-13T06:00:00Z")
    assert r["sources"] == ["calib", "md"]
    with pytest.raises(U.Refused, match="span_too_long"):
        U.parse_flag("2026-12-12T19:00:00Z/2026-12-14T20:00:00Z")
    with pytest.raises(U.Refused, match="start_too_early"):
        U.parse_flag("2026-12-09T19:00:00Z/2026-12-10T19:00:00Z")
