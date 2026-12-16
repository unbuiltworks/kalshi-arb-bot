"""The watchdog's side of the BTC5m stop-after-window request. Default OFF.

WHY THE WATCHDOG CARRIES IT. Changing a variable on the TRADING lane
replaces that lane's deployment at a time nobody controls, which is the
incident this exists for (2026-12-16 18:26Z). The lane already reads this
service's halt record on every step, so a request published in that record
reaches the lane without the lane being restarted.

TWO SOURCES, both off unless configured:

  L5_WATCHDOG_BTC5M_STOP_REQUEST   a signed request (JSON) in a variable of
                                   THIS service. Durable by construction:
                                   every boot re-reads it.
  L5_WATCHDOG_BTC5M_STOP_POST=ON   an authenticated POST, accepted ONLY on
  + L5_WATCHDOG_BTC5M_STOP_SECRET  a second listener of this process that
  + L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT   is for private access (below). The
                                   accepted request is written to the
                                   volume and re-served after a restart.

PRIVATE ACCESS ONLY (owner decision 2026-12-16: "Do not expose it publicly
without a separate approval"). There is NO code path that serves the POST
on the service's main port ($PORT, the one a public domain would target):
the halt server stays the GET-only class it always was. The POST exists
only on `L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT`, a different port, and each
request there is refused before its body is read unless ALL hold:
  * it carries none of the headers a public edge or proxy adds
    (`FORWARDED_HEADERS`);
  * its Host is loopback or a private-network name (`*.railway.internal`,
    or exactly `RAILWAY_PRIVATE_DOMAIN`);
  * its peer address is loopback, RFC 1918 or IPv6 unique-local.
Any one of these failing is a 403 and a log line. They are in addition to,
never instead of, the HMAC, the +/-300 s issue window and the spent nonce.
Publishing that port (a domain or TCP proxy pointed at it) would be a
deliberate platform change, and even then the checks above still apply.

WHAT IS PUBLISHED. One additive key, `btc5m_stop_request`, in the "no halt"
record the sweep already writes. A latched HALT record is never touched:
`assert_halt` does not call this, and the hook cannot replace `halt`, `t` or
`who` (see `HaltAsserter.heartbeat_no_halt`).

WHAT THIS CANNOT DO. It cannot assert or clear a halt, cancel an order, or
permit anything. The LANE authenticates the request again with its own copy
of the secret and binds it to its own campaign id; this process is only the
carrier. Unconfigured, `from_env` returns None: nothing is read, written,
served or logged.

Stdlib only.
"""
from __future__ import annotations

import datetime as dt
import http.client
import ipaddress
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from src import l5_btc5m_stop_protocol as SP

REQUEST_ENV = "L5_WATCHDOG_BTC5M_STOP_REQUEST"
POST_ENV = "L5_WATCHDOG_BTC5M_STOP_POST"
POST_TOKEN = "ON"
SECRET_ENV = "L5_WATCHDOG_BTC5M_STOP_SECRET"
PRIVATE_PORT_ENV = "L5_WATCHDOG_BTC5M_STOP_PRIVATE_PORT"
MAIN_PORT_ENV = "PORT"
PRIVATE_DOMAIN_ENV = "RAILWAY_PRIVATE_DOMAIN"
PRIVATE_SUFFIX = ".railway.internal"
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")
#: the ONLY peer ranges accepted besides loopback: RFC 1918 and IPv6
#: unique-local (an explicit list -- `ipaddress.is_private` also admits
#: documentation, link-local and other ranges)
PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))
#: added by a public edge / reverse proxy; never present on a direct
#: private-network or loopback connection
FORWARDED_HEADERS = ("X-Forwarded-For", "X-Forwarded-Host",
                     "X-Forwarded-Proto", "X-Forwarded-Port", "X-Real-IP",
                     "Forwarded", "Via", "X-Railway-Edge",
                     "X-Railway-Request-Id", "X-Request-Start",
                     "CF-Connecting-IP", "True-Client-IP")

#: the one POST path. Not a served GET key.
POST_PATH = "l5/btc5m_stop_request"
#: durable copies on the watchdog's own volume (never served directly)
STORE_KEY = "l5/btc5m_stop_request.json"
NONCE_KEY = "l5/btc5m_stop_nonces.json"

#: a POSTed request must have been issued within this many seconds of now
POST_MAX_SKEW_S = 300.0
#: remembered nonces (far more than can be valid inside the skew window)
MAX_NONCES = 512


def _utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _reraise(exc: BaseException) -> None:
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


