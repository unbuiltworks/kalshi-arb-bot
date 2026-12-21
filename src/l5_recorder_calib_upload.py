"""One-shot export upload of COMPLETED recorder hours to an S3 bucket. OFF.

Off unless L5_RECORDER_EXPORT_UPLOAD is set. Unset or empty: install()
returns None, starts no thread and opens no file or socket, so the recorder
behaves exactly as at 0e7513b92.

  L5_RECORDER_EXPORT_UPLOAD = "2026-12-12T19:00:00Z/2026-12-13T06:00:00Z"
                         or   {"start": ..., "end": ...,
                               "sources": ["calib", "md"]}   (default both)

Window rules (anything else is refused and logged, nothing is read):
  * start and end are whole UTC hours, end > start, end - start <= MAX_SPAN;
  * start <= REQUIRED_START (2026-12-12T19Z, campaign 1) and
    start >= EARLIEST_START;
  * or, instead of the start rule, exactly one of EXACT_WINDOWS (Campaign 8:
    2026-12-14T05Z/08Z) given as JSON with "sources": ["calib"] and nothing
    else. No other start after REQUIRED_START is accepted;
  * only completed hours: at run time end + SETTLE_S <= now (the hour that
    is still being recorded is never exported).

Bucket (recorder-only variables; values are never logged):
  L5_UPLOAD_S3_ENDPOINT, L5_UPLOAD_S3_BUCKET, L5_UPLOAD_S3_ACCESS_KEY_ID,
  L5_UPLOAD_S3_SECRET_ACCESS_KEY, L5_UPLOAD_S3_REGION (default "auto"),
  L5_UPLOAD_S3_URL_STYLE ("virtual" default, or "path")

Sources (READ-ONLY: opened O_RDONLY|O_NOFOLLOW, realpath-checked to sit
inside their directory, read only up to the size seen at open, never
written, moved, renamed or deleted; nothing is written to the volume):
  calib  <PMUS_WS_ROOT>/calib/<calib_filename(hour)> for the hour before
         start through end-1h. Object = every row (all kinds) whose recv_t
         is in [start, end), unmodified, NDJSON.
  md     <PMUS_MD_ROOT or PMUS_WS_ROOT/md>/md_*.jsonl.gz parts whose span can
         touch the window. Object = every record (book with full captured
         depth, trade with px/qty/side/xt, gap, resnap, session) whose rw is
         in [start, end), unmodified lines, re-gzipped deterministically.

Per object, in one daemon thread that takes none of the recorder's locks:
  pass A: paced raw read -> source sha256 + bytes; HEAD the object: if its
          metadata says the same window and source sha256 and the stats
          sidecar exists, skip (idempotent restart);
  pass B: paced read again, filter, multipart upload (8 MiB parts in memory
          only), per-hour stats; abort unless the source sha256 equals pass
          A; HEAD-verify size + sha256 metadata; then PUT <key>.stats.json.
Then MANIFEST.json (per object: key, bytes, sha256, records, source file,
source sha256, per-hour record counts by kind, first/last exchange and
receive timestamps, gap/resnap markers) and COMPLETE.json. Network errors
are retried with exponential backoff; then the mode fails closed (logs and
stops). Recording is never touched. One audit line per step:
L5_RECORDER_UPLOAD {...}.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import http.client
import json
import os
import re
import shutil
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Tuple

from src import pmus_btc5m_calib_capture as calib

FLAG_ENV = "L5_RECORDER_EXPORT_UPLOAD"
S3_ENV = {"endpoint": "L5_UPLOAD_S3_ENDPOINT", "bucket": "L5_UPLOAD_S3_BUCKET",
          "access_key": "L5_UPLOAD_S3_ACCESS_KEY_ID",
          "secret_key": "L5_UPLOAD_S3_SECRET_ACCESS_KEY",
          "region": "L5_UPLOAD_S3_REGION", "url_style": "L5_UPLOAD_S3_URL_STYLE"}
MD_ROOT_ENV = "PMUS_MD_ROOT"
UTC = dt.timezone.utc
REQUIRED_START = dt.datetime(2026, 12, 12, 19, tzinfo=UTC)   # campaign 1
EARLIEST_START = dt.datetime(2026, 12, 10, 0, tzinfo=UTC)
#: (start, end, sources) accepted as given, in addition to the rule above.
#: Campaign 8 (2026-12-14 05:25Z-07:25Z): calib only, three hours.
EXACT_WINDOWS = ((dt.datetime(2026, 12, 14, 5, tzinfo=UTC),
                  dt.datetime(2026, 12, 14, 8, tzinfo=UTC), ("calib",)),)
MAX_SPAN = dt.timedelta(hours=48)
SETTLE_S = 120.0            # md writer drains its queue well within this
SOURCES = ("calib", "md")
MD_PART_RE = re.compile(r"^md_(\d{8}T\d{6})_\d+_\d{5}\.jsonl\.gz$")
FREE_MARGIN = 1024 ** 3                 # above the calib min_free floor
FREE_WAIT_S = 300.0
FREE_WAIT_TRIES = 24                    # ~2 h of waiting, then fail closed
PART_BYTES = 8 * 1024 * 1024            # S3 minimum is 5 MiB (last excepted)
RATE_BYTES_S = 2 * 1024 * 1024          # paced source reads (hash pass)
MD_RATE_BYTES_S = 1024 * 1024           # md filter pass: ~10x inflated by
#                                         gunzip + per-line parse, so slower
CHUNK_BYTES = 64 * 1024
RETRIES = 5
BACKOFF_S = 2.0
BACKOFF_MAX_S = 60.0
HTTP_TIMEOUT_S = 60.0
KEY_ROOT = "recorder-export"
#: Must match pmus_btc5m_calib_capture.Sink at 0e7513b92 (that module is
#: deliberately left unchanged): <root>/calib/btc5m_YYYYMMDD_HH.jsonl
CALIB_SUBDIR = "calib"


def calib_filename(hour: dt.datetime) -> str:
    return f"btc5m_{hour:%Y%m%d_%H}.jsonl"


class UploadError(Exception):
    pass


class Refused(UploadError):
    pass


def audit(event: str, **kw: Any) -> None:
    print("L5_RECORDER_UPLOAD " + json.dumps({"event": event, **kw},
                                             sort_keys=True, default=str),
          flush=True)


# ------------------------------------------------------------------ config
def _parse_ts(raw: Any, name: str) -> dt.datetime:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 40:
        raise Refused(f"bad_{name}")
    s = raw.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        raise Refused(f"bad_{name}") from None
    if t.tzinfo is None or t.utcoffset() != dt.timedelta(0):
        raise Refused(f"{name}_not_utc")
    t = t.astimezone(UTC)
    if (t.minute, t.second, t.microsecond) != (0, 0, 0):
        raise Refused(f"{name}_not_whole_hour")
    return t


def parse_flag(raw: str) -> Dict[str, Any]:
    """Window + sources from the flag. Raises Refused on anything odd.
    (The completed-hours rule needs the clock: see check_closed.)"""
    raw = (raw or "").strip()
    sources: Any = list(SOURCES)
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except ValueError:
            raise Refused("bad_flag_json") from None
        if not isinstance(obj, dict) or set(obj) - {"start", "end",
                                                     "sources"}:
            raise Refused("bad_flag_keys")
        s, e = obj.get("start"), obj.get("end")
        sources = obj.get("sources", sources)
    else:
        parts = raw.split("/")
        if len(parts) != 2:
            raise Refused("bad_flag_range")
        s, e = parts
    if (not isinstance(sources, list) or not sources
            or any(x not in SOURCES for x in sources)
            or len(set(sources)) != len(sources)):
        raise Refused("bad_sources")
    start, end = _parse_ts(s, "start"), _parse_ts(e, "end")
    if end <= start:
        raise Refused("empty_range")
    if end - start > MAX_SPAN:
        raise Refused("span_too_long")
    if (start, end, tuple(sources)) in EXACT_WINDOWS:
        return {"start": start, "end": end, "sources": list(sources)}
    if start > REQUIRED_START:
        raise Refused("does_not_cover_required_start")
    if start < EARLIEST_START:
        raise Refused("start_too_early")
    if end <= REQUIRED_START:
        raise Refused("does_not_cover_required_start")
    return {"start": start, "end": end,
            "sources": [x for x in SOURCES if x in sources]}


def last_closed_hour(now: dt.datetime) -> dt.datetime:
    return (now - dt.timedelta(seconds=SETTLE_S)).replace(
        minute=0, second=0, microsecond=0)


def check_closed(rng: Mapping[str, Any], now: dt.datetime) -> None:
    if rng["end"] > last_closed_hour(now):
        raise Refused("range_not_closed")


def s3_config(env: Mapping[str, str] = os.environ) -> Dict[str, str]:
    cfg = {k: str(env.get(v) or "").strip() for k, v in S3_ENV.items()}
    cfg["region"] = cfg["region"] or "auto"
    cfg["url_style"] = (cfg["url_style"] or "virtual").lower()
    missing = [S3_ENV[k] for k in ("endpoint", "bucket", "access_key",
                                   "secret_key") if not cfg[k]]
    if missing:
        raise Refused("missing_s3_vars:" + ",".join(missing))
    u = urllib.parse.urlsplit(cfg["endpoint"])
    if u.scheme not in ("https", "http") or not u.hostname or u.path not in (
            "", "/") or u.query or u.username:
        raise Refused("bad_endpoint")
    if cfg["url_style"] not in ("virtual", "path"):
        raise Refused("bad_url_style")
    return cfg


# ------------------------------------------------------------------ SigV4
def _q(s: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(s, safe=safe)


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sign(method: str, host: str, path: str, query: Mapping[str, str],
         headers: Mapping[str, str], payload_sha: str, access_key: str,
         secret_key: str, region: str, now: dt.datetime) -> Dict[str, str]:
    """AWS Signature V4 for S3. Returns the headers to send."""
    amz = now.strftime("%Y%m%dT%H%M%SZ")
    day = amz[:8]
    h = {k.lower(): str(v).strip() for k, v in headers.items()}
    h.update({"host": host, "x-amz-date": amz,
              "x-amz-content-sha256": payload_sha})
    names = sorted(h)
    creq = "\n".join([
        method, _q(path, "/-_.~"),
        "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(query.items())),
        "".join(f"{n}:{h[n]}\n" for n in names), ";".join(names),
        payload_sha])
    scope = f"{day}/{region}/s3/aws4_request"
    sts = "\n".join(["AWS4-HMAC-SHA256", amz, scope,
                     hashlib.sha256(creq.encode()).hexdigest()])
    k = _hmac(("AWS4" + secret_key).encode(), day)
    for part in (region, "s3", "aws4_request"):
        k = _hmac(k, part)
    sig = hmac.new(k, sts.encode(), hashlib.sha256).hexdigest()
    h["authorization"] = (f"AWS4-HMAC-SHA256 Credential={access_key}/{scope},"
                          f" SignedHeaders={';'.join(names)}, Signature={sig}")
    return h


class S3:
    """Minimal S3 client: HEAD, PUT, multipart. Never logs credentials;
    errors carry only the operation and HTTP status or exception type."""

    def __init__(self, cfg: Mapping[str, str],
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], dt.datetime] =
                 lambda: dt.datetime.now(UTC)) -> None:
        self.cfg = dict(cfg)
        u = urllib.parse.urlsplit(cfg["endpoint"])
        self.https = u.scheme == "https"
        self.port = u.port
        if cfg["url_style"] == "virtual":
            self.host = f"{cfg['bucket']}.{u.hostname}"
            self.prefix = ""
        else:
            self.host = u.hostname
            self.prefix = "/" + cfg["bucket"]
        self.sleep, self.clock = sleep, clock
        self.requests = 0

    def _once(self, method: str, key: str, query: Mapping[str, str],
              body: bytes, headers: Mapping[str, str]
              ) -> Tuple[int, Dict[str, str], bytes]:
        path = self.prefix + "/" + key
        hosthdr = self.host + (f":{self.port}" if self.port else "")
        h = sign(method, hosthdr, path, query, headers,
                 hashlib.sha256(body).hexdigest(), self.cfg["access_key"],
                 self.cfg["secret_key"], self.cfg["region"], self.clock())
        cls = (http.client.HTTPSConnection if self.https
               else http.client.HTTPConnection)
        conn = cls(self.host, self.port, timeout=HTTP_TIMEOUT_S)
        try:
            url = _q(path, "/-_.~")
            if query:
                url += "?" + "&".join(
                    f"{_q(k)}={_q(v)}" if v != "" else _q(k)
                    for k, v in sorted(query.items()))
            h["content-length"] = str(len(body))
            self.requests += 1
            conn.request(method, url, body=body if body else None, headers=h)
            r = conn.getresponse()
            data = r.read()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, data
        finally:
            conn.close()

    def call(self, op: str, method: str, key: str,
             query: Optional[Mapping[str, str]] = None, body: bytes = b"",
             headers: Optional[Mapping[str, str]] = None,
             ok: Tuple[int, ...] = (200,)
             ) -> Tuple[int, Dict[str, str], bytes]:
        """Retry 5xx/429/network errors with exponential backoff; 4xx other
        than 404-on-HEAD is final. Raises UploadError (sanitized)."""
        why = ""
        for attempt in range(RETRIES):
            try:
                st, hd, data = self._once(method, key, dict(query or {}),
                                          body, dict(headers or {}))
                if st in ok:
                    return st, hd, data
                why = f"http_{st}"
                if st < 500 and st != 429:
                    raise UploadError(f"{op}:{why}")
            except (OSError, http.client.HTTPException, socket.timeout) as e:
                why = type(e).__name__
            delay = min(BACKOFF_MAX_S, BACKOFF_S * (2 ** attempt))
            audit("retry", op=op, attempt=attempt + 1, why=why,
                  backoff_s=delay)
            self.sleep(delay)
        raise UploadError(f"{op}:{why}:gave_up")

    def head(self, key: str) -> Optional[Dict[str, str]]:
        st, hd, _ = self.call("head", "HEAD", key, ok=(200, 404))
        return None if st == 404 else hd

    def get(self, key: str) -> Optional[bytes]:
        st, _, data = self.call("get", "GET", key, ok=(200, 404))
        return None if st == 404 else data

    def put(self, key: str, body: bytes, meta: Mapping[str, str],
            ctype: str = "application/json") -> None:
        hdr = {"content-type": ctype}
        hdr.update({f"x-amz-meta-{k}": v for k, v in meta.items()})
        self.call("put", "PUT", key, body=body, headers=hdr)

    def mp_create(self, key: str, meta: Mapping[str, str],
                  ctype: str = "application/x-ndjson") -> str:
        hdr = {"content-type": ctype}
        hdr.update({f"x-amz-meta-{k}": v for k, v in meta.items()})
        _, _, data = self.call("mp_create", "POST", key, {"uploads": ""},
                               headers=hdr)
        uid = _xml_find(data, "UploadId")
        if not uid:
            raise UploadError("mp_create:no_upload_id")
        return uid

    def mp_part(self, key: str, uid: str, n: int, body: bytes) -> str:
        _, hd, _ = self.call("mp_part", "PUT", key,
                             {"partNumber": str(n), "uploadId": uid},
                             body=body)
        etag = hd.get("etag")
        if not etag:
            raise UploadError("mp_part:no_etag")
        return etag

    def mp_complete(self, key: str, uid: str,
                    etags: List[Tuple[int, str]]) -> None:
        body = ("<CompleteMultipartUpload>" + "".join(
            f"<Part><PartNumber>{n}</PartNumber><ETag>{e}</ETag></Part>"
            for n, e in etags) + "</CompleteMultipartUpload>").encode()
        _, _, data = self.call("mp_complete", "POST", key, {"uploadId": uid},
                               body=body, headers={
                                   "content-type": "application/xml"})
        if b"<Error>" in data:                 # S3 may 200 with an error body
            raise UploadError("mp_complete:error_body")

    def mp_abort(self, key: str, uid: str) -> None:
        try:
            self.call("mp_abort", "DELETE", key, {"uploadId": uid},
                      ok=(200, 204, 404))
        except UploadError:
            pass


def _xml_find(data: bytes, tag: str) -> Optional[str]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    for el in root.iter():
        if el.tag.split("}")[-1] == tag:
            return el.text
    return None


# ------------------------------------------------------------------ sources
def _low_priority_io() -> None:
    """Best effort: idle I/O class for THIS thread (Linux ioprio_set)."""
    try:
        import ctypes
        import platform
        nr = {"x86_64": 251, "aarch64": 30}.get(platform.machine())
        if nr is None:
            return
        libc = ctypes.CDLL(None, use_errno=True)
        libc.syscall(nr, 1, 0, 3 << 13)     # IOPRIO_WHO_PROCESS, self, IDLE
    except Exception:                                   # noqa: BLE001
        pass


def _inside(base: Path, name: str) -> Optional[Path]:
    real = Path(os.path.realpath(base / name))
    if real.parent == base and real.name == name and real.is_file() \
            and not os.path.islink(base / name):
        return real
    return None


def calib_files(ws_root: Path, start: dt.datetime,
                end: dt.datetime) -> List[Path]:
    """calib_filename() of each UTC hour from the hour before `start`
    (rows written near the boundary) to end-1h; whitelisted names only."""
    base = Path(os.path.realpath(Path(ws_root) / CALIB_SUBDIR))
    h = start - dt.timedelta(hours=1)
    out: List[Path] = []
    while h < end:
        p = _inside(base, calib_filename(h))
        if p is not None:
            out.append(p)
        h += dt.timedelta(hours=1)
    return out


def _md_open_ts(name: str) -> Optional[dt.datetime]:
    m = MD_PART_RE.match(name)
    if not m:
        return None
    return dt.datetime.strptime(m.group(1), "%Y%m%dT%H%M%S").replace(
        tzinfo=UTC)


def md_files(md_root: Path, start: dt.datetime,
             end: dt.datetime) -> List[Path]:
    """md parts that can hold records in [start, end): opened before `end`
    and not followed by a part opened at or before `start`."""
    base = Path(os.path.realpath(md_root))
    try:
        names = sorted(n for n in os.listdir(base) if _md_open_ts(n))
    except OSError:
        return []
    out: List[Path] = []
    for i, n in enumerate(names):
        t0 = _md_open_ts(n)
        nxt = _md_open_ts(names[i + 1]) if i + 1 < len(names) else None
        if t0 >= end or (nxt is not None and nxt <= start):
            continue
        p = _inside(base, n)
        if p is not None:
            out.append(p)
    return out


def _hour(t: float) -> str:
    return dt.datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%HZ")


class Stats:
    """Per-hour counts, first/last receive and exchange times, markers."""
    MAX_MARKERS = 500

    def __init__(self) -> None:
        self.hours: Dict[str, Dict[str, Any]] = {}
        self.records = 0

    def add(self, recv_s: float, kind: str, xt_s: Optional[float],
            marker: Optional[dict] = None) -> None:
        self.records += 1
        h = self.hours.get(_hour(recv_s))
        if h is None:
            h = self.hours[_hour(recv_s)] = {
                "records": 0, "kinds": {}, "first_recv": recv_s,
                "last_recv": recv_s, "first_xt": None, "last_xt": None,
                "gaps": [], "resnaps": 0, "sessions": 0}
        h["records"] += 1
        h["kinds"][kind] = h["kinds"].get(kind, 0) + 1
        h["first_recv"] = min(h["first_recv"], recv_s)
        h["last_recv"] = max(h["last_recv"], recv_s)
        if xt_s is not None:
            h["first_xt"] = xt_s if h["first_xt"] is None else min(
                h["first_xt"], xt_s)
            h["last_xt"] = xt_s if h["last_xt"] is None else max(
                h["last_xt"], xt_s)
        if kind == "resnap":
            h["resnaps"] += 1
        elif kind == "session":
            h["sessions"] += 1
        elif kind == "gap" and marker is not None:
            if len(h["gaps"]) < self.MAX_MARKERS:
                h["gaps"].append(marker)
            else:
                h["gaps_truncated"] = h.get("gaps_truncated", 0) + 1

    def as_dict(self) -> Dict[str, Any]:
        return {k: self.hours[k] for k in sorted(self.hours)}


_RW = re.compile(rb'"rw":(\d+)')
_K = re.compile(rb'"k":"([a-z_]+)"')
_XT = re.compile(rb'"xt":(\d+|null)')


def _calib_line(line: bytes, lo: float, hi: float, st: Stats) -> bool:
    try:
        r = json.loads(line)
    except ValueError:
        return False
    if not isinstance(r, dict):
        return False
    t = r.get("recv_t")
    if not isinstance(t, (int, float)) or isinstance(t, bool) \
            or not lo <= t < hi:
        return False
    xt = r.get("event_time")
    xs: Optional[float] = None
    if isinstance(xt, (int, float)) and not isinstance(xt, bool):
        xs = float(xt) / (1000.0 if xt > 1e11 else 1.0)
    st.add(float(t), str(r.get("kind")), xs)
    return True


def _md_line(line: bytes, lo: float, hi: float, st: Stats) -> bool:
    m = _RW.search(line)
    if not m:
        return False
    rw = int(m.group(1)) / 1e9
    if not lo <= rw < hi:
        return False
    km = _K.search(line)
    kind = km.group(1).decode() if km else "?"
    xm = _XT.search(line)
    xs = int(xm.group(1)) / 1e9 if xm and xm.group(1) != b"null" else None
    marker = None
    if kind == "gap":
        try:
            r = json.loads(line)
            marker = {"m": r.get("m"), "reason": r.get("reason"),
                      "start_rw": r.get("start_rw"),
                      "end_rw": r.get("end_rw"), "n": r.get("n")}
        except ValueError:
            marker = {"reason": "unparsed"}
    st.add(rw, kind, xs, marker)
    return True


def read_source(path: Path, rate: float,
                on_raw: Callable[[bytes], None],
                sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.monotonic,
                limit: Optional[int] = None) -> int:
    """Paced O_RDONLY read up to the size at open (or `limit`). Returns the
    bytes read. Never writes, never holds a lock the recorder uses."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_CLOEXEC", 0))
    try:
        size = os.fstat(fd).st_size
        if limit is not None:
            size = min(size, limit)
        pos, t0 = 0, clock()
        while pos < size:
            buf = os.read(fd, min(CHUNK_BYTES, size - pos))
            if not buf:
                break
            pos += len(buf)
            on_raw(buf)
            try:
                os.posix_fadvise(fd, 0, pos, os.POSIX_FADV_DONTNEED)
            except (AttributeError, OSError):
                pass
            ahead = pos / rate - (clock() - t0)
            sleep(ahead if ahead > 0 else 0)      # always yield the GIL
        return pos
    finally:
        os.close(fd)


