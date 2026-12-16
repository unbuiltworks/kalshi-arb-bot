"""PMUS credentials and request signing, WITHOUT any order path.

`pmus_q1_executor` holds the same signing, but it also holds
`place_limit_buy`, `cancel_all_deadman` and `run_campaign`, which POST to
/v1/orders. That module therefore must not be shipped to the evidence
recorder: the recorder is the one service that holds the API credentials, and
its image states that no order endpoint exists in it. Putting a credentialed
execution stack there to obtain a read-only preflight would trade away exactly
the property the preflight is meant to establish.

So this module carries only what a READ needs -- hosts, credential env names,
the Ed25519 signature and a transport -- and deliberately carries no way to
place, amend or cancel anything. There is no arming here because there is
nothing to arm.

DRIFT. The signature must stay byte-identical to the executor's or an
authenticated read starts 401-ing in production. `tests/test_pmus_auth.py`
asserts equivalence against `pmus_q1_executor` for the same inputs, so the two
cannot diverge silently. The executor is left untouched: it is live execution
code, and a refactor of it is not worth the risk of obtaining a read.
"""
from __future__ import annotations

import base64
import json
import os
import time
from typing import Any, Mapping, Optional

API = "https://api.polymarket.us"
GATEWAY = "https://gateway.polymarket.us"

KEY_ENV = "PMUS_API_KEY_ID"
SECRET_ENV = "PMUS_API_SECRET_KEY"

#: the venue's own name for the tick constraint, read from the market
TICK_FIELD = "orderPriceMinTickSize"

#: the owner arm contract, reusing the existing executor's environment names
#: so there is ONE way to arm this account and not two. Reading them places
#: no order and opens no socket; arming is still a separate act elsewhere.
LIVE_ENV = "PMUS_Q1_LIVE"
SID_ENV = "PMUS_Q1_SESSION_ID"
ARM_ENV = "PMUS_Q1_ARM"


def armed() -> bool:
    """True only when the owner has set all three, and the token matches."""
    sid = os.getenv(SID_ENV, "").strip()
    return (os.getenv(LIVE_ENV, "").strip().upper() == "YES" and bool(sid)
            and os.getenv(ARM_ENV, "").strip() == sid)


def has_credentials() -> bool:
    return bool(os.getenv(KEY_ENV, "").strip()) and \
        bool(os.getenv(SECRET_ENV, "").strip())


def sign_path(path: str) -> str:
    """The path the signature covers: the URL path WITHOUT its query string.

    Every authenticated GET carrying a query string answered 401 while signed
    over path+query.
    """
    return path.split("?", 1)[0]


def signed_headers(method: str, path: str,
                   now_ms: Optional[int] = None) -> dict:
    from cryptography.hazmat.primitives.asymmetric import ed25519
    ts = str(now_ms if now_ms is not None else int(time.time() * 1000))
    seed = base64.b64decode(os.environ[SECRET_ENV].strip())[:32]
    key = ed25519.Ed25519PrivateKey.from_private_bytes(seed)
    sig = base64.b64encode(
        key.sign(f"{ts}{method}{sign_path(path)}".encode())).decode()
    return {"X-PM-Access-Key": os.environ[KEY_ENV].strip(),
            "X-PM-Timestamp": ts, "X-PM-Signature": sig,
            "Content-Type": "application/json"}


