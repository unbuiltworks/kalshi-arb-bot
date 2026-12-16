"""L5_PMUS_HTTP_KEEPALIVE (default OFF): persistent connections.

Loopback only (a local http.server on 127.0.0.1) and fakes; no venue, no
credentials. Checks: reuse, one GET retry on a stale socket, a POST is NEVER
resent, the error types callers rely on, and unset parity (urllib path).
"""
from __future__ import annotations

import http.client
import http.server
import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from src import l5_pmus_transport as T
from src import pmus_auth as Q1


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.delenv(Q1.KEEPALIVE_ENV, raising=False)
    monkeypatch.delenv(Q1.KEEPALIVE_POST_IDLE_ENV, raising=False)
    for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
              "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(k, raising=False)


class Server:
    """HTTP/1.1 keep-alive server counting connections and requests."""

    def __init__(self):
        outer = self
        self.connections, self.requests = 0, []
        self.close_after_next = False
        self.drop_next_without_reply = False
        self.status = 200

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def setup(self):
                outer.connections += 1
                super().setup()

            def log_message(self, *a):
                pass

            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                outer.requests.append((self.command, self.path, body,
                                       dict(self.headers)))
                if outer.drop_next_without_reply:
                    outer.drop_next_without_reply = False
                    self.close_connection = True
                    return
                out = json.dumps({"n": len(outer.requests)}).encode()
                self.send_response(outer.status)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                if outer.close_after_next:
                    outer.close_after_next = False
                    self.close_connection = True

            do_GET = do_POST = _do

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture()
def server():
    s = Server()
    yield s
    s.stop()


def pool(server, clock=None):
    def connect(scheme, host, port, timeout):
        return http.client.HTTPConnection("127.0.0.1", server.port,
                                          timeout=timeout)
    return Q1.KeepAlivePool(connect=connect,
                            **({"clock": clock} if clock else {}))


URL = "https://venue.invalid/v1/x?y=1"


class Sock:
    def settimeout(self, t):
        pass


def test_switch_exact_spelling_and_post_idle_bounds(monkeypatch):
    assert Q1.keepalive_on() is False
    for v in ("on", "1", "true", ""):
        monkeypatch.setenv(Q1.KEEPALIVE_ENV, v)
        assert Q1.keepalive_on() is False
    monkeypatch.setenv(Q1.KEEPALIVE_ENV, "ON")
    assert Q1.keepalive_on() is True
    for raw, want in ((None, 2.0), ("x", 2.0), ("0", 0.0), ("-3", 0.0),
                      ("99", Q1.KEEPALIVE_MAX_IDLE_S)):
        if raw is None:
            monkeypatch.delenv(Q1.KEEPALIVE_POST_IDLE_ENV, raising=False)
        else:
            monkeypatch.setenv(Q1.KEEPALIVE_POST_IDLE_ENV, raw)
        assert Q1.keepalive_post_idle_s() == want


def test_requests_reuse_one_connection(server):
    p = pool(server)
    for _ in range(5):
        assert b'"n"' in p.request("GET", URL, None, {"A": "b"}, 5)
    p.request("POST", URL, b'{"q":1}', {"Content-Type": "application/json"},
              5)
    assert server.connections == 1
    assert len(server.requests) == 6
    assert p.stats["new"] == 1 and p.stats["reused"] == 5
    m, path, body, hdrs = server.requests[-1]
    assert (m, path, body) == ("POST", "/v1/x?y=1", b'{"q":1}')
    assert hdrs["Content-Type"] == "application/json"
    assert server.requests[0][3]["User-Agent"].startswith("Python-urllib/")
    p.close_all()


def test_a_closed_idle_socket_is_dropped_before_use(server):
    """The venue closed the idle connection: it is noticed BEFORE a request
    is put on it, so even a POST goes out once, on a fresh connection."""
    p = pool(server)
    server.close_after_next = True
    p.request("GET", URL, None, {}, 5)
    time.sleep(0.2)                       # the FIN arrives
    p.request("POST", URL, b"{}", {}, 5)
    assert [r[0] for r in server.requests] == ["GET", "POST"]
    assert server.connections == 2
    assert p.stats["stale_dropped"] == 1 and p.stats["get_retries"] == 0
    p.close_all()


def test_a_get_on_a_stale_socket_is_retried_once_on_a_fresh_one(server):
    """The close was not visible beforehand (detector blind): the GET fails
    on the reused socket and is sent once more on a new connection."""
    p = pool(server)
    p._dropped = lambda conn: False
    p.request("GET", URL, None, {}, 5)
    server.drop_next_without_reply = True
    assert b'"n"' in p.request("GET", URL, None, {}, 5)
    assert p.stats["get_retries"] == 1
    assert [r[0] for r in server.requests] == ["GET", "GET", "GET"]
    assert server.connections == 2
    p.close_all()


