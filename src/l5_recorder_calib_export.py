"""Read-only historical export of the BTC5m calibration files. OFF.

Off unless L5_RECORDER_EXPORT_TOKEN is set to a non-empty value. When off,
GET /calib-export answers exactly like any unknown path (bare 404) and the
status server is the same single-threaded server as before, so recorder
behaviour is byte-identical.

  GET /calib-export?kind=depth|trades&start=<ISO UTC>&end=<ISO UTC>
                   [&market=<slug>]
  Authorization: Bearer <token>          (constant-time compare, never logged)
  Accept-Encoding: gzip                  (optional: compressed on the fly)

  200  application/x-ndjson, HTTP/1.1 chunked. The rows are the recorder's
       own JSONL lines, unmodified, whose `kind` matches (trades -> "trade")
       and whose recv_t is in [start, end). A complete response ends with
       the terminating zero chunk; a response cut by the timeout or the
       client does NOT, so curl reports a transfer error instead of silently
       accepting a partial file.
  400  bad / missing parameter, range > MAX_RANGE_S, end <= start
  401  missing or wrong token
  404  export disabled (token unset or empty)
  429  another export is running (one at a time)

Safety:
  * files are chosen ONLY by calib_filename(hour) for the UTC hours the range
    covers; no request value is ever used as a path. Every candidate is
    realpath-checked to sit inside <PMUS_WS_ROOT>/calib and to be a regular
    file, then opened O_RDONLY (no archive, temp file or copy is created).
  * reads are chunked and paced to RATE_BYTES_S of disk reads, sleep between
    chunks (releases the GIL; the WS loop and the calib writer never wait on
    the export, which takes none of their locks), a wall-clock deadline of
    TIMEOUT_S, and best-effort idle I/O priority + fadvise(DONTNEED) for the
    exporting thread.
  * one audit line per export: L5_RECORDER_EXPORT {range, market, status,
    bytes, rows, duration}. Never the token or the Authorization header.
"""
from __future__ import annotations

import datetime as dt
import hmac
import json
import os
import re
import threading
import time
import urllib.parse
import zlib
from pathlib import Path
from typing import Any, Callable, Iterator, List, Mapping, Optional, Tuple

from src import pmus_btc5m_calib_capture as calib

EXPORT_PATH = "/calib-export"
TOKEN_ENV = "L5_RECORDER_EXPORT_TOKEN"
MAX_RANGE_S = 12 * 3600
RATE_BYTES_S = 2 * 1024 * 1024
CHUNK_BYTES = 64 * 1024
TIMEOUT_S = 15 * 60.0
KINDS = {"depth": "depth", "trades": "trade"}
_MARKET_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,127}$")
_EARLIEST = dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)

_BUSY = threading.Lock()


class ExportError(Exception):
    def __init__(self, code: int, why: str) -> None:
        super().__init__(why)
        self.code, self.why = code, why


def token() -> str:
    return str(os.getenv(TOKEN_ENV) or "").strip()


def enabled() -> bool:
    return bool(token())


def authorized(header: Any) -> bool:
    """Constant-time bearer check. Empty token => never authorized."""
    tok = token()
    if not tok:
        return False
    got = str(header or "")
    if not got.startswith("Bearer "):
        return False
    return hmac.compare_digest(got[len("Bearer "):].encode(), tok.encode())


def _parse_ts(raw: Optional[str], name: str) -> dt.datetime:
    if not raw or len(raw) > 40:
        raise ExportError(400, f"bad_{name}")
    s = raw.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        raise ExportError(400, f"bad_{name}") from None
    if t.tzinfo is None or t.utcoffset() != dt.timedelta(0):
        raise ExportError(400, f"{name}_not_utc")
    return t.astimezone(dt.timezone.utc)