#: PERSISTENT HTTPS CONNECTIONS (exec latency, 2026-12-16; DEFAULT OFF; exact
#: spelling ON of L5_PMUS_HTTP_KEEPALIVE). Every venue request opened a new
#: TCP + TLS connection (and built a new SSL context). With the switch ON a
#: request is sent on an idle kept-alive connection to the same host when
#: one exists, else on a new one that is then kept.
#:
#: WHAT IS THE SAME. URL, method, body, headers (the two headers urllib adds
#: by itself, User-Agent and a form Content-Type on a body, are added the
#: same way), the timeout, and what the caller sees: the decoded body on
#: 2xx, `urllib.error.HTTPError` (with `.code`) on any other status,
#: `urllib.error.URLError` when the request could not be sent, and the raw
#: socket error when the response could not be read. Signing is untouched.
#: Not the same: `Connection: close` is not sent, and a 3xx is an HTTPError
#: rather than followed.
#:
#: RESENDING. A GET that fails on a REUSED connection with a connection
#: error (the peer closed an idle socket) is sent ONCE more on a fresh
#: connection. Nothing else is ever sent twice: no POST, no GET on a fresh
#: connection, no timeout. A POST whose outcome is unknown raises exactly as
#: before, and its caller marks the order UNCERTAIN.
#:
#: POSTS AND IDLE SOCKETS. A kept connection is dropped, never used, when
#: the peer has already closed it (it reads as readable while idle) or it
#: has idled longer than KEEPALIVE_MAX_IDLE_S. A POST additionally reuses a
#: connection only if it was used within
#: L5_PMUS_HTTP_KEEPALIVE_POST_IDLE_S (default 2.0 s; 0 = a POST always
#: opens a new connection), so an order is not put on a socket that has sat
#: long enough for the venue to be closing it.
#:
#: An HTTPS proxy in the environment, or a non-https URL: the switch does
#: nothing and the original urllib path is used.
KEEPALIVE_ENV = "L5_PMUS_HTTP_KEEPALIVE"
KEEPALIVE_POST_IDLE_ENV = "L5_PMUS_HTTP_KEEPALIVE_POST_IDLE_S"
KEEPALIVE_POST_IDLE_DEFAULT_S = 2.0
KEEPALIVE_MAX_IDLE_S = 15.0
KEEPALIVE_MAX_PER_HOST = 4


def keepalive_on() -> bool:
    return (os.environ.get(KEEPALIVE_ENV) or "").strip() == "ON"


def keepalive_post_idle_s() -> float:
    raw = (os.environ.get(KEEPALIVE_POST_IDLE_ENV) or "").strip()
    try:
        v = float(raw) if raw else KEEPALIVE_POST_IDLE_DEFAULT_S
    except ValueError:
        v = KEEPALIVE_POST_IDLE_DEFAULT_S
    if v != v:
        v = KEEPALIVE_POST_IDLE_DEFAULT_S
    return min(KEEPALIVE_MAX_IDLE_S, max(0.0, v))


class KeepAlivePool:
    """Idle connections per (scheme, host, port). Thread safe: a connection
    is held by one request at a time."""

    def __init__(self, connect: Any = None, clock: Any = time.monotonic,
                 dropped: Any = None) -> None:
        import threading
        self._lock = threading.Lock()
        self._idle: dict = {}
        self._connect = connect or self._default_connect
        self._clock = clock
        self._dropped = dropped or self._peer_closed
        self._ctx: Any = None
        self.stats = {"new": 0, "reused": 0, "stale_dropped": 0,
                      "get_retries": 0}

    def _default_connect(self, scheme: str, host: str, port: Optional[int],
                         timeout: float) -> Any:
        import http.client
        import ssl
        if scheme != "https":
            raise ValueError("keep-alive pool is https only")
        if self._ctx is None:
            self._ctx = ssl.create_default_context()
        return http.client.HTTPSConnection(host, port, timeout=timeout,
                                           context=self._ctx)

    @staticmethod
    def _peer_closed(conn: Any) -> bool:
        """An idle socket that is readable has been closed (or sent bytes
        nobody asked for): either way it must not carry a request."""
        import select
        sock = getattr(conn, "sock", None)
        if sock is None:
            return True
        try:
            return bool(select.select([sock], [], [], 0)[0])
        except (OSError, ValueError):
            return True

    def _take(self, key: tuple, max_idle_s: float, timeout: float,
              fresh: bool) -> tuple:
        now = self._clock()
        while not fresh:
            with self._lock:
                idle = self._idle.get(key) or []
                item = idle.pop() if idle else None
            if item is None:
                break
            conn, t_last = item
            if now - t_last > KEEPALIVE_MAX_IDLE_S or self._dropped(conn):
                self.stats["stale_dropped"] += 1
                self._close(conn)
                continue
            if now - t_last > max_idle_s:
                #: too idle for THIS request (a POST): leave it for a GET
                with self._lock:
                    self._idle.setdefault(key, []).append(item)
                break
            try:
                conn.timeout = timeout
                if getattr(conn, "sock", None) is not None:
                    conn.sock.settimeout(timeout)
            except Exception:                                  # noqa: BLE001
                self._close(conn)
                continue
            self.stats["reused"] += 1
            return conn, True
        self.stats["new"] += 1
        return self._connect(key[0], key[1], key[2], timeout), False

    def _give(self, key: tuple, conn: Any) -> None:
        with self._lock:
            idle = self._idle.setdefault(key, [])
            if len(idle) < KEEPALIVE_MAX_PER_HOST:
                idle.append((conn, self._clock()))
                return
        self._close(conn)

    @staticmethod
    def _close(conn: Any) -> None:
        try:
            conn.close()
        except Exception:                                      # noqa: BLE001
            pass

    def close_all(self) -> None:
        with self._lock:
            items = [c for v in self._idle.values() for c, _t in v]
            self._idle.clear()
        for c in items:
            self._close(c)

    def request(self, method: str, url: str, data: Optional[bytes],
                headers: Mapping[str, str], timeout: float) -> bytes:
        import http.client
        import io
        import ssl
        import sys
        import urllib.error
        import urllib.parse
        m = str(method).upper()
        u = urllib.parse.urlsplit(url)
        key = (u.scheme, u.hostname, u.port)
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        hdrs = dict(headers)
        low = {k.lower() for k in hdrs}
        if "user-agent" not in low:
            hdrs["User-Agent"] = "Python-urllib/%d.%d" % sys.version_info[:2]
        if data is not None and "content-type" not in low:
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        stale = (ConnectionError, http.client.BadStatusLine, ssl.SSLEOFError)
        max_idle = (KEEPALIVE_MAX_IDLE_S if m == "GET"
                    else keepalive_post_idle_s())
        #: a POST bound of 0: a POST always opens a new connection
        fresh = m != "GET" and max_idle <= 0
        while True:
            conn, reused = self._take(key, max_idle, timeout, fresh)
            #: the ONE resend: a GET, on a reused connection, that died with
            #: a connection error. Never a POST, never twice.
            may_retry = reused and m == "GET" and not fresh
            try:
                conn.request(m, path, body=data, headers=hdrs)
            except OSError as exc:
                self._close(conn)
                if may_retry and isinstance(exc, stale):
                    self.stats["get_retries"] += 1
                    fresh = True
                    continue
                raise urllib.error.URLError(exc)
            except BaseException:
                self._close(conn)
                raise
            try:
                resp = conn.getresponse()
                raw = resp.read()
            except BaseException as exc:
                self._close(conn)
                if may_retry and isinstance(exc, stale):
                    self.stats["get_retries"] += 1
                    fresh = True
                    continue
                raise
            if getattr(resp, "will_close", False):
                self._close(conn)
            else:
                self._give(key, conn)
            if not 200 <= resp.status < 300:
                raise urllib.error.HTTPError(url, resp.status, resp.reason,
                                             resp.headers, io.BytesIO(raw))
            return raw