def test_a_get_is_retried_at_most_once(server):
    p = pool(server)
    p._dropped = lambda conn: False
    p.request("GET", URL, None, {}, 5)

    class Dead:
        sock = None
        timeout = None

        def request(self, *a, **k):
            pass

        def getresponse(self):
            raise http.client.RemoteDisconnected("gone")

        def close(self):
            pass
    p._connect = lambda *a: Dead()                # the fresh one dies too
    server.drop_next_without_reply = True
    with pytest.raises(http.client.RemoteDisconnected):
        p.request("GET", URL, None, {}, 5)
    assert p.stats["get_retries"] == 1


def test_an_ambiguous_post_is_never_resent(server):
    """The request reached the server and the connection died with no
    reply: the caller gets the error (-> UNCERTAIN); exactly ONE POST was
    sent."""
    p = pool(server)
    p._dropped = lambda conn: False
    p.request("GET", URL, None, {}, 5)            # warm, reusable socket
    server.drop_next_without_reply = True
    with pytest.raises((http.client.HTTPException, OSError)) as ei:
        p.request("POST", URL, b'{"order":1}', {}, 5)
    assert not isinstance(ei.value, urllib.error.HTTPError)
    assert [r[0] for r in server.requests] == ["GET", "POST"]
    assert p.stats["get_retries"] == 0
    time.sleep(0.1)
    assert [r[0] for r in server.requests] == ["GET", "POST"]
    p.close_all()


def test_a_post_that_cannot_be_sent_is_not_resent_either():
    sent = []

    class Broken:
        sock = Sock()
        timeout = None

        def request(self, m, path, body=None, headers=None):
            sent.append(m)
            raise BrokenPipeError("x")

        def close(self):
            pass
    now = {"t": 0.0}
    p = Q1.KeepAlivePool(connect=lambda *a: Broken(), clock=lambda: now["t"],
                         dropped=lambda c: False)
    p._idle[("https", "venue.invalid", None)] = [(Broken(), 0.0)]
    with pytest.raises(urllib.error.URLError):
        p.request("POST", URL, b"{}", {}, 5)
    assert sent == ["POST"]
    assert p.stats["reused"] == 1 and p.stats["new"] == 0


def test_a_timeout_is_never_retried(server):
    p = pool(server)
    p._dropped = lambda conn: False
    p.request("GET", URL, None, {}, 5)

    class Slow:
        sock = None
        timeout = None

        def request(self, *a, **k):
            pass

        def getresponse(self):
            raise TimeoutError("timed out")

        def close(self):
            pass
    p._idle[("https", "venue.invalid", None)] = [(Slow(), p._clock())]
    Slow.sock = Sock()
    with pytest.raises(TimeoutError):
        p.request("GET", URL, None, {}, 5)
    assert p.stats["get_retries"] == 0 and p.stats["reused"] == 1


def test_a_post_does_not_use_a_socket_idle_past_its_bound(server,
                                                         monkeypatch):
    now = {"t": 100.0}
    p = pool(server, clock=lambda: now["t"])
    p.request("GET", URL, None, {}, 5)
    now["t"] += 1.0
    p.request("POST", URL, b"{}", {}, 5)          # idle 1 s <= 2 s: reused
    assert server.connections == 1
    now["t"] += 5.0
    p.request("POST", URL, b"{}", {}, 5)          # idle 5 s: a new one
    assert server.connections == 2
    monkeypatch.setenv(Q1.KEEPALIVE_POST_IDLE_ENV, "0")
    p.request("POST", URL, b"{}", {}, 5)          # 0: a POST never reuses
    assert server.connections == 3
    p.request("GET", URL, None, {}, 5)            # a GET still does
    assert server.connections == 3
    p.close_all()


def test_non_2xx_is_the_same_httperror(server):
    p = pool(server)
    server.status = 404
    with pytest.raises(urllib.error.HTTPError) as ei:
        p.request("GET", URL, None, {}, 5)
    assert ei.value.code == 404
    server.status = 429
    with pytest.raises(urllib.error.HTTPError) as ei:
        p.request("POST", URL, b"{}", {}, 5)
    assert ei.value.code == 429 and len(server.requests) == 2
    p.close_all()


def test_connect_failure_is_a_urlerror():
    def connect(*a):
        return http.client.HTTPConnection("127.0.0.1", 1, timeout=1)
    p = Q1.KeepAlivePool(connect=connect)
    with pytest.raises(urllib.error.URLError):
        p.request("GET", URL, None, {}, 1)