class Filter:
    """Raw source bytes in -> filtered object bytes out (to `emit`)."""

    def __init__(self, source: str, lo: float, hi: float,
                 emit: Callable[[bytes], None]) -> None:
        self.source, self.lo, self.hi, self.emit = source, lo, hi, emit
        self.stats = Stats()
        self.tail = b""
        self.decode_error: Optional[str] = None
        self.gz_tail_truncated = False
        self._dec = zlib.decompressobj(31) if source == "md" else None
        self._enc = zlib.compressobj(6, zlib.DEFLATED, 31) \
            if source == "md" else None
        self._line = _md_line if source == "md" else _calib_line

    def _lines(self, data: bytes) -> None:
        lines = (self.tail + data).split(b"\n")
        self.tail = lines.pop()
        keep = [ln + b"\n" for ln in lines
                if ln and self._line(ln, self.lo, self.hi, self.stats)]
        if keep:
            out = b"".join(keep)
            self.emit(self._enc.compress(out) if self._enc else out)

    def feed(self, raw: bytes) -> None:
        if self._dec is None:
            self._lines(raw)
            return
        if self.decode_error:
            return
        data = raw
        try:
            while data:
                self._lines(self._dec.decompress(data))
                if self._dec.eof:                  # next gzip member
                    data = self._dec.unused_data
                    self._dec = zlib.decompressobj(31)
                else:
                    data = b""
        except zlib.error as e:
            self.decode_error = f"zlib:{str(e)[:60]}"

    def finish(self) -> None:
        # a trailing partial line (writer mid-append) is never exported
        if self._dec is not None and not self._dec.eof and \
                not self.decode_error:
            self.gz_tail_truncated = True          # open/unflushed part
        if self._enc is not None:
            self.emit(self._enc.flush())


