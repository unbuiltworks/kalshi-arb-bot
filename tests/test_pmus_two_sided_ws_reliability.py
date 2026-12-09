"""Market-data socket reliability (src/pmus_two_sided_ws.py). Offline: the
`websockets` module is replaced by a scripted fake.

Production evidence, 2 Dec 2026 (bot deployment dab719b6):
  * `ws_error_frame {"error": "invalid_message"}` every ~20 s while the
    socket was idle -- the venue's answer to the client's own
    `{"heartbeat": {}}` frame, sent every IDLE_HEARTBEAT_S=20 s of idle.
    The private stream found the same on 29 Nov: the venue SDK sends only
    `subscribe` / `unsubscribe` and keeps the link alive with the
    websocket protocol's ping.
  * those error replies were counted as data frames, so they refreshed
    `last_frame_t`: a socket answering only errors never tripped the
    silent-stream reconnect and briefly passed the `fresh_bbo` "live"
    test.
  * deployment 07cb1d9f: venue closed the socket with 1001 "max
    connection age" after ~60 min; nothing was subscribed (want 0) so the
    client stayed idle -- by design -- and the heartbeat read as a fault.
"""
import asyncio
import json
import sys
import types

import pytest

from src import pmus_two_sided_ws as W


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class Closed(Exception):
    """Stands in for websockets.ConnectionClosedOK."""


class FakeSocket:
    """recv() follows a script: a dict/str is a frame, "idle" is a recv
    timeout, an Exception instance is raised. Every recv advances the
    clock by `step` seconds."""

    def __init__(self, script, clock, step=1.0, pong_ok=True):
        self.script = list(script)
        self.clock = clock
        self.step = step
        self.sent = []
        self.pings = 0
        self.pong_ok = pong_ok

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def ping(self):
        self.pings += 1
        fut = asyncio.get_running_loop().create_future()
        if self.pong_ok:
            fut.set_result(0.01)
        return fut

    async def recv(self):
        self.clock.t += self.step
        if not self.script:
            raise Closed("script exhausted")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if item == "idle":
            raise asyncio.TimeoutError()
        return json.dumps(item)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def install(monkeypatch, sockets, on_connect=None):
    """sys.modules['websockets'] whose connect() hands out `sockets` in
    order; when they run out the feed is stopped."""
    made = []

    def connect(url, **kw):
        if on_connect is not None:
            on_connect(len(made))
        if not sockets:
            raise Closed("no more sockets")
        s = sockets.pop(0)
        made.append((url, kw))
        return s
    monkeypatch.setitem(sys.modules, "websockets",
                        types.SimpleNamespace(connect=connect))
    monkeypatch.setattr(W, "ws_headers", lambda now_ms=None: {})
    real_sleep = asyncio.sleep

    async def fast_sleep(_s, *a, **k):
        await real_sleep(0)
    monkeypatch.setattr(asyncio, "sleep", fast_sleep)
    return made


def run_until_stopped(ws, sockets_left, max_rounds=50):
    """Run the socket loop; stop once the scripted sockets are used up."""
    async def main():
        task = asyncio.ensure_future(ws._run())
        for _ in range(max_rounds * 100):
            await asyncio.sleep(0)
            if not sockets_left and not ws.connected:
                ws.stop()
            if task.done():
                break
        ws.stop()
        await asyncio.wait_for(task, 5)
    asyncio.run(main())


def book(slug, bid, ask):
    return {"market_data": {"marketSlug": slug,
                            "bids": [{"px": {"value": bid}, "qty": "5"}],
                            "offers": [{"px": {"value": ask}, "qty": "5"}]}}


def mk(clock, logs):
    return W.TwoSidedWs(clock=clock,
                        log=lambda kind, **kw: logs.append((kind, kw)))


def test_idle_socket_sends_no_application_heartbeat(monkeypatch):
    """The venue answers {"heartbeat": {}} with invalid_message; only
    `subscribe` may ever be sent. Liveness uses the protocol ping."""
    clk, logs = Clock(), []
    ws = mk(clk, logs)
    ws.set_slugs(["m-1"])
    sock = FakeSocket([book("m-1", "0.40", "0.42")] + ["idle"] * 60
                      + [{"heartbeat": {}}] + ["idle"] * 5, clk, step=1.0)
    sockets = [sock]
    install(monkeypatch, sockets)
    run_until_stopped(ws, sockets)
    kinds = [set(f) for f in sock.sent]
    assert kinds and all(k == {"subscribe"} for k in kinds), sock.sent
    assert sock.pings >= 2           # protocol keep-alive instead
    with pytest.raises(RuntimeError):
        W.guard_outbound({"heartbeat": {}})