def test_simulated_connections_before_after(server):
    """SIMULATED on loopback: 8 preflight-like GETs open 8 connections on
    the urllib path and 1 through the pool."""
    for _ in range(8):
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/v1/x" % server.port, timeout=5) as r:
            r.read()
    before = server.connections
    p = pool(server)
    for _ in range(8):
        p.request("GET", URL, None, {}, 5)
    after = server.connections - before
    print("SIMULATED connections for 8 GETs: unset %d, ON %d"
          % (before, after))
    assert before == 8 and after == 1
    p.close_all()


# ------------------------------------------------- wiring and unset parity
class FakeResp:
    def __init__(self, body=b'{"ok": 1}'):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture()
def wires(monkeypatch):
    seen = {"urlopen": [], "pool": []}

    def urlopen(req, **kw):
        seen["urlopen"].append((req.get_method(), req.full_url, req.data,
                                kw.get("timeout")))
        return FakeResp()
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)

    class P:
        def request(self, m, url, data, headers, timeout):
            seen["pool"].append((m, url, data, timeout))
            return b'{"ok": 2}'
    monkeypatch.setattr(Q1, "KEEPALIVE_POOL", P())
    monkeypatch.setattr(Q1, "signed_headers",
                        lambda m, p: {"Content-Type": "application/json"})
    return seen


@pytest.mark.parametrize("flag", [None, "", "on", "1", "OFF"])
def test_unset_uses_the_original_urllib_path(wires, monkeypatch, flag):
    if flag is not None:
        monkeypatch.setenv(Q1.KEEPALIVE_ENV, flag)
    assert T._SignedHTTP().request("GET", "/v1/a") == {"ok": 1}
    assert T._SignedHTTP().request("POST", "/v1/orders", {"q": 1}) == {
        "ok": 1}
    assert Q1.ReadOnlyTransport().request("GET", "/v1/a") == {"ok": 1}
    assert wires["pool"] == []
    assert wires["urlopen"] == [
        ("GET", Q1.API + "/v1/a", None, 15),
        ("POST", Q1.API + "/v1/orders", b'{"q": 1}', 15),
        ("GET", Q1.API + "/v1/a", None, 15)]


def test_on_routes_the_same_request_through_the_pool(wires, monkeypatch):
    monkeypatch.setenv(Q1.KEEPALIVE_ENV, "ON")
    assert T._SignedHTTP().request("GET", "/v1/a") == {"ok": 2}
    assert T._SignedHTTP().request("POST", "/v1/orders", {"q": 1}) == {
        "ok": 2}
    assert Q1.ReadOnlyTransport().request("GET", "/v1/a") == {"ok": 2}
    assert wires["urlopen"] == []
    assert wires["pool"] == [
        ("GET", Q1.API + "/v1/a", None, 15),
        ("POST", Q1.API + "/v1/orders", b'{"q": 1}', 15),
        ("GET", Q1.API + "/v1/a", None, 15)]
    with pytest.raises(PermissionError):
        Q1.ReadOnlyTransport().request("POST", "/v1/orders", {"q": 1})


def test_public_book_wiring(wires, monkeypatch):
    from src import l5_btc5m_runner as RUN
    RUN.public_book("m")
    assert len(wires["urlopen"]) == 1 and wires["pool"] == []
    monkeypatch.setenv(Q1.KEEPALIVE_ENV, "ON")
    RUN.public_book("m")
    assert len(wires["urlopen"]) == 1
    assert wires["pool"] == [("GET", "%s/v1/market/slug/m" % RUN.GATEWAY,
                              None, 3.0)]


def test_a_proxy_in_the_environment_keeps_the_urllib_path(wires,
                                                          monkeypatch):
    monkeypatch.setenv(Q1.KEEPALIVE_ENV, "ON")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:3128")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    assert T._SignedHTTP().request("GET", "/v1/a") == {"ok": 1}
    assert wires["pool"] == [] and len(wires["urlopen"]) == 1


def test_the_transport_post_error_still_propagates(monkeypatch):
    """Through the real door: an ambiguous POST raises out of
    _SignedHTTP.request unchanged (the executor then marks UNCERTAIN)."""
    monkeypatch.setenv(Q1.KEEPALIVE_ENV, "ON")
    calls = []

    class P:
        def request(self, m, url, data, headers, timeout):
            calls.append(m)
            raise http.client.RemoteDisconnected("gone")
    monkeypatch.setattr(Q1, "KEEPALIVE_POOL", P())
    monkeypatch.setattr(Q1, "signed_headers", lambda m, p: {})
    with pytest.raises(http.client.RemoteDisconnected):
        T._SignedHTTP().request("POST", "/v1/orders", {"q": 1})
    assert calls == ["POST"]


def test_the_helper_is_read_only_unless_the_armed_door_says_so(monkeypatch):
    monkeypatch.setenv(Q1.KEEPALIVE_ENV, "ON")
    with pytest.raises(PermissionError):
        Q1.keepalive_request("POST", Q1.API + "/v1/orders", b"{}", {}, 5)
