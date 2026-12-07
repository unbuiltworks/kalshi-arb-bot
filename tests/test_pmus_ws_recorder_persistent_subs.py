"""Persistent subscriptions (PMUS_WS_PERSISTENT_SUBS=1) against a fake socket.

No network, no venue, no credentials: `websockets` is replaced by an
in-process fake and gateway discovery by a scripted list.
"""
import asyncio
import json
import sys
import threading
import time
import types

import pytest

from src import pmus_ws_evidence_recorder as R

MKT = R.SUB_MARKET_DATA


def book(slug, rid, bid="0.50", qty="10", xt="2026-12-07T17:00:00Z"):
    return {"requestId": rid,
            "subscriptionType": "SUBSCRIPTION_TYPE_MARKET_DATA",
            "marketData": {"marketSlug": slug, "transactTime": xt,
                           "bids": [{"px": {"value": bid, "currency": "USD"},
                                     "qty": qty}],
                           "offers": [{"px": {"value": "0.60",
                                              "currency": "USD"},
                                       "qty": "5"}]}}


class FakeWS:
    def __init__(self, hub):
        self.hub = hub
        self.sent = []
        self.q = asyncio.Queue()
        self.subs = {}            # request_id -> (type, slugs)
        self.rejected = []
        self.live_slugs = set()   # markets held after the newest subscribe
        self.closed = False

    def market_slugs(self):
        out = set()
        for st, slugs in self.subs.values():
            if st == MKT:
                out |= set(slugs)
        return out

    async def send(self, data):
        frame = json.loads(data)
        assert set(frame) <= R.OUTBOUND_FRAME_KEYS
        self.sent.append(frame)
        if "subscribe" in frame:
            sub = frame["subscribe"]
            lim = self.hub.venue_max_subs
            if lim is not None and len(self.subs) >= lim:
                # what the venue does (seen live 2026-12-07)
                self.rejected.append(sub["request_id"])
                self.q.put_nowait(json.dumps({
                    "requestId": sub["request_id"],
                    "error": "max subscriptions per connection reached",
                    "subscriptionType": "SUBSCRIPTION_TYPE_MARKET_DATA"
                    if sub["subscription_type"] == MKT
                    else "SUBSCRIPTION_TYPE_TRADE"}))
                return
            self.hub.max_subs_seen = max(self.hub.max_subs_seen,
                                         len(self.subs) + 1)
            self.subs[sub["request_id"]] = (sub["subscription_type"],
                                            list(sub["market_slugs"]))
            self.hub.max_markets = max(self.hub.max_markets,
                                       len(self.market_slugs()))
            self.live_slugs = self.market_slugs()
            if sub["subscription_type"] == MKT and self.hub.snapshots:
                for s in sub["market_slugs"]:
                    self.q.put_nowait(json.dumps(book(s, sub["request_id"])))
        elif "unsubscribe" in frame and self.hub.unsubscribe_errors:
            self.q.put_nowait(json.dumps({"error": "invalid_message"}))
        elif "unsubscribe" in frame and not self.hub.ignore_unsubscribe:
            self.subs.pop(frame["unsubscribe"]["request_id"], None)
        elif "heartbeat" in frame and self.hub.heartbeat_errors:
            self.q.put_nowait(json.dumps({"error": "invalid_message"}))

    async def recv(self):
        item = await self.q.get()
        if isinstance(item, Exception):
            raise item
        return item

    def subscribes(self):
        return [f["subscribe"] for f in self.sent if "subscribe" in f]

    def unsubscribes(self):
        return [f["unsubscribe"]["request_id"]
                for f in self.sent if "unsubscribe" in f]

    def rid(self, slug):
        """request_id of the newest market-data subscription for slug."""
        return [r for r, (st, sl) in self.subs.items()
                if st == MKT and slug in sl][-1]


class Hub:
    def __init__(self, targets):
        self.targets = list(targets)
        self.sockets = []
        self.open = 0
        self.fail_connects = 0
        self.snapshots = True
        self.ignore_unsubscribe = False
        self.unsubscribe_errors = False
        self.heartbeat_errors = False
        self.venue_max_subs = None    # subscriptions per connection
        self.max_subs_seen = 0
        self.connect_kwargs = []
        self.max_markets = 0
        self.discoveries = []     # (sockets open at call time, thread name)
        self.backoffs = []

    def connect(self, *_a, **_k):
        hub = self
        hub.connect_kwargs.append(dict(_k))

        class Ctx:
            async def __aenter__(self):
                if hub.fail_connects > 0:
                    hub.fail_connects -= 1
                    raise OSError("connect refused (fake)")
                self.ws = FakeWS(hub)
                hub.sockets.append(self.ws)
                hub.open += 1
                return self.ws

            async def __aexit__(self, *exc):
                self.ws.closed = True
                hub.open -= 1
                return False
        return Ctx()

    def discover(self):
        self.discoveries.append((self.open, threading.current_thread().name))
        return [{"slug": s, "league": None, "why": "test",
                 "event_state": None, "prop": False, "market_meta": {}}
                for s in self.targets]

    @property
    def ws(self):
        return self.sockets[-1]