def parse_params(query: str, now: Optional[dt.datetime] = None) -> dict:
    """Validate the query string. Raises ExportError(400) on any doubt."""
    try:
        q = urllib.parse.parse_qs(query, keep_blank_values=True,
                                  strict_parsing=bool(query),
                                  max_num_fields=8)
    except ValueError:
        raise ExportError(400, "bad_query") from None
    allowed = {"kind", "start", "end", "market"}
    if set(q) - allowed or any(len(v) != 1 for v in q.values()):
        raise ExportError(400, "bad_query")
    kind = q.get("kind", [""])[0]
    if kind not in KINDS:
        raise ExportError(400, "bad_kind")
    start = _parse_ts(q.get("start", [None])[0], "start")
    end = _parse_ts(q.get("end", [None])[0], "end")
    if end <= start:
        raise ExportError(400, "empty_range")
    if (end - start).total_seconds() > MAX_RANGE_S:
        raise ExportError(400, "range_too_long")
    now = now or dt.datetime.now(dt.timezone.utc)
    if start < _EARLIEST or start > now + dt.timedelta(hours=1):
        raise ExportError(400, "start_out_of_bounds")
    market = q.get("market", [None])[0]
    if market is not None and not _MARKET_RE.match(market):
        raise ExportError(400, "bad_market")
    return {"kind": kind, "row_kind": KINDS[kind], "start": start,
            "end": end, "market": market}


def candidate_files(data_root: Path, start: dt.datetime,
                    end: dt.datetime) -> List[Path]:
    """Whitelisted files for the range: calib_filename() of each UTC hour
    from the hour before `start` (writes near the boundary) to `end`,
    existing, regular, and realpath-inside <root>/calib."""
    base = Path(os.path.realpath(Path(data_root) / calib.CALIB_SUBDIR))
    h = (start - dt.timedelta(hours=1)).replace(minute=0, second=0,
                                                microsecond=0)
    out: List[Path] = []
    while h < end:
        name = calib.calib_filename(h)
        real = Path(os.path.realpath(base / name))
        if real.parent == base and real.name == name and real.is_file():
            out.append(real)
        h += dt.timedelta(hours=1)
    return out


def _low_priority_io() -> None:
    """Best effort: idle I/O class for THIS thread (Linux ioprio_set)."""
    try:
        import ctypes
        import platform
        nr = {"x86_64": 251, "aarch64": 30}.get(platform.machine())
        if nr is None:
            return
        libc = ctypes.CDLL(None, use_errno=True)
        # IOPRIO_WHO_PROCESS=1 with who=0 => calling thread; class IDLE=3
        libc.syscall(nr, 1, 0, 3 << 13)
    except Exception:                                   # noqa: BLE001
        pass


def _row_ok(line: bytes, p: Mapping[str, Any], lo: float, hi: float) -> bool:
    if (b'"kind":"%s"' % p["row_kind"].encode()) not in line:
        return False
    try:
        r = json.loads(line)
    except ValueError:
        return False
    if not isinstance(r, dict) or r.get("kind") != p["row_kind"]:
        return False
    if p["market"] is not None and r.get("slug") != p["market"]:
        return False
    t = r.get("recv_t")
    return isinstance(t, (int, float)) and lo <= t < hi


def stream_rows(files: List[Path], p: Mapping[str, Any], stats: dict,
                rate: Optional[float] = None, chunk: int = CHUNK_BYTES,
                deadline: Optional[float] = None,
                clock: Callable[[], float] = time.monotonic,
                sleep: Callable[[float], None] = time.sleep,
                on_chunk: Optional[Callable[[bytes], None]] = None
                ) -> Iterator[bytes]:
    """Yield matching lines, pacing disk reads to `rate` bytes/s. Sets
    stats['complete'] True only when every file was read to its end.
    `on_chunk` (optional, used by the upload mode) sees every raw byte read,
    in order, e.g. to hash the source file in the same pass."""
    lo, hi = p["start"].timestamp(), p["end"].timestamp()
    rate = float(rate or RATE_BYTES_S)
    t0 = clock()
    stats.setdefault("bytes_read", 0)
    stats.setdefault("rows", 0)
    stats["complete"] = False
    for path in files:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_CLOEXEC", 0))
        try:
            # read only up to the size at open: the writer may be appending
            limit = os.fstat(fd).st_size
            pos, tail = 0, b""
            while pos < limit:
                if deadline is not None and clock() > deadline:
                    stats["why"] = "timeout"
                    return
                buf = os.read(fd, min(chunk, limit - pos))
                if not buf:
                    break
                pos += len(buf)
                stats["bytes_read"] += len(buf)
                if on_chunk is not None:
                    on_chunk(buf)
                try:
                    os.posix_fadvise(fd, 0, pos, os.POSIX_FADV_DONTNEED)
                except (AttributeError, OSError):
                    pass
                lines = (tail + buf).split(b"\n")
                tail = lines.pop()
                out = [ln + b"\n" for ln in lines if _row_ok(ln, p, lo, hi)]
                if out:
                    stats["rows"] += len(out)
                    yield b"".join(out)
                # pace: never ahead of `rate`; always yield the CPU/GIL
                ahead = stats["bytes_read"] / rate - (clock() - t0)
                sleep(ahead if ahead > 0 else 0)
            # a trailing partial line (writer mid-append) is not exported
        finally:
            os.close(fd)
    stats["complete"] = True


