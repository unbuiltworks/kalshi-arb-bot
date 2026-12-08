"""Sports candidate set, shared between the sports lane and the full-book
recorder (dev/sports-recorder-coverage, 2026-12-08). READ-ONLY EVIDENCE.

The full-book recorder (src/pmus_ws_evidence_recorder*.py) subscribes to a
fixed / independently discovered market list, so the books the Sports lane
actually priced were often not recorded. This module closes that gap
without any new request or service:

  * WRITER (sports lane, PMUS_SPORTS_CANDIDATES_FILE=<path>; unset = off):
    after each selection pass the lane writes, atomically and at most once
    per WRITE_GAP_S, {"v":1, "t", "candidates":[slug...], "tracked":[slug...]}
    -- the slate targets it screened this pass and the markets it holds or
    works. Nothing here touches an order.
  * READER (recorder, PMUS_WS_CANDIDATES_FILE=<same path>; unset = off):
    recorder_targets() returns discover_universe()-shaped targets from a
    FRESH file (age <= PMUS_WS_CANDIDATES_MAX_AGE_S, default 600), tracked
    first, bounded to PMUS_WS_CANDIDATES_MAX (default 200); None when off,
    missing, stale or malformed, so the recorder falls back to its own
    discovery. protected() returns the tracked slugs (never lose a seat).

TRANSPORT ACROSS RAILWAY SERVICES (volumes cannot be shared between
services): the sports lane also keeps the last document in memory and, when
PMUS_SPORTS_CANDIDATES_PORT is set, serves it read-only (GET
/sports-candidates, stdlib HTTP, no other route, no request body is read)
on [::] so it is reachable on Railway's private network. The recorder sets
PMUS_WS_CANDIDATES_URL=http://<sports>.railway.internal:<port>/sports-candidates
and tries it first (timeout PMUS_WS_CANDIDATES_TIMEOUT_S, default 3 s); the
file path stays as a fallback. Any failure, staleness or malformed body ->
None -> the recorder's own discovery, unchanged. The recorder never trusts
the document for anything but which public market streams to subscribe to.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

WRITE_ENV = "PMUS_SPORTS_CANDIDATES_FILE"
READ_ENV = "PMUS_WS_CANDIDATES_FILE"
MAX_AGE_ENV = "PMUS_WS_CANDIDATES_MAX_AGE_S"
MAX_ENV = "PMUS_WS_CANDIDATES_MAX"
URL_ENV = "PMUS_WS_CANDIDATES_URL"
TIMEOUT_ENV = "PMUS_WS_CANDIDATES_TIMEOUT_S"
PORT_ENV = "PMUS_SPORTS_CANDIDATES_PORT"
ROUTE = "/sports-candidates"
FETCH_CACHE_S = 5.0
_MAX_BODY = 1 << 20
WRITE_GAP_S = 30.0
_SLUG_MAX = 200

_last_write = {"t": -1e18, "sig": None}
_served = {"body": None}            # last document, served over HTTP
_fetch_cache = {"t": -1e18, "url": None, "raw": None}


def _clean(slugs: Iterable[Any]) -> List[str]:
    out, seen = [], set()
    for s in slugs or []:
        s = str(s or "").strip()
        if s and len(s) <= _SLUG_MAX and s not in seen and \
                all(c.isalnum() or c in "-_." for c in s):
            seen.add(s)
            out.append(s)
    return out


def write(candidates: Iterable[Any], tracked: Iterable[Any] = (),
          path: Optional[str] = None, now: Optional[float] = None,
          force: bool = False) -> bool:
    """Atomic write (tmp + rename). Throttled; True when written. Never
    raises."""
    try:
        path = path if path is not None else os.getenv(WRITE_ENV, "").strip()
        if not path and _served.get("server") is None:
            return False
        now = time.time() if now is None else now
        c, tr = _clean(candidates), _clean(tracked)
        sig = (tuple(c), tuple(tr))
        if not force and now - _last_write["t"] < WRITE_GAP_S and \
                sig == _last_write["sig"]:
            return False
        if not force and now - _last_write["t"] < 1.0:
            return False
        body = json.dumps({"v": 1, "t": round(now, 3),
                           "candidates": c, "tracked": tr},
                          separators=(",", ":"))
        _served["body"] = body.encode("utf-8")
        if path:
            p = Path(path)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(p.name + ".tmp")
            tmp.write_text(body, encoding="utf-8")
            os.replace(tmp, p)
        _last_write.update(t=now, sig=sig)
        return True
    except Exception:                                     # noqa: BLE001
        return False


def serve(port: Optional[int] = None, host: str = "::"):
    """Sports side: serve the last document read-only on the private
    network. Returns the server (daemon thread) or None when off/failed.
    Never raises."""
    try:
        if port is None:
            raw = os.getenv(PORT_ENV, "").strip()
            if not raw:
                return None
            port = int(raw)
        if _served.get("server") is not None:
            return _served["server"]
        import socket
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class _H(BaseHTTPRequestHandler):
            def do_GET(self):                             # noqa: N802
                body = _served.get("body")
                if self.path.split("?", 1)[0] != ROUTE or body is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):                    # quiet
                return

        class _S(ThreadingHTTPServer):
            daemon_threads = True
            address_family = socket.AF_INET6 if ":" in host else socket.AF_INET

            def server_bind(self):
                if self.address_family == socket.AF_INET6:
                    try:   # dual-stack: Railway private network is IPv6
                        self.socket.setsockopt(socket.IPPROTO_IPV6,
                                               socket.IPV6_V6ONLY, 0)
                    except OSError:
                        pass
                super().server_bind()

        srv = _S((host, port), _H)
        threading.Thread(target=srv.serve_forever, name="sports-candidates",
                         daemon=True).start()
        _served["server"] = srv
        return srv
    except Exception:                                     # noqa: BLE001
        return None


def _fetch(url: str, now: float) -> Optional[str]:
    c = _fetch_cache
    if c["url"] == url and 0 <= now - c["t"] < FETCH_CACHE_S:
        return c["raw"]
    raw = None
    try:
        from urllib.request import Request, urlopen
        timeout = float(os.getenv(TIMEOUT_ENV, "3") or 3)
        with urlopen(Request(url, headers={"Accept": "application/json"}),
                     timeout=timeout) as r:
            if getattr(r, "status", 200) == 200:
                raw = r.read(_MAX_BODY + 1).decode("utf-8")
                if len(raw) > _MAX_BODY:
                    raw = None
    except Exception:                                     # noqa: BLE001
        raw = None
    c.update(t=now, url=url, raw=raw)
    return raw


def _parse(raw: Optional[str], now: float, source: str
           ) -> Optional[Dict[str, Any]]:
    try:
        if not raw:
            return None
        doc = json.loads(raw)
        if not isinstance(doc, dict) or doc.get("v") != 1:
            return None
        max_age = float(os.getenv(MAX_AGE_ENV, "600") or 600)
        age = now - float(doc.get("t"))
        if age < -60 or age > max_age:
            return None
        return {"t": float(doc["t"]), "age_s": round(age, 1),
                "source": source,
                "candidates": _clean(doc.get("candidates")),
                "tracked": _clean(doc.get("tracked"))}
    except Exception:                                     # noqa: BLE001
        return None


def read(path: Optional[str] = None, now: Optional[float] = None,
         url: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The fresh candidate document, or None (off/missing/stale/bad).
    URL (private network) first, then the file fallback."""
    now = time.time() if now is None else now
    url = url if url is not None else os.getenv(URL_ENV, "").strip()
    if url:
        doc = _parse(_fetch(url, now), now, "url")
        if doc is not None:
            return doc
    try:
        path = path if path is not None else os.getenv(READ_ENV, "").strip()
        if not path:
            return None
        return _parse(Path(path).read_text(encoding="utf-8"), now, "file")
    except Exception:                                     # noqa: BLE001
        return None