KEEPALIVE_POOL = KeepAlivePool()


def keepalive_request(method: str, url: str, data: Optional[bytes],
                      headers: Mapping[str, str], timeout: float,
                      write_ok: bool = False) -> Optional[bytes]:
    """The response body through the kept-alive pool, or None when the pool
    does not apply (switch not ON, not https, or an HTTPS proxy is set) and
    the caller must use its original urllib path.

    GET only unless the caller says `write_ok` -- which only the armed
    transport's own door (`l5_pmus_transport._SignedHTTP.request`) does, so
    this module still offers its read-only callers no way to write."""
    if not keepalive_on():
        return None
    if str(method).upper() != "GET" and not write_ok:
        raise PermissionError(
            "%s refused: the kept-alive helper is read-only here" % method)
    import urllib.parse
    import urllib.request
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        return None
    try:
        if urllib.request.getproxies().get("https") and not \
                urllib.request.proxy_bypass(u.hostname):
            return None
    except Exception:                                          # noqa: BLE001
        return None
    return KEEPALIVE_POOL.request(method, url, data, headers, timeout)


class ReadOnlyTransport:
    """Signed HTTP that can only GET.

    The refusal is here, in the only transport this image has, rather than in
    a caller's flag: a process that cannot construct a mutating request cannot
    be talked into one.
    """

    def request(self, method: str, path: str,
                body: Optional[Mapping[str, Any]] = None,
                base: str = API) -> Any:
        if str(method).upper() != "GET":
            raise PermissionError(
                "%s %s refused: this transport is read-only" % (method, path))
        import ssl
        import urllib.request
        headers = signed_headers("GET", path) if base == API else \
            {"User-Agent": "pmus-preflight"}
        raw = keepalive_request("GET", base + path, None, headers, 15)
        if raw is not None:
            return json.loads(raw or b"{}")
        req = urllib.request.Request(base + path, data=None,
                                     headers=headers, method="GET")
        with urllib.request.urlopen(
                req, context=ssl.create_default_context(), timeout=15) as r:
            return json.loads(r.read() or b"{}")