def run_scenario(monkeypatch, tmp_path, hub, script, *, seconds=1.2,
                 flag="1", cap=10, discovery_s=0.25, env=None, tick=None):
    """tick: slug to publish a fresh book for every 20 ms (a busy stream;
    the reconnect-per-cycle path only looks at its timers between frames)."""
    fake = types.ModuleType("websockets")
    fake.connect = hub.connect
    monkeypatch.setitem(sys.modules, "websockets", fake)
    for name in (R.ROLLOVER_ENV, R.ROLLOVER_SLUG_ENV, R.ROLLOVER_EXTRA_ENV,
                 R.PROTECTED_ENV, R.MARKETS_ENV, R.SERIES_ENV,
                 R.ADDON_LEAGUES_ENV, R.LADDER_MARKETS_ENV,
                 R.LADDER_ROLLING_ENV, "PMUS_MD_CAPTURE", R.PERSIST_ENV,
                 R.PERSIST_UNSUB_ENV, R.PERSIST_MAX_SESSION_ENV,
                 R.PERSIST_MAX_SUBS_ENV, R.PERSIST_CLOSE_TIMEOUT_ENV,
                 R.RAW_GZIP_ENV, R.RAW_SWEEP_TO_PCT_ENV, R.RAW_MIN_FREE_ENV,
                 "PORT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(R.ROOT_ENV, str(tmp_path))
    monkeypatch.setenv(R.KEY_ENV, "k")
    monkeypatch.setenv(R.SECRET_ENV, "s")
    monkeypatch.setenv(R.PLANNER_ENV, "rotation")
    monkeypatch.setenv(R.MAX_MARKETS_ENV, str(cap))
    monkeypatch.setenv(R.DISCOVERY_ENV, str(discovery_s))
    monkeypatch.setenv(R.STATUS_EVERY_ENV, "0")
    monkeypatch.setenv(R.STATUS_PORT_ENV, "0")
    monkeypatch.setenv(R.SHADOW_ENV, "0")
    if flag is not None:
        monkeypatch.setenv(R.PERSIST_ENV, flag)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(R, "auth_headers", lambda *a, **k: {})
    monkeypatch.setattr(R, "discover_universe", hub.discover)
    monkeypatch.setattr(R, "PERSIST_HTTP_PAD_S", 0.0)
    real_sleep = asyncio.sleep

    async def sleep(delay, *a, **k):
        if delay >= 1.0:              # the recorder's reconnect backoff
            hub.backoffs.append(delay)
            delay = 0.02
        return await real_sleep(delay, *a, **k)
    monkeypatch.setattr(asyncio, "sleep", sleep)

    async def ticker():
        n = 0
        while True:
            await real_sleep(0.02)
            n += 1
            for ws in hub.sockets:
                if not ws.closed and tick in ws.market_slugs():
                    ws.q.put_nowait(json.dumps(
                        book(tick, ws.rid(tick), qty=str(n))))

    async def main():
        task = asyncio.ensure_future(R.run(seconds / 60.0))
        bg = asyncio.ensure_future(ticker()) if tick else None
        try:
            if script is not None:
                await script(hub, real_sleep)
            return await task
        finally:
            if bg is not None:
                bg.cancel()
    assert asyncio.run(main()) == 0
    rows = []
    for p in sorted((tmp_path / "raw").glob("pmus_ws_*.jsonl")):
        rows += [json.loads(x) for x in p.read_text().splitlines()]
    return rows


def conn_lines(out, kind):
    got = []
    for line in out.splitlines():
        if line.startswith("PMUS_WS_CONN "):
            d = json.loads(line[len("PMUS_WS_CONN "):])
            if d["kind"] == kind:
                got.append(d)
    return got


def ws_slugs(rows):
    return [r["msg"]["marketData"]["marketSlug"] for r in rows
            if r["kind"] == "ws" and "marketData" in r["msg"]]


# ------------------------------------------------------------ flag gating

@pytest.mark.parametrize("flag", [None, "", "true", "yes", "0", " 1", "on"])
def test_flag_is_exact_value_only(monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv(R.PERSIST_ENV, raising=False)
    else:
        monkeypatch.setenv(R.PERSIST_ENV, flag)
    assert R.persistent_subs() is False
    monkeypatch.setenv(R.PERSIST_ENV, "1")
    assert R.persistent_subs() is True


@pytest.mark.parametrize("flag", [None, "true"])
def test_flag_off_reconnects_every_cycle_as_before(monkeypatch, tmp_path,
                                                   capsys, flag):
    hub = Hub(["a", "b", "c"])
    rows = run_scenario(monkeypatch, tmp_path, hub, None, flag=flag, tick="a")
    out = capsys.readouterr().out
    assert len(hub.sockets) >= 3
    # the old path discovers while DISCONNECTED, on the loop thread
    assert all(n == 0 for n, _ in hub.discoveries)
    assert all(d["reason"] == "rediscover"
               for d in conn_lines(out, "disconnect"))
    for ws in hub.sockets:
        subs = ws.subscribes()
        assert len(subs) == 2
        assert all(s["market_slugs"] == ["a", "b", "c"] for s in subs)
    # every finished session released exactly its own subscribe frames
    for ws in hub.sockets[:-1]:
        assert ws.unsubscribes() == [s["request_id"] for s in ws.subscribes()]
    # nothing new appears on tape or log
    assert not [r for r in rows if r["kind"] == "gap"]
    assert "PMUS_WS_GAP" not in out and "PMUS_WS_SUB" not in out
    assert "persist" not in out


# ------------------------------------------------- unchanged set: no reconnect

def test_unchanged_set_keeps_one_socket_and_discovers_while_connected(
        monkeypatch, tmp_path, capsys):
    hub = Hub(["a", "b", "c"])
    rows = run_scenario(monkeypatch, tmp_path, hub, None)
    out = capsys.readouterr().out
    assert len(hub.sockets) == 1
    assert len(conn_lines(out, "connect")) == 1
    assert len(hub.ws.subscribes()) == 2          # never resubscribed
    later = hub.discoveries[1:]
    assert len(later) >= 2
    assert all(n == 1 for n, _ in later)          # socket open during HTTP
    assert all(name.startswith("pmus-disc") for _, name in later)
    assert '"kind":"steady"' in out and '"kind":"incremental"' not in out
    # the only gap is the boot gap, written before the first frame
    kinds = [r["kind"] for r in rows if r["kind"] in ("gap", "ws")]
    assert kinds[0] == "gap" and kinds.count("gap") == 1
    gap = next(r for r in rows if r["kind"] == "gap")
    assert gap["reasons"] == ["boot"] and gap["start"] is None
    assert gap["seconds"] is None                 # unknown is not invented
    assert gap["markets"] == ["a", "b", "c"]


def test_discovery_rate_is_not_higher_than_the_reconnect_path(
        monkeypatch, tmp_path):
    off, on = Hub(["a"]), Hub(["a"])
    run_scenario(monkeypatch, tmp_path / "off", off, None, flag=None,
                 tick="a")
    run_scenario(monkeypatch, tmp_path / "on", on, None, tick="a")
    assert len(on.discoveries) <= len(off.discoveries)


def test_boot_gap_starts_at_previous_heartbeat(monkeypatch, tmp_path):
    R.heartbeat_file(tmp_path, messages=1)
    before = R.last_heartbeat_epoch(tmp_path)
    assert before is not None
    rows = run_scenario(monkeypatch, tmp_path, Hub(["a"]), None, seconds=0.4)
    gap = next(r for r in rows if r["kind"] == "gap")
    assert gap["reasons"] == ["boot"]
    assert gap["start"] is not None and gap["seconds"] >= 0
    assert gap["start"] <= gap["end"]


# ------------------------------------------------------- incremental add/remove

def test_added_market_is_subscribed_on_the_live_socket(monkeypatch, tmp_path,
                                                       capsys):
    hub = Hub(["a", "b", "c"])

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["a", "b", "d"]             # c leaves, d arrives
        await sleep(0.6)
        hub.ws.q.put_nowait(json.dumps(book("c", hub.ws.rid("c"), "0.41")))
    rows = run_scenario(monkeypatch, tmp_path, hub, script)
    out = capsys.readouterr().out
    assert len(hub.sockets) == 1                  # no reconnect
    subs = hub.ws.subscribes()
    assert [s["market_slugs"] for s in subs] == [
        ["a", "b", "c"], ["a", "b", "c"], ["d"], ["d"]]
    assert sorted(s["subscription_type"] for s in subs[2:]) == [
        R.SUB_MARKET_DATA, R.SUB_TRADE]
    assert len({s["request_id"] for s in subs}) == 4
    # default: no unsubscribe on a live socket; c keeps being recorded
    live_unsubs = [f for f in hub.ws.sent[:-4] if "unsubscribe" in f]
    assert live_unsubs == []
    got = ws_slugs(rows)
    assert "d" in got and got.count("c") == 2
    sub_lines = [json.loads(x.split(" ", 1)[1]) for x in out.splitlines()
                 if x.startswith("PMUS_WS_SUB ")]
    inc = [x for x in sub_lines if x["kind"] == "incremental"]
    assert inc and inc[0]["added"] == ["d"] and inc[0]["dead"] == 1
    assert inc[0]["on_socket"] == 4 <= inc[0]["limit"]
    assert any(x["kind"] == "first_frame" and x["slug"] == "d"
               for x in sub_lines)
    assert [r["reasons"] for r in rows if r["kind"] == "gap"] == [["boot"]]


def test_unsubscribe_releases_only_fully_dead_frames_when_enabled(
        monkeypatch, tmp_path):
    hub = Hub(["a", "b", "c"])

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["a", "b", "d"]
        await sleep(0.5)
        hub.targets = ["a", "b", "e"]             # d's own frame is now dead
        await sleep(0.5)
    run_scenario(monkeypatch, tmp_path, hub, script, seconds=1.5,
                 env={R.PERSIST_UNSUB_ENV: "1"})
    assert len(hub.sockets) == 1
    ws = hub.ws
    d_rids = [s["request_id"] for s in ws.subscribes()
              if s["market_slugs"] == ["d"]]
    e_first = next(i for i, f in enumerate(ws.sent)
                   if f.get("subscribe", {}).get("market_slugs") == ["e"])
    released = [f["unsubscribe"]["request_id"] for f in ws.sent[:e_first]
                if "unsubscribe" in f]
    assert sorted(released) == sorted(d_rids)     # release BEFORE the add
    # the a/b/c frame still carries wanted markets: it is never released
    abc = [s["request_id"] for s in ws.subscribes()
           if s["market_slugs"] == ["a", "b", "c"]]
    assert not set(abc) & set(released)


# ------------------------------------------------------------ subscription cap

def test_cap_is_never_exceeded_full_refresh_without_blind_discovery(
        monkeypatch, tmp_path, capsys):
    hub = Hub(["a", "b", "c"])

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["a", "b", "d"]
    rows = run_scenario(monkeypatch, tmp_path, hub, script, cap=3)
    out = capsys.readouterr().out
    assert hub.max_markets == 3                   # never 4 on any socket
    assert len(hub.sockets) == 2
    assert [d["reason"] for d in conn_lines(out, "disconnect")][0] == \
        "persist_refresh:cap"
    assert {tuple(s["market_slugs"]) for s in hub.sockets[1].subscribes()} \
        == {("a", "b", "d")}
    # every discovery after boot ran with a socket open
    assert all(n == 1 for n, _ in hub.discoveries[1:])
    gaps = [r for r in rows if r["kind"] == "gap"]
    assert [g["reasons"] for g in gaps] == [["boot"], ["persist_refresh:cap"]]
    assert gaps[1]["markets"] == ["a", "b", "c", "d"]
    assert gaps[1]["start"] <= gaps[1]["end"] and gaps[1]["seconds"] >= 0
    assert hub.backoffs == []                     # a refresh is not an error


def test_max_session_forces_a_bounded_refresh(monkeypatch, tmp_path, capsys):
    hub = Hub(["a"])
    run_scenario(monkeypatch, tmp_path, hub, None,
                 env={R.PERSIST_MAX_SESSION_ENV: "0.5"})
    out = capsys.readouterr().out
    assert len(hub.sockets) >= 2
    assert conn_lines(out, "disconnect")[0]["reason"] == \
        "persist_refresh:max_session"


def test_persist_decision_is_pure_and_cap_bounded():
    d = R.persist_decision({"a", "b"}, ["a", "b"], 2)
    assert d == {"add": [], "dead": [], "limit": 2, "refresh": False}
    d = R.persist_decision({"a", "b"}, ["b", "c"], 3)
    assert (d["add"], d["dead"], d["refresh"]) == (["c"], ["a"], False)
    assert R.persist_decision({"a", "b"}, ["b", "c"], 2)["refresh"] is True
    # forced windows may already put wanted above the cap, as today
    d = R.persist_decision({"a", "b", "c"}, ["a", "b", "c", "w"], 3)
    assert d["limit"] == 4 and d["refresh"] is False


# ------------------------------------------------------- rolling window boundary

def test_rollover_boundary_subscribes_next_window_without_reconnect(
        monkeypatch, tmp_path, capsys):
    hub = Hub(["a"])
    t0 = time.time()
    boundary = t0 + 0.4

    def next_boundary(now=None, period_s=None):
        now = time.time() if now is None else now
        return boundary if now < boundary else boundary + 1000

    def windows(now=None, period_s=None, ahead=1):
        now = time.time() if now is None else now
        return ["w-1", "w-2"] if now < boundary else ["w-2", "w-3"]
    monkeypatch.setattr(R, "next_window_boundary", next_boundary)
    monkeypatch.setattr(R, "rolling_window_slugs", windows)
    rows = run_scenario(monkeypatch, tmp_path, hub, None, discovery_s=100,
                        tick="a")
    out = capsys.readouterr().out
    assert len(hub.sockets) == 1                  # no reconnect at boundary
    subs = hub.ws.subscribes()
    # live + next were subscribed up front; the boundary adds only w-3
    assert subs[0]["market_slugs"] == ["a", "w-1", "w-2"]
    assert [s["market_slugs"] for s in subs[2:]] == [["w-3"], ["w-3"]]
    # the boundary (not the 100 s timer) started exactly one discovery,
    # with the socket open
    assert hub.discoveries[1:] == [(1, hub.discoveries[1][1])]
    assert len(conn_lines(out, "connect")) == 1
    assert [r["reasons"] for r in rows if r["kind"] == "gap"] == [["boot"]]


def test_flag_off_still_reconnects_at_the_boundary(monkeypatch, tmp_path):
    hub = Hub(["a"])
    boundary = time.time() + 0.4
    monkeypatch.setattr(
        R, "next_window_boundary",
        lambda now=None, period_s=None: boundary
        if (now or time.time()) < boundary else boundary + 1000)
    run_scenario(monkeypatch, tmp_path, hub, None, flag=None, discovery_s=100,
                 tick="a")
    assert len(hub.sockets) == 2


# -------------------------------------------------- real disconnects + backoff

def test_forced_disconnect_writes_gap_and_backs_off(monkeypatch, tmp_path,
                                                    capsys):
    hub = Hub(["a", "b"])

    async def script(hub, sleep):
        await sleep(0.3)
        hub.fail_connects = 2                     # two refused reconnects
        hub.sockets[0].q.put_nowait(ConnectionError("reset by peer (fake)"))
        await sleep(0.5)
    rows = run_scenario(monkeypatch, tmp_path, hub, script, seconds=1.5)
    assert len(hub.sockets) == 2
    assert hub.backoffs == [1.0, 2.0, 4.0]        # exponential, as before
    gaps = [r for r in rows if r["kind"] == "gap"]
    assert len(gaps) == 2
    g = gaps[1]
    assert g["reasons"][0].startswith("error:ConnectionError")
    assert len(g["reasons"]) == 3                 # one blind interval, 3 causes
    assert g["markets"] == ["a", "b"] and g["n_markets"] == 2
    assert g["start"] < g["disconnected_at"] <= g["connected_at"] <= g["end"]
    assert g["seconds"] > 0
    # tape order: frames, error rows, gap, then the resumed frames
    kinds = [r["kind"] for r in rows if r["kind"] in ("ws", "gap", "error")]
    i = len(kinds) - 1 - kinds[::-1].index("gap")
    assert "error" in kinds[:i] and "ws" in kinds[:i] and "ws" in kinds[i:]
    assert "error" not in kinds[i:]
    # the fresh plan was reused: no gateway read while disconnected
    assert all(n == 1 for n, _ in hub.discoveries[1:])
    assert capsys.readouterr().out.count("PMUS_WS_GAP ") == 2


def test_backoff_resets_after_a_successful_connect(monkeypatch, tmp_path):
    hub = Hub(["a"])

    async def script(hub, sleep):
        await sleep(0.2)
        hub.sockets[0].q.put_nowait(ConnectionError("one"))
        await sleep(0.3)
        hub.sockets[1].q.put_nowait(ConnectionError("two"))
        await sleep(0.3)
    run_scenario(monkeypatch, tmp_path, hub, script)
    assert len(hub.sockets) == 3
    assert hub.backoffs == [1.0, 1.0]


def test_flag_off_error_path_is_unchanged(monkeypatch, tmp_path, capsys):
    hub = Hub(["a"])

    async def script(hub, sleep):
        await sleep(0.1)
        hub.sockets[0].q.put_nowait(ConnectionError("boom"))
        await sleep(0.2)
    rows = run_scenario(monkeypatch, tmp_path, hub, script, flag=None,
                        discovery_s=100, seconds=0.6, tick="a")
    assert hub.backoffs == [1.0] and len(hub.sockets) == 2
    assert [r["kind"] for r in rows if r["kind"] in ("gap", "error")] == \
        ["error"]
    assert hub.discoveries == [(0, hub.discoveries[0][1])] * 2


# --------------------------------------------------------------------- dedup

def test_dedup_never_drops_distinct_frames():
    d = R.FrameDedup()
    f1 = book("a", "r1", "0.50", "10")
    same_other_sub = book("a", "r2", "0.50", "10")
    same_px_other_qty = book("a", "r2", "0.50", "11")
    same_book_later_time = book("a", "r2", "0.50", "10",
                                xt="2026-12-07T17:00:01Z")
    assert d.is_duplicate(*R.frame_identity(f1)) is False
    assert d.is_duplicate(*R.frame_identity(same_other_sub)) is True
    assert d.is_duplicate(*R.frame_identity(same_px_other_qty)) is False
    assert d.is_duplicate(*R.frame_identity(same_book_later_time)) is False
    assert d.dropped == 1


def test_dedup_ignores_repeats_within_one_subscription():
    d = R.FrameDedup()
    a = R.frame_identity(book("a", "r1"))
    b = R.frame_identity(book("a", "r2"))
    # the venue repeats a message on ONE stream: both are real
    assert [d.is_duplicate(*a), d.is_duplicate(*a)] == [False, False]
    # the second stream is behind by two: both of its copies are duplicates
    assert [d.is_duplicate(*b), d.is_duplicate(*b)] == [True, True]
    # a third identical message, first seen on the second stream, is new
    assert d.is_duplicate(*b) is False
    assert d.is_duplicate(*a) is True
    assert d.dropped == 3


def test_frame_identity_covers_the_whole_frame():
    s1, r1, d1 = R.frame_identity(book("a", "r1"))
    s2, r2, d2 = R.frame_identity(book("a", "r2"))
    assert (s1, r1, s2, r2) == ("a", "r1", "a", "r2") and d1 == d2
    assert R.frame_identity(book("b", "r1"))[2] != d1
    assert R.frame_identity(book("a", "r1", qty="10.0001"))[2] != d1
    trade = {"requestId": "t1", "trade": {"marketSlug": "a", "price": "0.5",
                                          "qty": "1", "tradeId": "x1"}}
    other = {"requestId": "t1", "trade": {"marketSlug": "a", "price": "0.5",
                                          "qty": "1", "tradeId": "x2"}}
    assert R.frame_identity(trade)[2] != R.frame_identity(other)[2]
    assert R.frame_slug(trade) == "a" and R.frame_slug({"heartbeat": {}}) == ""


def test_overlapping_subscriptions_are_deduplicated_on_tape(
        monkeypatch, tmp_path, capsys):
    """A venue that IGNORES unsubscribe: the released market is re-added,
    so it is carried by two subscriptions and every frame arrives twice."""
    hub = Hub(["a", "z"])
    hub.ignore_unsubscribe = True
    monkeypatch.setattr(R, "PERSIST_UNSUB_GRACE_S", 0.05)

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["z"]                       # nothing: a/z frame is live
        await sleep(0.3)
        hub.targets = ["z", "n"]
        await sleep(0.3)
        hub.targets = ["z"]                       # n's own frame -> released
        await sleep(0.3)
        hub.targets = ["z", "n"]                  # n re-added: two subs now
        await sleep(0.4)
        ws = hub.ws
        rids = [r for r, (st, sl) in ws.subs.items()
                if st == MKT and sl == ["n"]]
        assert len(rids) == 2
        for rid in rids:                          # identical, both streams
            ws.q.put_nowait(json.dumps(book("n", rid, "0.33", "7")))
        ws.q.put_nowait(json.dumps(book("n", rids[1], "0.33", "8")))
        ws.q.put_nowait(json.dumps(book("n", rids[0], "0.34", "7")))
        await sleep(0.2)
    rows = run_scenario(monkeypatch, tmp_path, hub, script, seconds=2.0,
                        env={R.PERSIST_UNSUB_ENV: "1"})
    out = capsys.readouterr().out
    assert len(hub.sockets) == 1
    n_rows = [(r["msg"]["marketData"]["bids"][0]["px"]["value"],
               r["msg"]["marketData"]["bids"][0]["qty"])
              for r in rows if r["kind"] == "ws"
              and r["msg"].get("marketData", {}).get("marketSlug") == "n"]
    assert n_rows.count(("0.33", "7")) == 1       # the duplicate was dropped
    assert ("0.33", "8") in n_rows and ("0.34", "7") in n_rows
    # frames kept arriving under the released id -> said so, once
    assert out.count('"kind":"unsubscribe_ineffective"') == 1


# ---------------------------------------------------------------- the ledger

def test_ledger_tracks_frames_and_release():
    led = R.SubLedger()
    frames = led.add(["b", "a", "c"], 2)
    assert len(frames) == 4                       # 2 chunks x (book, trade)
    assert led.on_socket() == {"a", "b", "c"}
    assert len(led.live_rids()) == 4
    assert led.releasable(["a"]) == [led.batches[1]]      # only the c chunk
    assert led.releasable(["a", "c"]) == []
    unsub = led.release(led.batches[1], 100.0)
    assert [set(f) for f in unsub] == [{"unsubscribe"}] * 2
    assert led.on_socket() == {"a", "b"}
    rid = unsub[0]["unsubscribe"]["request_id"]
    assert led.note_frame_rid(rid, 100.0 + R.PERSIST_UNSUB_GRACE_S) is None
    b = led.note_frame_rid(rid, 101.0 + R.PERSIST_UNSUB_GRACE_S)
    assert b is led.batches[1] and led.unsub_ineffective
    assert led.on_socket() == {"a", "b", "c"}     # counted against the cap
    assert led.note_frame_rid(rid, 999.0) is None
    assert led.add([], 2) == []
    led.add(["c"], 2)
    assert led.overlap_slugs() == {"c"}


def test_outbound_frames_stay_read_only(monkeypatch, tmp_path):
    hub = Hub(["a", "b"])

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["a", "c"]
    run_scenario(monkeypatch, tmp_path, hub, script,
                 env={R.PERSIST_UNSUB_ENV: "1"})
    keys = {k for ws in hub.sockets for f in ws.sent for k in f}
    assert keys <= {"subscribe", "unsubscribe", "heartbeat"}


def test_gap_is_also_marked_on_the_md_capture_tape(monkeypatch, tmp_path):
    from src import md_capture as M
    made = []
    real = M.from_env
    monkeypatch.setattr(M, "from_env",
                        lambda root: made.append(real(root)) or made[-1])
    hub = Hub(["a", "b"])

    async def script(hub, sleep):
        await sleep(0.2)
        hub.sockets[0].q.put_nowait(ConnectionError("reset (fake)"))
        await sleep(0.3)
    run_scenario(monkeypatch, tmp_path, hub, script, seconds=0.8,
                 env={"PMUS_MD_CAPTURE": "1"})
    made[0].stop()
    recs = list(M.iter_records(tmp_path / "md"))
    marks = [r["detail"] for r in recs
             if r["k"] == "session" and r["event"] == "gap"]
    assert [m["reasons"][0].split(":")[0] for m in marks] == ["boot", "error"]
    assert marks[1]["markets"] == ["a", "b"] and marks[1]["seconds"] > 0
    # the capture's own reconnect gap is still written, unchanged
    assert any(r["k"] == "gap" and r["reason"] == "reconnect" for r in recs)
    # and the frames themselves were captured, none invented in the gap
    assert sum(1 for r in recs if r["k"] == "book") == 4


# ===================================================================
# Venue subscription limit (LIVE 2026-12-07: 10 per connection; the 11th
# subscribe is answered "max subscriptions per connection reached" and
# delivers nothing), unsubscribe self-disable, idle heartbeat.

def sub_lines(out, kind=None):
    got = [json.loads(x.split(" ", 1)[1]) for x in out.splitlines()
           if x.startswith("PMUS_WS_SUB ")]
    return [x for x in got if kind is None or x["kind"] == kind]


def tagged(out, tag):
    return [json.loads(x.split(" ", 1)[1]) for x in out.splitlines()
            if x.startswith(tag + " ")]


def test_sub_frames_for_matches_subscribe_frames():
    for n, chunk in [(0, 32), (1, 32), (32, 32), (33, 32), (94, 32),
                     (160, 32), (5, None), (5, 0)]:
        slugs = [f"s{i}" for i in range(n)]
        want = len(R.subscribe_frames(slugs, chunk)) if n else 0
        assert R.sub_frames_for(n, chunk) == want
    assert R.sub_frames_for(94, 32) == 6          # the live connect burst


def test_max_subs_default_is_the_measured_venue_limit(monkeypatch):
    monkeypatch.delenv(R.PERSIST_MAX_SUBS_ENV, raising=False)
    assert R.persist_max_subs() == 10
    for bad in ("", "x", "0", "1", "-3"):
        monkeypatch.setenv(R.PERSIST_MAX_SUBS_ENV, bad)
        assert R.persist_max_subs() == 10
    monkeypatch.setenv(R.PERSIST_MAX_SUBS_ENV, "6")
    assert R.persist_max_subs() == 6


def _ledger(*batches):
    led = R.SubLedger()
    for b in batches:
        led.add(list(b), 32)
    return led


def test_slot_plan_without_unsubscribe_adds_or_refreshes():
    led = _ledger(["a", "b"], ["c"], ["d"], ["e"])          # 8 frames
    p = R.slot_plan(led, ["a", "b", "c", "d", "e", "f"], ["f"], 10, 32, False)
    assert not p["refresh"] and p["subscribe"] == ["f"]
    assert p["release"] == [] and p["fold"] == [] and p["frames_after"] == 10
    led.add(["f"], 32)                                       # 10 frames
    p = R.slot_plan(led, ["a", "g"], ["g"], 10, 32, False)
    assert p["refresh"] and p["why"] == "sub_slots"          # never an 11th
    assert p["release"] == [] and p["fold"] == []
    # the market cap is still honoured
    p = R.slot_plan(_ledger(["a", "b"]), ["a", "c"], ["c"], 10, 32, False,
                    market_limit=2)
    assert p["refresh"] and p["why"] == "cap"


def test_slot_plan_with_unsubscribe_releases_then_folds_subscribe_first():
    led = _ledger(["a", "b", "c"], ["d"], ["e"])             # 6 frames
    # d is gone: its frame is released outright. One frame pair is kept in
    # reserve, so e's frame is folded into f's -- subscribe first.
    p = R.slot_plan(led, ["a", "b", "c", "e", "f"], ["f"], 6, 32, True)
    assert [sorted(b["slugs"]) for b in p["release"]] == [["d"]]
    assert [sorted(b["slugs"]) for b in p["fold"]] == [["e"]]
    assert p["sub_first"] and not p["refresh"] and p["frames_after"] == 4
    # with room to spare nothing is folded at all
    p = R.slot_plan(led, ["a", "b", "c", "e", "f"], ["f"], 10, 32, True)
    assert p["fold"] == [] and p["frames_after"] == 6 and not p["refresh"]
    # nothing is dead and the socket is at the limit: the smallest frame
    # is folded into the new one
    led = _ledger(["a", "b", "c"], ["d"], ["e"])
    p = R.slot_plan(led, ["a", "b", "c", "d", "e", "f"], ["f"], 6, 32, True)
    assert not p["refresh"] and p["release"] == []
    assert len(p["fold"]) >= 1
    folded = set().union(*[b["slugs"] for b in p["fold"]])
    assert set(p["subscribe"]) == {"f"} | folded             # nothing lost
    assert p["on_after"] == {"a", "b", "c", "d", "e", "f"}
    assert p["frames_after"] <= 6 and p["sub_first"] is False
    # one pair below the limit there is room to subscribe BEFORE releasing
    led = _ledger(["a", "b", "c"], ["d"])                    # 4 of 6
    p = R.slot_plan(led, ["a", "b", "c", "d", "f"], ["f"], 6, 32, True)
    assert not p["refresh"] and p["sub_first"] is True
    assert [sorted(b["slugs"]) for b in p["fold"]] == [["d"]]
    assert p["subscribe"] == ["f", "d"] and p["frames_after"] == 4


def test_slot_plan_fold_sheds_dead_markets_for_the_market_cap():
    led = _ledger(["a", "b", "x", "y"], ["c"])               # x, y are dead
    want = ["a", "b", "c", "d"]
    p = R.slot_plan(led, want, ["d"], 10, 32, True, market_limit=4)
    assert not p["refresh"]
    assert p["on_after"] == set(want)                        # x, y left
    assert any({"x", "y"} <= b["slugs"] for b in p["fold"])
    # without unsubscribe the same situation is a cap refresh, as before
    p = R.slot_plan(led, want, ["d"], 10, 32, False, market_limit=4)
    assert p["refresh"] and p["why"] == "cap"


def test_venue_error_info_attribution():
    led = _ledger(["a", "b"], ["c"])
    live = led.batches[1]["rids"][0]
    now = 100.0
    sent = {"kind": "subscribe", "mono": 99.9, "kinds": {"subscribe": 99.9}}
    e = R.venue_error_info(
        {"requestId": live, "subscriptionType": "SUBSCRIPTION_TYPE_TRADE",
         "error": "max subscriptions per connection reached"}, led, sent, now)
    assert e["attributed_to"] == "subscribe" and e["markets"] == ["c"]
    assert e["max_subs_error"] and e["live_sub_frames"] == 4
    assert e["subscription_type"] == "SUBSCRIPTION_TYPE_TRADE"
    # a released id: the answer to our unsubscribe
    led.release(led.batches[1], 50.0)
    e = R.venue_error_info({"requestId": live, "error": "x"}, led, sent, now)
    assert e["attributed_to"] == "unsubscribe"
    # no id: the last frame sent, when recent
    hb = {"kind": "heartbeat", "mono": 99.5, "kinds": {"heartbeat": 99.5}}
    e = R.venue_error_info({"error": "invalid_message"}, led, hb, now)
    assert e["attributed_to"] == "heartbeat" and not e["max_subs_error"]
    assert e["last_sent_age_s"] == 0.5 and e["request_id"] is None
    # an unsubscribe among the recent frames takes the blame
    both = {"kind": "subscribe", "mono": 99.9,
            "kinds": {"unsubscribe": 99.8, "subscribe": 99.9}}
    e = R.venue_error_info({"error": "invalid_message"}, led, both, now)
    assert e["attributed_to"] == "unsubscribe"
    # nothing recent: not guessed
    old = {"kind": "heartbeat", "mono": 10.0, "kinds": {"heartbeat": 10.0}}
    e = R.venue_error_info({"error": "invalid_message"}, led, old, now)
    assert e["attributed_to"] == "unknown"
    e = R.venue_error_info({"error": {"code": 7}}, led,
                           {"kind": None, "mono": 0.0, "kinds": {}}, now)
    assert e["attributed_to"] == "unknown" and "7" in e["error"]


def test_slot_limit_refreshes_before_the_venue_can_refuse(monkeypatch,
                                                          tmp_path, capsys):
    """Default flags (no unsubscribe): the third add would be the venue's
    (limit+1)th subscription, so the session refreshes instead of sending
    it. The venue never has anything to refuse."""
    hub = Hub(["a", "b"])
    hub.venue_max_subs = 4

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["a", "b", "c"]             # 2 -> 4 frames
        await sleep(0.5)
        hub.targets = ["a", "b", "c", "d"]        # would be 6
        await sleep(0.6)
    run_scenario(monkeypatch, tmp_path, hub, script, seconds=1.6, tick="a",
                 env={R.PERSIST_MAX_SUBS_ENV: "4"})
    out = capsys.readouterr().out
    assert all(ws.rejected == [] for ws in hub.sockets)
    assert tagged(out, "PMUS_WS_VENUE_ERROR") == []
    assert hub.max_subs_seen <= 4
    assert len(hub.sockets) == 2
    assert [d["reason"] for d in conn_lines(out, "disconnect")][0] == \
        "persist_refresh:sub_slots"
    assert hub.ws.live_slugs == {"a", "b", "c", "d"}
    inc = sub_lines(out, "incremental")[0]
    assert inc["sub_slots"] == 4 and inc["max_subs"] == 4


def test_refused_subscribe_is_logged_and_refreshed_at_once(monkeypatch,
                                                           tmp_path, capsys):
    """The live failure: the venue's limit is BELOW what the recorder
    believes. The refused markets must not stay unrecorded: one reconnect
    with the wanted set, the limit is learned, and no later add is refused."""
    hub = Hub(["a", "b"])
    hub.venue_max_subs = 4                        # recorder believes 10

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["a", "b", "c"]
        await sleep(0.4)
        hub.targets = ["a", "b", "c", "d"]        # 5th/6th: refused
        await sleep(0.6)
        hub.targets = ["a", "b", "c", "d", "e"]   # 4 frames on socket 2
        await sleep(0.5)
        hub.targets = ["a", "b", "c", "d", "e", "f"]
        await sleep(0.6)
    rows = run_scenario(monkeypatch, tmp_path, hub, script, seconds=2.8,
                        tick="a")
    out = capsys.readouterr().out
    errs = tagged(out, "PMUS_WS_VENUE_ERROR")
    assert len(errs) == 1                         # exactly one refusal, ever
    e = errs[0]
    assert e["attributed_to"] == "subscribe" and e["markets"] == ["d"]
    assert e["error"] == "max subscriptions per connection reached"
    assert e["action"] == "refresh" and e["max_subs"] == 4   # learned
    assert e["request_id"] in hub.sockets[0].rejected
    reasons = [d["reason"] for d in conn_lines(out, "disconnect")]
    assert reasons[0] == "persist_refresh:sub_rejected"
    assert reasons[1] == "persist_refresh:sub_slots"         # proactive now
    assert hub.sockets[1].rejected == [] and hub.ws.rejected == []
    assert "d" in hub.sockets[1].live_slugs
    assert hub.ws.live_slugs == {"a", "b", "c", "d", "e", "f"}
    # the error frame itself is on tape, and d's data follows the refresh
    assert any(r["kind"] == "ws" and "error" in r["msg"] for r in rows)
    assert "d" in ws_slugs(rows)
    assert hub.backoffs == []


def test_refusal_in_the_connect_burst_alarms_without_a_reconnect_loop(
        monkeypatch, tmp_path, capsys):
    hub = Hub(["a", "b", "c"])
    hub.venue_max_subs = 1                        # even the burst is refused
    run_scenario(monkeypatch, tmp_path, hub, None, seconds=0.9, tick="a")
    out = capsys.readouterr().out
    assert len(hub.sockets) == 1
    errs = tagged(out, "PMUS_WS_VENUE_ERROR")
    assert errs and errs[0]["initial_batch"] and \
        errs[0]["action"] == "alarm_only"


def test_connect_burst_is_packed_to_fit_the_slot_limit(monkeypatch, tmp_path,
                                                       capsys):
    hub = Hub([f"m{i}" for i in range(9)])
    run_scenario(monkeypatch, tmp_path, hub, None, seconds=0.4, cap=20,
                 env={R.SUB_CHUNK_ENV: "2", R.PERSIST_MAX_SUBS_ENV: "4"})
    out = capsys.readouterr().out
    assert len(hub.ws.subscribes()) == 4          # not the 10 chunk=2 gives
    assert hub.ws.live_slugs == set(hub.targets)
    assert '"persist_chunk_raised"' in out
    # and with the flag off the chunking is exactly what it was
    hub2 = Hub([f"m{i}" for i in range(9)])
    run_scenario(monkeypatch, tmp_path, hub2, None, seconds=0.3, cap=20,
                 flag=None, env={R.SUB_CHUNK_ENV: "2"})
    assert len(hub2.sockets[0].subscribes()) == 10


def test_unsubscribe_keeps_one_socket_through_many_windows(monkeypatch,
                                                           tmp_path, capsys):
    """PMUS_WS_PERSIST_UNSUB=1 against a venue that honours unsubscribe: a
    rolling market every cycle, far more subscribe frames than the limit
    over the session, ONE socket, nothing refused."""
    hub = Hub(["a", "b", "w0"])
    hub.venue_max_subs = 6

    async def script(hub, sleep):
        for i in range(1, 9):
            await sleep(0.3)
            hub.targets = ["a", "b", f"w{i - 1}", f"w{i}"]
        await sleep(0.4)
    rows = run_scenario(monkeypatch, tmp_path, hub, script, seconds=3.2,
                        tick="a", discovery_s=0.1,
                        env={R.PERSIST_UNSUB_ENV: "1",
                             R.PERSIST_MAX_SUBS_ENV: "6"})
    out = capsys.readouterr().out
    assert len(hub.sockets) == 1                  # no refresh at all
    ws = hub.ws
    assert ws.rejected == [] and hub.max_subs_seen <= 6
    assert len(ws.subscribes()) > 6               # impossible without unsub
    assert tagged(out, "PMUS_WS_VENUE_ERROR") == []
    assert not [a for a in tagged(out, "PMUS_WS_ALARM")
                if a["kind"].startswith("unsubscribe")]
    assert sub_lines(out, "unsub_verified")       # the proof line
    assert {"a", "b", "w7", "w8"} <= ws.live_slugs
    # dead windows left the socket (w0 shares the connect frame with a and
    # b, which are wanted: it goes when that frame is folded or at the cap)
    assert not ws.live_slugs & {"w1", "w2", "w3", "w4"}
    last = [x for x in sub_lines(out) if "sub_slots" in x][-1]
    assert last["sub_slots"] <= 6 and last["refreshes"] == 0
    assert [r["reasons"] for r in rows if r["kind"] == "gap"] == [["boot"]]
    got = ws_slugs(rows)
    assert all(f"w{i}" in got for i in range(9))  # every window recorded


def test_unsubscribe_error_disables_it_and_falls_back(monkeypatch, tmp_path,
                                                      capsys):
    """Unsubscribe is unverified on this venue: its first error ends its
    use for the rest of the process; the recorder carries on by refresh."""
    hub = Hub(["a", "b", "c"])
    hub.unsubscribe_errors = True                 # and nothing is freed

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["a", "b", "d"]
        await sleep(0.4)
        hub.targets = ["a", "b", "e"]             # d's frame is released
        await sleep(0.4)
        hub.targets = ["a", "b", "f"]             # would release e's frame
        await sleep(0.4)
    run_scenario(monkeypatch, tmp_path, hub, script, seconds=1.8, tick="a",
                 env={R.PERSIST_UNSUB_ENV: "1"})
    out = capsys.readouterr().out
    alarms = [a for a in tagged(out, "PMUS_WS_ALARM")
              if a["kind"] == "unsubscribe_disabled"]
    assert len(alarms) == 1 and "invalid_message" in alarms[0]["why"]
    errs = tagged(out, "PMUS_WS_VENUE_ERROR")
    assert errs[0]["attributed_to"] == "unsubscribe"
    assert errs[0]["action"] == "unsubscribe_disabled"
    ws = hub.sockets[0]
    f_first = next(i for i, f in enumerate(ws.sent)
                   if f.get("subscribe", {}).get("market_slugs") == ["f"])
    live_unsubs = [f for f in ws.sent[:f_first + 1] if "unsubscribe" in f]
    assert len(live_unsubs) == 2                  # d's pair, never e's
    assert len(hub.sockets) == 1
    last = [x for x in sub_lines(out) if "sub_slots" in x][-1]
    assert last["unsub_disabled"] and last["sub_slots"] == 8  # d counts again


def test_unsubscribe_that_frees_nothing_is_detected_by_the_refusal(
        monkeypatch, tmp_path, capsys):
    hub = Hub(["a", "b", "w0"])
    hub.venue_max_subs = 4
    hub.ignore_unsubscribe = True                 # silent, frees no slot

    async def script(hub, sleep):
        for i in range(1, 5):
            await sleep(0.35)
            hub.targets = ["a", "b", f"w{i}"]
        await sleep(0.4)
    run_scenario(monkeypatch, tmp_path, hub, script, seconds=2.4, tick="a",
                 discovery_s=0.1, env={R.PERSIST_UNSUB_ENV: "1",
                                       R.PERSIST_MAX_SUBS_ENV: "4"})
    out = capsys.readouterr().out
    alarms = [a for a in tagged(out, "PMUS_WS_ALARM")
              if a["kind"] == "unsubscribe_disabled"]
    assert len(alarms) == 1 and "did not free a slot" in alarms[0]["why"]
    reasons = [d["reason"] for d in conn_lines(out, "disconnect")]
    assert reasons[0] == "persist_refresh:sub_rejected"
    assert set(reasons[1:]) <= {"persist_refresh:sub_slots", "rediscover"}
    # after the fallback nothing is refused again and nothing is released
    assert sum(len(ws.rejected) for ws in hub.sockets[1:]) == 0
    for ws in hub.sockets[1:-1]:
        n = len(ws.subscribes())
        assert [f for f in ws.sent[:-n] if "unsubscribe" in f] == []
    assert "w4" in hub.ws.live_slugs


def test_busy_socket_never_sends_the_idle_heartbeat(monkeypatch, tmp_path):
    """A timer wake-up on a busy socket is not idleness (the live source of
    {"error":"invalid_message"}); a silent socket still gets its keep-alive."""
    monkeypatch.setattr(R, "PERSIST_IDLE_S", 0.15)
    monkeypatch.setattr(R, "IDLE_HEARTBEAT_S", 0.0)
    busy = Hub(["a", "b"])
    run_scenario(monkeypatch, tmp_path, busy, None, seconds=1.2, tick="a",
                 discovery_s=0.1)
    assert len(busy.discoveries) >= 5             # many wake-ups happened
    assert [f for f in busy.ws.sent if "heartbeat" in f] == []
    quiet = Hub(["a", "b"])
    quiet.snapshots = False
    run_scenario(monkeypatch, tmp_path, quiet, None, seconds=1.2,
                 discovery_s=0.1)
    assert [f for f in quiet.ws.sent if "heartbeat" in f]


def test_refused_heartbeat_is_logged_and_not_repeated(monkeypatch, tmp_path,
                                                      capsys):
    monkeypatch.setattr(R, "PERSIST_IDLE_S", 0.1)
    monkeypatch.setattr(R, "IDLE_HEARTBEAT_S", 0.0)
    hub = Hub(["a", "b"])
    hub.snapshots = False
    hub.heartbeat_errors = True
    run_scenario(monkeypatch, tmp_path, hub, None, seconds=1.2,
                 discovery_s=0.1)
    out = capsys.readouterr().out
    assert len([f for f in hub.ws.sent if "heartbeat" in f]) == 1
    errs = tagged(out, "PMUS_WS_VENUE_ERROR")
    assert len(errs) == 1 and errs[0]["attributed_to"] == "heartbeat"
    assert errs[0]["action"] == "client_heartbeat_disabled"
    assert errs[0]["error"] == "invalid_message"
    assert len(hub.sockets) == 1                  # costs no connection


def test_close_timeout_only_in_persistent_mode(monkeypatch, tmp_path):
    on = Hub(["a"])
    run_scenario(monkeypatch, tmp_path, on, None, seconds=0.3)
    assert on.connect_kwargs[0]["close_timeout"] == 2.0
    off = Hub(["a"])
    run_scenario(monkeypatch, tmp_path, off, None, seconds=0.3, flag=None)
    assert all("close_timeout" not in k for k in off.connect_kwargs)


def test_dead_markets_at_the_cap_are_shed_without_a_reconnect(monkeypatch,
                                                              tmp_path,
                                                              capsys):
    """The live cap refresh (56 dead of 160): with unsubscribe the frame
    carrying the dead market is folded on the open socket instead."""
    hub = Hub(["a", "b", "c"])

    async def script(hub, sleep):
        await sleep(0.1)
        hub.targets = ["a", "b", "d"]
        await sleep(0.6)
    rows = run_scenario(monkeypatch, tmp_path, hub, script, cap=3, tick="a",
                        env={R.PERSIST_UNSUB_ENV: "1"})
    out = capsys.readouterr().out
    assert len(hub.sockets) == 1
    assert conn_lines(out, "disconnect")[0]["reason"] != "persist_refresh:cap"
    inc = sub_lines(out, "incremental")[0]
    assert inc["on_socket"] == 3 and inc["dead"] == 0
    assert inc["folded_frames"] == 2 and inc["resubscribed"] == 2
    assert [r["reasons"] for r in rows if r["kind"] == "gap"] == [["boot"]]
    assert "d" in ws_slugs(rows)