def recorder_targets(path: Optional[str] = None,
                     now: Optional[float] = None) -> Optional[List[dict]]:
    """discover_universe()-shaped targets: tracked first, then candidates,
    bounded to PMUS_WS_CANDIDATES_MAX. None = fall back to discovery."""
    doc = read(path, now)
    if doc is None:
        return None
    try:
        cap = max(1, int(os.getenv(MAX_ENV, "200") or 200))
    except ValueError:
        cap = 200
    tr = set(doc["tracked"])
    slugs = _clean(doc["tracked"] + doc["candidates"])[:cap]
    if not slugs:
        return None
    return [{"slug": s, "league": None,
             "why": "sports_tracked" if s in tr else "sports_candidate",
             "event_state": None, "prop": False,
             "market_meta": {"candidates_age_s": doc["age_s"],
                             "candidates_source": doc["source"]}}
            for s in slugs]


def protected(path: Optional[str] = None,
              now: Optional[float] = None) -> List[str]:
    doc = read(path, now)
    return list(doc["tracked"]) if doc else []


def recorder_cap(cap: int, path: Optional[str] = None,
                 now: Optional[float] = None) -> int:
    """Seats: at least the candidate count (bounded by the MAX), so the
    recorder covers the whole Sports set instead of a fixed number."""
    t = recorder_targets(path, now)
    return max(int(cap), len(t)) if t else int(cap)