# ------------------------------------------------------------------ upload
def free_ok(root: Path, min_free: int) -> Tuple[bool, Optional[int]]:
    d = Path(root) / CALIB_SUBDIR
    try:
        free = shutil.disk_usage(d if d.exists() else root).free
    except OSError:
        return False, None
    return free >= min_free + FREE_MARGIN, free


def prefix_for(rng: Mapping[str, Any]) -> str:
    return (f"{KEY_ROOT}/{rng['start']:%Y%m%dT%H%MZ}_"
            f"{rng['end']:%Y%m%dT%H%MZ}")


def _merge_hours(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Dict[str, Any]] = {}
    for e in entries:
        for hr, h in e["hours"].items():
            o = out.setdefault(e["source"], {}).setdefault(hr, {
                "records": 0, "kinds": {}, "first_recv": None,
                "last_recv": None, "first_xt": None, "last_xt": None,
                "gaps": 0, "resnaps": 0, "objects": []})
            o["records"] += h["records"]
            for k, n in h["kinds"].items():
                o["kinds"][k] = o["kinds"].get(k, 0) + n
            for f, fn in (("first_recv", min), ("last_recv", max),
                          ("first_xt", min), ("last_xt", max)):
                vals = [v for v in (o[f], h[f]) if v is not None]
                o[f] = fn(vals) if vals else None
            o["gaps"] += len(h["gaps"]) + h.get("gaps_truncated", 0)
            o["resnaps"] += h["resnaps"]
            o["objects"].append(e["key"])
    return {s: {k: v[k] for k in sorted(v)} for s, v in out.items()}