class StopChannel:
    def __init__(self, store: Any, env: Optional[Mapping[str, str]] = None,
                 *, clock: Callable[[], dt.datetime] = _utc,
                 emit: Optional[Callable[[str, Any], None]] = None) -> None:
        e = os.environ if env is None else env
        self.store = store
        self.clock = clock
        self.emit = emit or (lambda *a: None)
        self._lock = threading.Lock()
        self._secret = SP.usable_secret(e.get(SECRET_ENV))
        self.post_switch_set = str(e.get(POST_ENV) or "").strip() == POST_TOKEN
        self.private_port, self.private_port_reason = private_port(e)
        self.private_domain = str(e.get(PRIVATE_DOMAIN_ENV) or ""
                                  ).strip().lower() or None
        #: the POST needs ALL THREE: the switch, a secret, and a private
        #: port that is not the service's main port
        self._post_on = (self.post_switch_set and self._secret is not None
                         and self.private_port is not None)
        #: held in memory when the volume write failed
        self._mem: Optional[Dict[str, Any]] = None
        self.env_request, self.env_reason = self._parse_env(
            e.get(REQUEST_ENV))

    # ------------------------------------------------------- the variable
    def _parse_env(self, raw: Any) -> Tuple[Optional[dict], Optional[str]]:
        text = str(raw or "").strip()
        if not text:
            return (None, "VARIABLE_NOT_SET")
        if len(text.encode()) > SP.MAX_BYTES:
            return (None, "STOP_REQUEST_TOO_LARGE")
        try:
            req = json.loads(text)
        except (ValueError, TypeError):
            return (None, "STOP_REQUEST_MALFORMED")
        ok, why = SP.shape(req)
        if not ok:
            return (None, why)
        #: with this service's own copy of the secret a bad MAC is caught
        #: HERE and named; without one the lane is the only judge
        if self._secret is not None and not SP.verify(req, self._secret):
            return (None, "STOP_REQUEST_BAD_AUTHENTICATOR")
        return (dict(req), None)

    # ---------------------------------------------------- the stored POST
    def _stored(self) -> Optional[dict]:
        try:
            raw = self.store.get(STORE_KEY)
        except BaseException as exc:                           # noqa: BLE001
            _reraise(exc)
            return self._mem
        if raw is None:
            return self._mem
        try:
            req = json.loads(raw)
        except (ValueError, TypeError):
            return self._mem
        return dict(req) if SP.shape(req)[0] else self._mem

    def current(self) -> Tuple[Optional[dict], Optional[str]]:
        """(request, via). The variable first: it is the operator's most
        recent explicit action on this service."""
        if self.env_request is not None:
            return (dict(self.env_request), "VARIABLE")
        got = self._stored()
        return (got, "POST") if got is not None else (None, None)

    def extra(self) -> Dict[str, Any]:
        """The hook the no-halt heartbeat calls. Never raises."""
        try:
            req, _via = self.current()
        except BaseException as exc:                           # noqa: BLE001
            _reraise(exc)
            return {}
        return {SP.FIELD: req} if req is not None else {}

    # ------------------------------------------------------------ reports
    def config_report(self) -> Dict[str, Any]:
        req, via = self.current()
        return {
            "request_env": REQUEST_ENV,
            "variable_request": (None if self.env_request is None
                                 else SP.public_view(self.env_request)),
            "variable_reason": self.env_reason,
            "published": None if req is None else SP.public_view(req),
            "published_via": via,
            "post_switch_set": self.post_switch_set,
            "post_enabled": self._post_on,
            "post_path": "/" + POST_PATH if self._post_on else None,
            "post_private_port": self.private_port if self._post_on else None,
            "post_private_port_reason": self.private_port_reason,
            "post_exposure": ("PRIVATE_LISTENER_ONLY: never served on the "
                              "main port; forwarded, non-private-host and "
                              "non-private-peer requests are refused"),
            "secret_set": self._secret is not None,
            "labels": ("carrier only: the lane authenticates the request "
                       "with its own secret and its own campaign id. This "
                       "cannot assert or clear a halt. A request that is "
                       "not published is named in variable_reason. The "
                       "request reaches the lane on the next clean sweep's "
                       "no-halt record, and never over a latched HALT."),
        }

    # ---------------------------------------------------------- the POST
    def post_enabled(self) -> bool:
        return bool(self._post_on)

    def _nonces(self) -> Optional[Dict[str, str]]:
        """{nonce: issued_utc}. None: could not be established (refuse)."""
        try:
            raw = self.store.get(NONCE_KEY)
        except BaseException as exc:                           # noqa: BLE001
            _reraise(exc)
            return None
        if raw is None:
            return {}
        try:
            doc = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return ({str(k): str(v) for k, v in doc.items()}
                if isinstance(doc, Mapping) else None)

    def accept_post(self, body: bytes) -> Tuple[int, Dict[str, Any]]:
        """Judge one POST body. (http status, document). Never raises.

        Accepted only when: the route is enabled, the body is a well-formed
        STOP request, its MAC verifies against THIS service's secret, it
        was issued within POST_MAX_SKEW_S of now, and its nonce has never
        been seen. The nonce is spent by the first authenticated attempt.
        """
        def no(code: int, reason: str, **kw: Any) -> Tuple[int, dict]:
            doc = dict({"accepted": False, "reason": reason}, **kw)
            self.emit("L5_WATCHDOG_BTC5M_STOP_POST", doc)
            return (code, doc)

        if not self._post_on:
            return no(404, "STOP_POST_DISABLED")
        if not isinstance(body, (bytes, bytearray)) or not body \
                or len(body) > SP.MAX_BYTES:
            return no(400, "STOP_REQUEST_MALFORMED")
        try:
            req = json.loads(body)
        except (ValueError, TypeError):
            return no(400, "STOP_REQUEST_MALFORMED")
        ok, why = SP.shape(req)
        if not ok:
            return no(400, str(why))
        if not SP.verify(req, self._secret):
            return no(403, "STOP_REQUEST_BAD_AUTHENTICATOR")
        dig = SP.digest(req)
        now = self.clock()
        issued = SP.parse_utc(req["issued_utc"])
        if issued is None or abs((now - issued).total_seconds()) \
                > POST_MAX_SKEW_S:
            return no(403, "STOP_REQUEST_OUTSIDE_TIME_WINDOW", digest=dig)
        with self._lock:
            seen = self._nonces()
            if seen is None:
                #: replay cannot be ruled out, so nothing is accepted. The
                #: variable route is unaffected.
                return no(503, "STOP_NONCE_STORE_UNREADABLE", digest=dig)
            if req["nonce"] in seen:
                return no(409, "STOP_REQUEST_REPLAYED", digest=dig)
            seen[req["nonce"]] = req["issued_utc"]
            if len(seen) > MAX_NONCES:
                for k in sorted(seen, key=lambda n: seen[n])[
                        :len(seen) - MAX_NONCES]:
                    del seen[k]
            try:
                self.store.put(NONCE_KEY, json.dumps(
                    seen, sort_keys=True).encode())
            except BaseException as exc:                       # noqa: BLE001
                _reraise(exc)
                return no(503, "STOP_NONCE_NOT_RECORDED", digest=dig)
            durable = True
            try:
                self.store.put(STORE_KEY, json.dumps(
                    dict(req), sort_keys=True).encode())
            except BaseException as exc:                       # noqa: BLE001
                _reraise(exc)
                durable = False
            self._mem = dict(req)
        doc = {"accepted": True, "reason": None, "digest": dig,
               "campaign_id": req["campaign_id"],
               "issued_utc": req["issued_utc"], "durable": durable,
               "note": ("published in the next clean sweep's no-halt "
                        "record; the lane acknowledges it in its own log "
                        "and /status")}
        self.emit("L5_WATCHDOG_BTC5M_STOP_POST", doc)
        return (200, doc)