def audit(stats: Mapping[str, Any]) -> None:
    safe = {k: stats.get(k) for k in (
        "status", "why", "kind", "start", "end", "market", "files",
        "bytes_read", "bytes_sent", "rows", "gzip", "complete", "duration_s")}
    print("L5_RECORDER_EXPORT " + json.dumps(safe, sort_keys=True,
                                             default=str), flush=True)


def _bare(h: Any, code: int, headers: Tuple[Tuple[str, str], ...] = ()
          ) -> None:
    h.send_response(code)
    for k, v in headers:
        h.send_header(k, v)
    h.end_headers()


def handle(h: Any, data_root: Path, **kw: Any) -> None:
    """Serve one export on BaseHTTPRequestHandler `h`. Never raises."""
    if not enabled():
        _bare(h, 404)                         # identical to an unknown path
        return
    t0 = time.monotonic()
    stats: dict = {"status": None}
    try:
        if not authorized(h.headers.get("Authorization")):
            stats.update(status=401, why="unauthorized")
            _bare(h, 401, (("WWW-Authenticate", "Bearer"),))
            return
        try:
            p = parse_params((h.path.split("?", 1) + [""])[1])
        except ExportError as e:
            stats.update(status=e.code, why=e.why)
            body = json.dumps({"error": e.why}).encode()
            _bare(h, e.code, (("Content-Type", "application/json"),
                              ("Content-Length", str(len(body)))))
            h.wfile.write(body)
            return
        stats.update(kind=p["kind"], start=p["start"].isoformat(),
                     end=p["end"].isoformat(), market=p["market"])
        if not _BUSY.acquire(blocking=False):
            stats.update(status=429, why="busy")
            _bare(h, 429, (("Retry-After", "60"),))
            return
        try:
            _low_priority_io()
            files = candidate_files(data_root, p["start"], p["end"])
            stats["files"] = len(files)
            gz = "gzip" in str(h.headers.get("Accept-Encoding") or "").lower()
            stats["gzip"] = gz
            comp = zlib.compressobj(6, zlib.DEFLATED, 31) if gz else None
            h.protocol_version = "HTTP/1.1"
            h.close_connection = True
            hdrs = [("Content-Type", "application/x-ndjson"),
                    ("Transfer-Encoding", "chunked"),
                    ("Cache-Control", "no-store"), ("Connection", "close")]
            if gz:
                hdrs.append(("Content-Encoding", "gzip"))
            stats["status"] = 200
            _bare(h, 200, tuple(hdrs))
            sent = 0

            def emit(data: bytes) -> None:
                nonlocal sent
                if data:
                    h.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
                    sent += len(data)

            deadline = time.monotonic() + kw.pop("timeout", TIMEOUT_S)
            for piece in stream_rows(files, p, stats, deadline=deadline,
                                     **kw):
                emit(comp.compress(piece) if comp else piece)
            if stats.get("complete"):
                if comp:
                    emit(comp.flush())
                h.wfile.write(b"0\r\n\r\n")        # terminating chunk
            stats["bytes_sent"] = sent
        finally:
            _BUSY.release()
    except Exception as exc:                            # noqa: BLE001
        if not stats.get("why"):
            stats["why"] = type(exc).__name__
        stats["complete"] = False
    finally:
        stats["duration_s"] = round(time.monotonic() - t0, 3)
        try:
            audit(stats)
        except Exception:                               # noqa: BLE001
            pass