class Uploader:
    def __init__(self, root: Path, rng: Mapping[str, Any], s3: S3,
                 min_free: int, md_root: Optional[Path] = None,
                 rate: Optional[float] = None,
                 now: Callable[[], dt.datetime] =
                 lambda: dt.datetime.now(UTC),
                 sleep: Callable[[float], None] = time.sleep,
                 free_fn: Optional[Callable[[], Tuple[bool, Optional[int]]]]
                 = None) -> None:
        self.root, self.rng, self.s3 = Path(root), dict(rng), s3
        self.md_root = Path(md_root) if md_root else self.root / "md"
        self.min_free, self.now, self.sleep = min_free, now, sleep
        self.rate = float(rate or RATE_BYTES_S)
        self.md_rate = float(rate or MD_RATE_BYTES_S)
        self.free_fn = free_fn or (lambda: free_ok(self.root, self.min_free))
        self.prefix = prefix_for(rng)
        self.lo, self.hi = rng["start"].timestamp(), rng["end"].timestamp()
        self.state = "idle"

    def _wait_free(self) -> None:
        for i in range(FREE_WAIT_TRIES):
            ok, free = self.free_fn()
            if ok:
                return
            audit("refused_low_free", free_bytes=free,
                  need_bytes=self.min_free + FREE_MARGIN, attempt=i + 1)
            self.sleep(FREE_WAIT_S)
        raise Refused("low_free_space")

    def _source_hash(self, path: Path) -> Tuple[int, str]:
        h = hashlib.sha256()
        n = read_source(path, self.rate, h.update, sleep=self.sleep)
        return n, h.hexdigest()

    def _existing(self, key: str, src_bytes: int, src_sha: str
                  ) -> Optional[Dict[str, Any]]:
        """The stats sidecar of an identical earlier upload, else None."""
        hd = self.s3.head(key)
        if not hd or hd.get("x-amz-meta-source-sha256") != src_sha \
                or hd.get("x-amz-meta-source-bytes") != str(src_bytes) \
                or hd.get("x-amz-meta-window") != self.prefix:
            return None
        raw = self.s3.get(key + ".stats.json")
        try:
            ent = json.loads(raw) if raw else None
        except ValueError:
            return None
        if not isinstance(ent, dict) or ent.get("source_sha256") != src_sha \
                or str(ent.get("bytes")) != hd.get("content-length"):
            return None
        return ent

    def _upload(self, key: str, source: str, path: Path, src_bytes: int,
                src_sha: str) -> Dict[str, Any]:
        meta = {"window": self.prefix, "source": source,
                "source-file": path.name, "source-sha256": src_sha,
                "source-bytes": str(src_bytes)}
        ctype = "application/gzip" if source == "md" else \
            "application/x-ndjson"
        uid = self.s3.mp_create(key, meta, ctype)
        etags: List[Tuple[int, str]] = []
        buf = bytearray()
        obj, src = hashlib.sha256(), hashlib.sha256()
        size = 0

        def send(body: bytes) -> None:
            n = len(etags) + 1
            etags.append((n, self.s3.mp_part(key, uid, n, body)))

        def emit(b: bytes) -> None:
            nonlocal size
            if not b:
                return
            obj.update(b)
            size += len(b)
            buf.extend(b)
            while len(buf) >= PART_BYTES:
                send(bytes(buf[:PART_BYTES]))
                del buf[:PART_BYTES]

        flt = Filter(source, self.lo, self.hi, emit)

        def on_raw(b: bytes) -> None:
            src.update(b)
            flt.feed(b)

        try:
            rate = min(self.rate, self.md_rate) if source == "md" \
                else self.rate
            n = read_source(path, rate, on_raw, sleep=self.sleep,
                            limit=src_bytes)
            flt.finish()
            if (n, src.hexdigest()) != (src_bytes, src_sha):
                raise UploadError("source_changed")
            if buf or not etags:
                send(bytes(buf))
            # sha256 of the object is known only now: S3 metadata is fixed
            # at create, so the stats sidecar + HEAD check carry it.
            self.s3.mp_complete(key, uid, etags)
        except BaseException:
            self.s3.mp_abort(key, uid)
            raise
        hd = self.s3.head(key)
        if not hd or hd.get("content-length") != str(size):
            raise UploadError("verify_failed")
        ent = {"key": key[len(self.prefix) + 1:], "source": source,
               "source_file": path.name, "source_bytes": src_bytes,
               "source_sha256": src_sha, "bytes": size,
               "sha256": obj.hexdigest(), "records": flt.stats.records,
               "encoding": "gzip" if source == "md" else "identity",
               "decode_error": flt.decode_error,
               "gz_tail_truncated": flt.gz_tail_truncated,
               "hours": flt.stats.as_dict()}
        body = json.dumps(ent, sort_keys=True).encode()
        self.s3.put(key + ".stats.json", body,
                    {"sha256": hashlib.sha256(body).hexdigest()})
        return ent

    def _files(self) -> List[Tuple[str, Path]]:
        out: List[Tuple[str, Path]] = []
        if "calib" in self.rng["sources"]:
            out += [("calib", p) for p in calib_files(
                self.root, self.rng["start"], self.rng["end"])]
        if "md" in self.rng["sources"]:
            out += [("md", p) for p in md_files(
                self.md_root, self.rng["start"], self.rng["end"])]
        return out

    def run(self) -> str:
        """Upload once. Returns 'complete'; raises on refusal/failure."""
        check_closed(self.rng, self.now())
        marker = f"{self.prefix}/COMPLETE.json"
        if self.s3.head(marker) is not None:
            self.state = "complete"
            audit("complete", prefix=self.prefix, already=True)
            return "complete"
        self._wait_free()
        files = self._files()
        audit("start", prefix=self.prefix, files=len(files),
              sources=self.rng["sources"],
              start=self.rng["start"].isoformat(),
              end=self.rng["end"].isoformat())
        _low_priority_io()
        entries: List[Dict[str, Any]] = []
        for source, path in files:
            self._wait_free()
            ext = "jsonl.gz" if source == "md" else "jsonl"
            key = f"{self.prefix}/{source}/{path.name.split('.')[0]}.{ext}"
            t0 = time.monotonic()
            ent = None
            for attempt in (1, 2, 3):
                src_bytes, src_sha = self._source_hash(path)
                ent = self._existing(key, src_bytes, src_sha)
                if ent is not None:
                    skipped = True
                    break
                skipped = False
                try:
                    ent = self._upload(key, source, path, src_bytes, src_sha)
                    break
                except UploadError as e:
                    if attempt == 3 or "source_changed" not in str(e):
                        raise
                    audit("retry_object", key=key, why=str(e))
            entries.append(ent)
            audit("object", key=key, bytes=ent["bytes"],
                  records=ent["records"], sha256=ent["sha256"],
                  skipped_existing=skipped,
                  decode_error=ent.get("decode_error"),
                  duration_s=round(time.monotonic() - t0, 3))
        hours = []
        h = self.rng["start"]
        while h < self.rng["end"]:
            hours.append(h.strftime("%Y-%m-%dT%HZ"))
            h += dt.timedelta(hours=1)
        manifest = {"schema": 2, "start": self.rng["start"].isoformat(),
                    "end": self.rng["end"].isoformat(),
                    "sources": self.rng["sources"], "hours": hours,
                    "row_filter": {"calib": "start <= recv_t < end, all "
                                            "kinds, lines unmodified",
                                   "md": "start <= rw/1e9 < end, all kinds, "
                                         "lines unmodified, gzip"},
                    "label": "PRIVATE recorder data; never commit or "
                             "publish", "files": entries,
                    "by_hour": _merge_hours(entries),
                    "total_bytes": sum(e["bytes"] for e in entries),
                    "total_records": sum(e["records"] for e in entries)}
        body = json.dumps(manifest, indent=1, sort_keys=True).encode()
        msha = hashlib.sha256(body).hexdigest()
        self.s3.put(f"{self.prefix}/MANIFEST.json", body, {"sha256": msha})
        hd = self.s3.head(f"{self.prefix}/MANIFEST.json")
        if not hd or hd.get("content-length") != str(len(body)):
            raise UploadError("manifest_verify_failed")
        done = json.dumps({"manifest_sha256": msha,
                           "objects": len(entries)}).encode()
        self.s3.put(marker, done, {"manifest-sha256": msha})
        self.state = "complete"
        audit("complete", prefix=self.prefix, objects=len(entries),
              total_bytes=manifest["total_bytes"],
              total_records=manifest["total_records"], manifest_sha256=msha)
        return "complete"