def from_env(store: Any, env: Optional[Mapping[str, str]] = None, *,
             emit: Optional[Callable[[str, Any], None]] = None
             ) -> Optional[StopChannel]:
    """The channel, or None when nothing configures it: no variable, no
    POST switch, and no request already accepted onto the volume."""
    e = os.environ if env is None else env
    if not str(e.get(REQUEST_ENV) or "").strip() \
            and str(e.get(POST_ENV) or "").strip() != POST_TOKEN:
        try:
            if store.get(STORE_KEY) is None:
                return None
        except BaseException as exc:                           # noqa: BLE001
            _reraise(exc)
            return None
    return StopChannel(store, e, emit=emit)


def private_port(env: Optional[Mapping[str, str]] = None
                 ) -> Tuple[Optional[int], Optional[str]]:
    """(port, None) or (None, why). The private listener's port must be a
    plain unprivileged port and must NOT be the service's main port."""
    e = os.environ if env is None else env
    raw = str(e.get(PRIVATE_PORT_ENV) or "").strip()
    if not raw:
        return (None, "PRIVATE_PORT_NOT_SET")
    if not raw.isdigit() or not 1024 <= int(raw) <= 65535:
        return (None, "PRIVATE_PORT_INVALID")
    main = str(e.get(MAIN_PORT_ENV) or "8080").strip()
    if raw.lstrip("0") == main.lstrip("0"):
        return (None, "PRIVATE_PORT_IS_THE_MAIN_PORT")
    return (int(raw), None)


def _host_only(value: Any) -> str:
    h = str(value or "").strip().lower()
    if h.startswith("["):
        return h[1:].split("]", 1)[0]
    if h.count(":") == 1:
        return h.split(":", 1)[0]
    return h