def test_error_frames_are_not_liveness(monkeypatch):
    """A socket that only answers errors is not a live market feed: it
    must not refresh last_frame_t, must not make a cached top "live", and
    must not hold off the silent-stream reconnect."""
    clk, logs = Clock(), []
    ws = mk(clk, logs)
    ws.set_slugs(["m-1"])
    err = {"error": "invalid_message"}
    # one real book, then only error replies for > SILENT_RECONNECT_S
    script = [book("m-1", "0.40", "0.42")]
    for _ in range(int(W.SILENT_RECONNECT_S // 10) + 3):
        script += ["idle"] * 9 + [err]
    # pongs never come back: nothing but data frames could prove liveness
    sock = FakeSocket(script, clk, step=1.0, pong_ok=False)
    sockets = [sock]
    install(monkeypatch, sockets)
    run_until_stopped(ws, sockets)
    st = ws.status()
    assert st["error_frames"] >= 3
    assert any(k == "ws_reconnect" and kw.get("err") == "silent_stream"
               for k, kw in logs), logs
    assert ws.frames == 1            # the book only


def test_error_frame_does_not_make_a_stale_top_fresh():
    clk, logs = Clock(), []
    ws = mk(clk, logs)
    ws.connected = True
    ws.ingest(book("m-1", "0.40", "0.42"))
    clk.t += 10.0
    assert ws.fresh_bbo("m-1") is None          # quiet: gateway
    ws.ingest({"error": "invalid_message"})
    assert ws.fresh_bbo("m-1") is None          # an error proves nothing
    assert ws.status()["error_frames"] == 1
    ws.ingest(book("m-1", "0.40", "0.42"))
    assert ws.fresh_bbo("m-1") is not None      # a real frame does


def test_pong_keeps_a_quiet_healthy_socket_open(monkeypatch):
    """A quiet market sends no frames; with the application heartbeat gone
    (and its error replies with it) the protocol pong is what says the
    link is alive. No silent-stream reconnect while pongs return."""
    clk, logs = Clock(), []
    ws = mk(clk, logs)
    ws.set_slugs(["m-1"])
    sock = FakeSocket([book("m-1", "0.40", "0.42")]
                      + ["idle"] * int(W.SILENT_RECONNECT_S * 3), clk, step=1.0)
    sockets = [sock]
    install(monkeypatch, sockets)
    run_until_stopped(ws, sockets)
    assert not any(kw.get("err") == "silent_stream" for k, kw in logs), logs
    # and a pong is not a book: the cached top is not fresh
    assert ws.fresh_bbo("m-1") is None


def test_reconnects_after_max_age_close_when_markets_are_wanted(monkeypatch):
    clk, logs = Clock(), []
    ws = mk(clk, logs)
    ws.set_slugs(["m-1", "m-2"])
    first = FakeSocket([book("m-1", "0.40", "0.42"),
                        Closed("received 1001 (going away) max connection "
                               "age")], clk)
    second = FakeSocket([book("m-1", "0.41", "0.43"), "idle"], clk)
    sockets = [first, second]
    install(monkeypatch, sockets)
    run_until_stopped(ws, sockets)
    assert ws.conn_id == 2 and ws.reconnects >= 1
    assert "1001" in str(ws.status()["last_error"]) or any(
        "1001" in str(kw.get("err")) for k, kw in logs)
    # the fresh connection re-subscribes everything wanted
    assert second.sent[0]["subscribe"]["market_slugs"] == ["m-1", "m-2"]


def test_nothing_wanted_is_reported_idle_not_failed(monkeypatch):
    """want=0 (no active market): the client does not connect, and the
    heartbeat says so instead of reading as a dead feed."""
    clk, logs = Clock(), []
    ws = mk(clk, logs)
    calls = []
    install(monkeypatch, [], on_connect=lambda n: calls.append(n))

    async def main():
        task = asyncio.ensure_future(ws._run())
        for _ in range(20):
            await asyncio.sleep(0)
        ws.stop()
        await asyncio.wait_for(task, 5)
    asyncio.run(main())
    assert calls == []
    st = ws.status()
    assert st["connected"] is False and st["idle_no_markets"] is True