def run_guarded(up: Uploader) -> str:
    """Never raises: refusal/failure is logged and the mode stops."""
    try:
        return up.run()
    except Refused as e:
        up.state = "refused"
        audit("refused", why=str(e))
    except UploadError as e:
        up.state = "failed"
        audit("failed", why=str(e))
    except Exception as e:                              # noqa: BLE001
        up.state = "failed"
        audit("failed", why=type(e).__name__)
    return up.state


def install(root: Optional[Path] = None,
            env: Mapping[str, str] = os.environ
            ) -> Optional[threading.Thread]:
    """Start the one-shot upload thread. No-op (None) when the flag is unset."""
    raw = str(env.get(FLAG_ENV) or "").strip()
    if not raw:
        return None
    try:
        rng = parse_flag(raw)
        cfg = s3_config(env)
        check_closed(rng, dt.datetime.now(UTC))
    except Refused as e:
        audit("refused", why=str(e))
        return None
    root = Path(root or env.get("PMUS_WS_ROOT") or "/state/pmus-ws")
    md_root = Path(env.get(MD_ROOT_ENV) or (root / "md"))
    min_free = calib._int_env(calib.MIN_FREE_ENV, calib.DEFAULT_MIN_FREE)
    up = Uploader(root, rng, S3(cfg), min_free, md_root=md_root)

    def work() -> None:
        state = run_guarded(up)
        while state == "complete":          # idle; no repeat until restart
            time.sleep(3600)
            audit("complete", prefix=up.prefix, idle=True)

    t = threading.Thread(target=work, name="l5-calib-upload", daemon=True)
    t.start()
    return t
