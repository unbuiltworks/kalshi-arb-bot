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
  L5_WATCHDOG_BTC5M_STOP_POST=ON   an authenticated POST to this service's
  + L5_WATCHDOG_BTC5M_STOP_SECRET  existing HTTP server. The accepted
                                   request is written to the volume and
                                   re-served after a restart.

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
import json
import os
import threading
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from src import l5_btc5m_stop_protocol as SP

REQUEST_ENV = "L5_WATCHDOG_BTC5M_STOP_REQUEST"
POST_ENV = "L5_WATCHDOG_BTC5M_STOP_POST"
POST_TOKEN = "ON"
SECRET_ENV = "L5_WATCHDOG_BTC5M_STOP_SECRET"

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
        self._post_on = (str(e.get(POST_ENV) or "").strip() == POST_TOKEN
                         and self._secret is not None)
        self.post_switch_set = str(e.get(POST_ENV) or "").strip() == POST_TOKEN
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


def wrap_handler(base: Any, channel: StopChannel) -> Any:
    """`base` plus ONE POST route. Only ever called when the POST route is
    enabled; otherwise the server keeps the GET-only handler class, which
    defines no `do_POST` at all."""
    class StopPostHandler(base):                       # type: ignore[misc]
        def do_POST(self) -> None:                     # noqa: N802
            path = self.path.split("?", 1)[0].lstrip("/")
            if path != POST_PATH:
                return self._send(404, b'{"error":"no such route"}')
            try:
                n = int(self.headers.get("Content-Length") or "0")
            except (TypeError, ValueError):
                n = -1
            if n <= 0 or n > SP.MAX_BYTES:
                return self._send(400, b'{"error":"bad length"}')
            code, doc = channel.accept_post(self.rfile.read(n))
            return self._send(code, json.dumps(doc, sort_keys=True).encode())

    return StopPostHandler