def private_origin(headers: Any, peer: Any,
                   private_domain: Optional[str] = None
                   ) -> Tuple[bool, Optional[str]]:
    """Did this request arrive privately? (ok, why-not). Never raises;
    anything that cannot be established is a refusal."""
    try:
        for h in FORWARDED_HEADERS:
            if headers.get(h) is not None:
                return (False, "FORWARDED_HEADER")
        host = _host_only(headers.get("Host"))
        if not host:
            return (False, "HOST_MISSING")
        if not (host in LOOPBACK_HOSTS
                or (host.endswith(PRIVATE_SUFFIX)
                    and len(host) > len(PRIVATE_SUFFIX))
                or (private_domain and host == private_domain)):
            return (False, "HOST_NOT_PRIVATE")
        addr = ipaddress.ip_address(str(peer).split("%", 1)[0])
        mapped = getattr(addr, "ipv4_mapped", None)
        if mapped is not None:
            addr = mapped
        if not (addr.is_loopback
                or any(addr in net for net in PRIVATE_NETS
                       if net.version == addr.version)):
            return (False, "PEER_NOT_PRIVATE")
        return (True, None)
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        return (False, "ORIGIN_UNREADABLE")


def make_private_handler(channel: StopChannel) -> Any:
    """The private listener's handler: ONE verb, ONE path. It serves no
    GET at all (nothing can be read from it), and it holds no reference to
    the store's halt record."""
    class StopPostHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "l5-stop/1"

        def do_POST(self) -> None:                     # noqa: N802
            path = self.path.split("?", 1)[0].lstrip("/")
            if path != POST_PATH:
                return self._send(404, b'{"error":"no such route"}')
            ok, why = private_origin(self.headers, self.client_address[0],
                                     channel.private_domain)
            if not ok:
                #: refused BEFORE the body is read; the connection closes
                doc = {"accepted": False,
                       "reason": "STOP_POST_NOT_PRIVATE:%s" % why}
                channel.emit("L5_WATCHDOG_BTC5M_STOP_POST", doc)
                self.close_connection = True
                return self._send(403, json.dumps(
                    doc, sort_keys=True).encode())
            try:
                n = int(self.headers.get("Content-Length") or "0")
            except (TypeError, ValueError):
                n = -1
            if n <= 0 or n > SP.MAX_BYTES:
                self.close_connection = True
                return self._send(400, b'{"error":"bad length"}')
            code, doc = channel.accept_post(self.rfile.read(n))
            return self._send(code, json.dumps(doc, sort_keys=True).encode())

        def _send(self, code: int, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a: Any) -> None:
            return

    return StopPostHandler


def serve_private(channel: StopChannel, *, port: Optional[int] = None,
                  bind: str = "0.0.0.0", background: bool = True) -> Any:
    """Start the private listener, or return None when the POST is not
    enabled. `port` defaults to the channel's configured private port.

    The bind address is the main server's (the address the lane already
    reaches this service on over the private network); what keeps the
    route private is that no public domain targets this port, plus
    `private_origin` on every request."""
    if not channel.post_enabled():
        return None
    httpd = ThreadingHTTPServer(
        (bind, channel.private_port if port is None else int(port)),
        make_private_handler(channel))
    if background:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def post_local(body: bytes, *, port: int, host: str = "127.0.0.1",
               timeout: float = 10.0) -> Tuple[int, Dict[str, Any]]:
    """Send one already-signed request to the private listener over
    loopback. For an operator shell INSIDE this container; it holds no
    secret and signs nothing."""
    conn = http.client.HTTPConnection(host, int(port), timeout=timeout)
    try:
        conn.request("POST", "/" + POST_PATH, body=body,
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        raw = resp.read()
        try:
            doc = json.loads(raw or b"{}")
        except (ValueError, TypeError):
            doc = {"raw": raw[:200].decode("utf-8", "replace")}
        return (resp.status, doc if isinstance(doc, dict) else {"doc": doc})
    finally:
        conn.close()


def main(argv: Any = None) -> int:
    """`python3 -m src.l5_btc5m_stop_channel '<signed request JSON>'`
    (or the JSON on stdin), run inside the watchdog's container."""
    args = list(sys.argv[1:] if argv is None else argv)
    text = args[0] if args else sys.stdin.read()
    port, why = private_port()
    if port is None:
        print(json.dumps({"sent": False, "reason": why}))
        return 2
    try:
        code, doc = post_local(str(text).strip().encode(), port=port)
    except OSError as exc:
        print(json.dumps({"sent": False,
                          "reason": "CONNECT_FAILED:%s" % type(exc).__name__}))
        return 2
    print(json.dumps({"sent": True, "http_status": code, "answer": doc},
                     sort_keys=True))
    return 0 if code == 200 else 1


if __name__ == "__main__":    # pragma: no cover
    sys.exit(main())
