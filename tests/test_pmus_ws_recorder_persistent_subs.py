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
            self.subs[sub["request_id"]] = (sub["subscription_type"],
                                            list(sub["market_slugs"]))
            self.hub.max_markets = max(self.hub.max_markets,
                                       len(self.market_slugs()))
            if sub["subscription_type"] == MKT and self.hub.snapshots:
                for s in sub["market_slugs"]:
                    self.q.put_nowait(json.dumps(book(s, sub["request_id"])))
        elif "unsubscribe" in frame and not self.hub.ignore_unsubscribe:
            self.subs.pop(frame["unsubscribe"]["request_id"], None)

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
        self.max_markets = 0
        self.discoveries = []     # (sockets open at call time, thread name)
        self.backoffs = []

    def connect(self, *_a, **_k):
        hub = self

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
                 R.PERSIST_UNSUB_ENV, R.PERSIST_MAX_SESSION_ENV, "PORT"):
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
