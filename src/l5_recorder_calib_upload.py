"""One-shot upload of the BTC5m calibration files to an S3 bucket. OFF.

Off unless L5_RECORDER_EXPORT_UPLOAD is set. Unset or empty: install()
returns None, starts no thread and opens no file or socket, so the recorder
behaves exactly as at 3a492b43.

  L5_RECORDER_EXPORT_UPLOAD = {"start":"2026-12-10T23:00:00Z",
                               "end":"2026-12-11T07:00:00Z",
                               "kinds":["depth","trades"]}
                         or   "2026-12-10T23:00:00Z/2026-12-11T07:00:00Z"
                              (kinds default to depth and trades)

The range must lie inside ALLOWED_WINDOW (hard-coded). Anything else is
refused and logged; adding a window takes a code change.

Bucket (recorder-only variables; values are never logged):
  L5_UPLOAD_S3_ENDPOINT  e.g. https://t3.storageapi.dev
  L5_UPLOAD_S3_BUCKET
  L5_UPLOAD_S3_ACCESS_KEY_ID
  L5_UPLOAD_S3_SECRET_ACCESS_KEY
  L5_UPLOAD_S3_REGION    default "auto"
  L5_UPLOAD_S3_URL_STYLE "virtual" (default, Railway) or "path"

What it does, in one daemon thread that takes none of the recorder's locks:
  * refuses to start unless the volume has min_free (the calib floor) plus
    FREE_MARGIN free, and unless every hour of the range is closed;
  * HEADs <prefix>/COMPLETE.json; if present, logs "complete" and idles;
  * for each kind and each whitelisted hour file (calib_filename via the
    export's candidate_files: realpath-checked, O_RDONLY), pass 1 reads the
    file through the export's stream_rows (2 MB/s, 64 KiB, idle I/O,
    DONTNEED) to get bytes/sha256/rows of the filtered object and the sha256
    of the source bytes; if the object already exists with that size and
    sha256 metadata it is skipped; otherwise pass 2 streams it again into a
    multipart upload (parts held in memory only), recomputes both hashes and
    aborts unless they match pass 1; then HEAD verifies size and metadata;
  * uploads MANIFEST.json, then COMPLETE.json, then idles.
Network errors are retried with exponential backoff, then the mode fails
closed (logs and stops; recording is never touched). Nothing is written to
the volume; no local state is kept (the marker lives in the bucket).
One audit line per step: L5_RECORDER_UPLOAD {...}.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import http.client
import json
import os
import shutil
import socket
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from src import l5_recorder_calib_export as X
from src import pmus_btc5m_calib_capture as calib

FLAG_ENV = "L5_RECORDER_EXPORT_UPLOAD"
S3_ENV = {"endpoint": "L5_UPLOAD_S3_ENDPOINT", "bucket": "L5_UPLOAD_S3_BUCKET",
          "access_key": "L5_UPLOAD_S3_ACCESS_KEY_ID",
          "secret_key": "L5_UPLOAD_S3_SECRET_ACCESS_KEY",
          "region": "L5_UPLOAD_S3_REGION", "url_style": "L5_UPLOAD_S3_URL_STYLE"}
UTC = dt.timezone.utc
#: The ONLY range that may be uploaded. Change requires a code change.
ALLOWED_WINDOW = (dt.datetime(2026, 12, 10, 23, tzinfo=UTC),
                  dt.datetime(2026, 12, 11, 7, tzinfo=UTC))
FREE_MARGIN = 1024 ** 3                 # above the calib min_free floor
FREE_WAIT_S = 300.0
FREE_WAIT_TRIES = 24                    # ~2 h of waiting, then fail closed
PART_BYTES = 8 * 1024 * 1024            # S3 minimum is 5 MiB (last excepted)
RETRIES = 5
BACKOFF_S = 2.0
BACKOFF_MAX_S = 60.0
HTTP_TIMEOUT_S = 60.0
KEY_ROOT = "calib-upload"


class UploadError(Exception):
    pass


class Refused(UploadError):
    pass


def audit(event: str, **kw: Any) -> None:
    print("L5_RECORDER_UPLOAD " + json.dumps({"event": event, **kw},
                                             sort_keys=True, default=str),
          flush=True)


# ------------------------------------------------------------------ config
def parse_flag(raw: str) -> Dict[str, Any]:
    """Range + kinds from the flag. Raises Refused on anything unexpected."""
    raw = (raw or "").strip()
    kinds: List[str] = ["depth", "trades"]
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except ValueError:
            raise Refused("bad_flag_json") from None
        if not isinstance(obj, dict) or set(obj) - {"start", "end", "kinds"}:
            raise Refused("bad_flag_keys")
        s, e = obj.get("start"), obj.get("end")
        if "kinds" in obj:
            kinds = obj["kinds"]
    else:
        parts = raw.split("/")
        if len(parts) != 2:
            raise Refused("bad_flag_range")
        s, e = parts
    if (not isinstance(kinds, list) or not kinds
            or any(k not in X.KINDS for k in kinds)
            or len(set(kinds)) != len(kinds)):
        raise Refused("bad_kinds")
    try:
        start = X._parse_ts(s if isinstance(s, str) else None, "start")
        end = X._parse_ts(e if isinstance(e, str) else None, "end")
    except X.ExportError as exc:
        raise Refused(exc.why) from None
    if end <= start:
        raise Refused("empty_range")
    lo, hi = ALLOWED_WINDOW
    if start < lo or end > hi:
        raise Refused("outside_allowed_window")
    return {"start": start, "end": end, "kinds": list(kinds)}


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

    def put(self, key: str, body: bytes, meta: Mapping[str, str],
            ctype: str = "application/json") -> None:
        hdr = {"content-type": ctype}
        hdr.update({f"x-amz-meta-{k}": v for k, v in meta.items()})
        self.call("put", "PUT", key, body=body, headers=hdr)

    def mp_create(self, key: str, meta: Mapping[str, str]) -> str:
        hdr = {"content-type": "application/x-ndjson"}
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


# ------------------------------------------------------------------ upload
def free_ok(root: Path, min_free: int) -> Tuple[bool, Optional[int]]:
    d = Path(root) / calib.CALIB_SUBDIR
    try:
        free = shutil.disk_usage(d if d.exists() else root).free
    except OSError:
        return False, None
    return free >= min_free + FREE_MARGIN, free


def prefix_for(rng: Mapping[str, Any]) -> str:
    return (f"{KEY_ROOT}/{rng['start']:%Y%m%dT%H%MZ}_"
            f"{rng['end']:%Y%m%dT%H%MZ}")


class Uploader:
    def __init__(self, root: Path, rng: Mapping[str, Any], s3: S3,
                 min_free: int, rate: Optional[float] = None,
                 now: Callable[[], dt.datetime] =
                 lambda: dt.datetime.now(UTC),
                 sleep: Callable[[float], None] = time.sleep,
                 free_fn: Optional[Callable[[], Tuple[bool, Optional[int]]]]
                 = None) -> None:
        self.root, self.rng, self.s3 = Path(root), dict(rng), s3
        self.min_free, self.rate, self.now, self.sleep = (min_free, rate,
                                                          now, sleep)
        self.free_fn = free_fn or (lambda: free_ok(self.root, self.min_free))
        self.prefix = prefix_for(rng)
        self.state = "idle"

    def _params(self, kind: str) -> Dict[str, Any]:
        return {"kind": kind, "row_kind": X.KINDS[kind],
                "start": self.rng["start"], "end": self.rng["end"],
                "market": None}

    def _scan(self, path: Path, p: Mapping[str, Any],
              sink: Optional[Callable[[bytes], None]] = None
              ) -> Dict[str, Any]:
        """One paced, read-only pass: filtered-object and source hashes."""
        obj, src = hashlib.sha256(), hashlib.sha256()
        stats: Dict[str, Any] = {}
        n = 0
        for piece in X.stream_rows([path], p, stats, rate=self.rate,
                                   on_chunk=src.update):
            obj.update(piece)
            n += len(piece)
            if sink is not None:
                sink(piece)
        if not stats.get("complete"):
            raise UploadError("read_incomplete")
        return {"bytes": n, "sha256": obj.hexdigest(), "rows": stats["rows"],
                "source_bytes": stats["bytes_read"],
                "source_sha256": src.hexdigest()}

    def _wait_free(self) -> None:
        for i in range(FREE_WAIT_TRIES):
            ok, free = self.free_fn()
            if ok:
                return
            audit("refused_low_free", free_bytes=free,
                  need_bytes=self.min_free + FREE_MARGIN, attempt=i + 1)
            self.sleep(FREE_WAIT_S)
        raise Refused("low_free_space")

    def _matches(self, hd: Optional[Mapping[str, str]],
                 want: Mapping[str, Any]) -> bool:
        return bool(hd) and hd.get("content-length") == str(want["bytes"]) \
            and hd.get("x-amz-meta-sha256") == want["sha256"]

    def _upload_one(self, key: str, path: Path, p: Mapping[str, Any],
                    first: Mapping[str, Any]) -> None:
        meta = {"sha256": first["sha256"], "rows": str(first["rows"]),
                "source-file": path.name,
                "source-sha256": first["source_sha256"],
                "source-bytes": str(first["source_bytes"])}
        uid = self.s3.mp_create(key, meta)
        etags: List[Tuple[int, str]] = []
        buf = bytearray()

        def send(body: bytes) -> None:
            n = len(etags) + 1
            etags.append((n, self.s3.mp_part(key, uid, n, body)))

        def flush(final: bool = False) -> None:
            nonlocal buf
            while len(buf) >= PART_BYTES:
                send(bytes(buf[:PART_BYTES]))
                del buf[:PART_BYTES]
            if final and (buf or not etags):
                send(bytes(buf))
                buf = bytearray()

        def sink(b: bytes) -> None:
            buf.extend(b)
            flush()

        try:
            second = self._scan(path, p, sink=sink)
            if (second["sha256"], second["bytes"], second["source_sha256"]
                    ) != (first["sha256"], first["bytes"],
                          first["source_sha256"]):
                raise UploadError("checksum_mismatch")
            flush(final=True)
            self.s3.mp_complete(key, uid, etags)
        except BaseException:
            self.s3.mp_abort(key, uid)
            raise
        hd = self.s3.head(key)
        if not self._matches(hd, first):
            raise UploadError("verify_failed")

    def run(self) -> str:
        """Upload once. Returns 'complete'; raises on refusal/failure."""
        rng = self.rng
        now = self.now()
        if rng["end"] > now.replace(minute=0, second=0, microsecond=0):
            raise Refused("range_not_closed")
        marker = f"{self.prefix}/COMPLETE.json"
        if self.s3.head(marker) is not None:
            self.state = "complete"
            audit("complete", prefix=self.prefix, already=True)
            return "complete"
        self._wait_free()
        files = X.candidate_files(self.root, rng["start"], rng["end"])
        audit("start", prefix=self.prefix, files=len(files),
              kinds=rng["kinds"], start=rng["start"].isoformat(),
              end=rng["end"].isoformat())
        X._low_priority_io()
        entries = []
        for kind in rng["kinds"]:
            p = self._params(kind)
            for path in files:
                self._wait_free()
                key = f"{self.prefix}/{kind}/{path.stem}.{kind}.jsonl"
                t0 = time.monotonic()
                first = self._scan(path, p)
                skipped = self._matches(self.s3.head(key), first)
                if not skipped:
                    for attempt in (1, 2):
                        try:
                            self._upload_one(key, path, p, first)
                            break
                        except UploadError as e:
                            if attempt == 2 or "checksum_mismatch" not in str(
                                    e):
                                raise
                            audit("retry_object", key=key, why=str(e))
                            first = self._scan(path, p)
                entries.append({"key": key[len(self.prefix) + 1:],
                                "kind": kind, **first,
                                "source_file": path.name})
                audit("object", key=key, bytes=first["bytes"],
                      rows=first["rows"], sha256=first["sha256"],
                      skipped_existing=skipped,
                      duration_s=round(time.monotonic() - t0, 3))
        manifest = {"schema": 1, "start": rng["start"].isoformat(),
                    "end": rng["end"].isoformat(), "kinds": rng["kinds"],
                    "row_filter": "kind matches, start <= recv_t < end",
                    "label": "PRIVATE recorder calibration data; never "
                             "commit or publish", "files": entries,
                    "total_bytes": sum(e["bytes"] for e in entries),
                    "total_rows": sum(e["rows"] for e in entries)}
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
              total_rows=manifest["total_rows"], manifest_sha256=msha)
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
    except Refused as e:
        audit("refused", why=str(e))
        return None
    root = Path(root or env.get("PMUS_WS_ROOT") or "/state/pmus-ws")
    min_free = calib._int_env(calib.MIN_FREE_ENV, calib.DEFAULT_MIN_FREE)
    up = Uploader(root, rng, S3(cfg), min_free)

    def work() -> None:
        state = run_guarded(up)
        while state == "complete":          # idle; no repeat until restart
            time.sleep(3600)
            audit("complete", prefix=up.prefix, idle=True)

    t = threading.Thread(target=work, name="l5-calib-upload", daemon=True)
    t.start()
    return t
