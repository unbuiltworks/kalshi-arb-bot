"""L5 hybrid shadow END TO END through the production hook as the engine
calls it: the book-update path (Engine.step_market), the fill handler
(Engine._record_fill) and the recovery decision (Engine._recover). Engine
state is built the way production builds it (Book.m entries, venue order
registry, socket memory for bbo/depth). Each scenario asserts the chosen
action and that every alternative is logged with a reason."""
import json
import socket
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_final_gate import g, S1, S2  # noqa: F401


class Ws:
    """TwoSidedWs memory as the hook reads it (no socket)."""

    def __init__(self, depth=(100, 100)):
        self.depth = depth

    def fresh_depth(self, slug):
        if self.depth is None:
            return None
        return {"bid_qty": D(self.depth[0]), "ask_qty": D(self.depth[1]),
                "source": "ws"}

    def fresh_bbo(self, slug):
        return None


@pytest.fixture
def eng(g, monkeypatch):
    e, v = g
    monkeypatch.setattr(M, "L5_HYBRID_SHADOW", True)
    v.__dict__["ws"] = Ws()
    got = []
    real = M.log

    def cap(kind, **kw):
        got.append((kind, kw))
    monkeypatch.setattr(M, "log", cap)
    return e, v, got, real


def recs(got):
    return [kw for k, kw in got if k == "L5_HYBRID_SHADOW"
            and kw.get("slug") == S1]


def names(r):
    return {a["alternative"]: a for a in r["alternatives"]}


def every_alt_reasoned(r):
    """Every alternative considered carries admissible/rejection; every
    skipped one a reason; with HOLD chosen, all are justified."""
    for a in r["alternatives"]:
        assert a["considered"] and ("rejection" in a)
        assert a["admissible"] or a["rejection"]
    for s in r["not_considered"]:
        assert s["rejection"]
    if r["chosen"] == "HOLD":
        assert r["hold_why"] and all(r["hold_why"].values())


def step(e, v, bid, ask):
    v.bid, v.ask = D(bid), D(ask)
    e.__dict__.pop("_hs_trig", None)
    try:
        e.step_market(S1)               # the book-update path
    except Exception:                   # noqa: BLE001 (engine after hook)
        pass


def hold(e, side, qty, cost):
    mk = e.b.m(S1)
    mk["pos"][side], mk["cost"][side] = str(qty), str(cost)
    return mk


# a) ---------------------------------------------------------------------
def test_a_enter_one_side_from_flat(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(R, "PER_MARKET_USD", D("0.50"))  # one leg fits
    step(e, v, "0.30", "0.70")
    r = recs(got)[0]
    n = names(r)
    assert r["cause"][0] == "initial" and r["missing_inputs"] == []
    assert n["OPEN_PAIR"] if "OPEN_PAIR" in n else True
    sk = {s["alternative"]: s["rejection"] for s in r["not_considered"]}
    assert sk["OPEN_PAIR"] == "size_zero:per_market_spend"
    assert sk["GROW"] == "not_applicable:flat"
    assert r["chosen"] in ("ENTER_YES", "ENTER_NO")
    assert n[r["chosen"]]["qty"] == 1
    every_alt_reasoned(r)


# b) ---------------------------------------------------------------------
def test_b_open_pair_from_flat(eng):
    e, v, got, _ = eng
    step(e, v, "0.30", "0.70")
    r = recs(got)[0]
    assert r["chosen"] == "OPEN_PAIR"
    op = names(r)["OPEN_PAIR"]
    assert op["price"] == {"YES": D("0.30"), "NO": D("0.30")}
    assert op["size_bound_by"] in ("base_qty", "order_clip")
    every_alt_reasoned(r)


# c) ---------------------------------------------------------------------
def test_c_grow_after_partial_fill_via_fill_handler(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(R, "PER_MARKET_USD", D("1.85"))
    hold(e, "YES", 1, "0.30")
    mk = hold(e, "NO", 2, "0.60")
    v.bid, v.ask = D("0.30"), D("0.70")
    e._hybrid_shadow(S1, mk, bbo=v.bbo(S1))  # the engine's last bbo read
    got.clear()
    oid = v.place(S1, "YES", D("0.30"), D("2"), "rn1_open")
    mk["orders"][oid] = {"side": "YES", "px": "0.30", "qty": "2",
                         "filled": "0", "open": True, "stage": "rn1_open",
                         "placed_at": time.time()}
    v.orders[oid]["filled"] = D("1")            # partial fill at the venue
    trig = e.__dict__["_hs_trig"]
    trig._t = {k: t - 1 for k, t in trig._t.items()}   # 1 s later
    e._record_fill(S1, "YES", oid, v.status(oid))   # the fill handler
    r = recs(got)[-1]
    assert r["cause"][0] == "fill" and r["pending_orders"] == 1
    assert r["locked"] and r["pos"] == {"YES": "2", "NO": "2"}
    assert r["chosen"] == "GROW_LOCKED"
    sk = {s["alternative"]: s["rejection"] for s in r["not_considered"]}
    assert sk["OPEN_PAIR"] == "size_zero:per_market_spend"
    every_alt_reasoned(r)


# d) ---------------------------------------------------------------------
def test_d_complete_profitable_lone_leg_via_recovery_decision(eng):
    e, v, got, _ = eng
    mk = hold(e, "YES", 1, "0.30")
    bbo = {"bid": D("0.48"), "ask": D("0.50")}
    e._recover(S1, mk, v.spec(S1), bbo, D("0.01"), "YES", "NO", D("1"),
               D("0.30"), None, time.time() - 5)
    r = recs(got)[-1]
    assert r["cause"][0] == "decision"
    assert r["context"]["engine_decision"] is not None
    n = names(r)
    assert r["chosen"] in ("TAKER_COMPLETE", "MAKER_COMPLETE")
    # locked payoff after the fee is positive
    assert n[r["chosen"]]["floor_full"] > 0
    every_alt_reasoned(r)


# e) ---------------------------------------------------------------------
def test_e_lock_and_grow_on_book_update(eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(R, "PER_MARKET_USD", D("0.95"))
    hold(e, "YES", 1, "0.30")
    hold(e, "NO", 1, "0.30")
    step(e, v, "0.30", "0.70")
    r = recs(got)[0]
    assert r["locked"] and r["floor_now"] == D("0.40")
    assert r["chosen"] == "GROW_LOCKED"
    every_alt_reasoned(r)


# f) ---------------------------------------------------------------------
def test_f_unattractive_opportunity_is_held_for_economic_reasons(eng):
    e, v, got, _ = eng
    step(e, v, "0.49", "0.50")
    r = recs(got)[0]
    assert r["chosen"] == "HOLD" and r["hold_kind"] == "economic_or_risk"
    n = names(r)
    assert {"ENTER_YES", "ENTER_NO", "OPEN_PAIR"} <= set(n)
    reasons = list(r["hold_why"].values())
    assert not any(str(x).startswith("missing_input") for x in reasons)
    assert all(n[k]["rejection"] in ("ev_negative",) or
               r["hold_why"][k] == "score_not_higher"
               for k in ("ENTER_YES", "ENTER_NO", "OPEN_PAIR"))
    every_alt_reasoned(r)


# missing depth ------------------------------------------------------------
def test_missing_depth_is_named_and_hold_is_not_economic(eng):
    e, v, got, _ = eng
    v.__dict__["ws"] = Ws(depth=None)
    step(e, v, "0.30", "0.70")
    r = recs(got)[0]
    assert "depth" in r["missing_inputs"]
    assert r["inputs"]["depth_bid_qty"]["status"] == "missing"
    assert r["chosen"] == "HOLD" and r["hold_kind"] == "missing_input"
    for a in r["alternatives"][1:]:
        assert a["rejection"] == "missing_input:depth"
    every_alt_reasoned(r)


def test_inputs_are_typed_never_coerced(eng):
    e, v, got, _ = eng
    step(e, v, "0.30", "0.70")
    r = recs(got)[0]
    t = r["inputs"]
    assert t["bid"]["status"] == "present"
    assert t["depth_bid_qty"] == {"status": "present", "value": D(100)}
    assert t["pos_yes"]["status"] == "zero"          # legitimate zero
    assert t["avg_cost_yes"]["status"] == "missing"  # no position
    assert t["bbo_age_s"]["status"] == "zero"
    assert t["market_status"]["value"] == "open"


def test_stale_bbo_on_fill_path_is_missing_input(eng, monkeypatch):
    e, v, got, _ = eng
    mk = e.b.m(S1)
    e.__dict__["_hs_bbo_t"] = {S1: ({"bid": D("0.30"), "ask": D("0.70")},
                                    time.monotonic() - 999)}
    e._hybrid_shadow(S1, mk, forced="fill")
    r = recs(got)[-1]
    assert "fresh_bbo" in r["missing_inputs"]
    assert r["hold_kind"] == "missing_input"


def test_hook_makes_no_network_io(eng, monkeypatch):
    e, v, got, _ = eng

    def boom(*a, **k):
        raise AssertionError("network I/O from the hybrid hook")
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    try:
        import httpx
        monkeypatch.setattr(httpx.Client, "send", boom)
        monkeypatch.setattr(httpx.AsyncClient, "send", boom)
    except ImportError:
        pass
    for n_ in ("gget", "bbo", "top_depth", "status", "request"):
        monkeypatch.setattr(type(v), n_, boom, raising=False)
    mk = hold(e, "YES", 1, "0.30")
    e._hybrid_shadow(S1, mk, bbo={"bid": D("0.30"), "ask": D("0.70")})
    e._rot_watch = ["aec-other"]
    e._hybrid_shadow_watched()
    assert recs(got) and not [k for k, _ in got
                              if k == "L5_HYBRID_SHADOW_ERROR"]


# RC3 (live 2026-12-07 02:55-03:02Z) ----------------------------------------
class WsBook(Ws):
    """Socket memory with a bbo for every slug it was subscribed to."""

    def __init__(self, books, depth=(100, 100)):
        super().__init__(depth)
        self.books = books

    def fresh_bbo(self, slug):
        b = self.books.get(slug)
        return None if b is None else {"bid": D(b[0]), "ask": D(b[1])}


def _watched(got):
    return [kw for k, kw in got if k == "L5_HYBRID_SHADOW"
            and kw["context"].get("watched")]


def test_rc3_watched_evaluated_with_full_slots_from_discovery_memory(
        eng, monkeypatch):
    """Slots full -> select() returns before rank_net/rotate, so
    _rank_watch/_rot_watch are never written. The watched shadow still
    evaluates the discovery caches' programme markets, socket memory only."""
    e, v, got, _ = eng
    hold(e, "YES", 1, "0.30")                       # S1 is the active one
    assert not getattr(e, "_rank_watch", None)
    assert not getattr(e, "_rot_watch", None)
    e._prog = {S2: (time.monotonic(), {"id": "p"}), "aec-x-none": (
        time.monotonic(), None)}
    v.__dict__["ws"] = WsBook({S2: ("0.40", "0.45")})
    e._hybrid_shadow_watched()
    w = _watched(got)
    assert [r["slug"] for r in w] == [S2]          # no-programme skipped
    r = w[0]
    assert r["context"]["watch_source"] == "reward_discovery_cache"
    assert r["inputs"]["bid"]["status"] == "present"
    assert "bbo" not in r["missing_inputs"]
    assert "depth" not in r["missing_inputs"]
    every_alt_reasoned(r)


def test_rc3_engine_watch_lists_take_precedence_and_skip_ineligible(
        eng, monkeypatch):
    e, v, got, _ = eng
    e._rank_watch = [S2, "aec-done"]
    e.b.m("aec-done")["done"] = True
    v.__dict__["ws"] = WsBook({S2: ("0.40", "0.45")})
    e._hybrid_shadow_watched()
    w = _watched(got)
    assert [(r["slug"], r["context"]["watch_source"]) for r in w] == [
        (S2, "rank_net")]


def test_rc3_watched_unsubscribed_market_names_the_reason(eng):
    from src.pmus_two_sided_ws import TwoSidedWs
    e, v, got, _ = eng
    ws = TwoSidedWs(clock=lambda: 100.0, log=lambda *a, **k: None)
    v.__dict__["ws"] = ws
    e._rot_watch = [S2]
    e._hybrid_shadow_watched()
    r = _watched(got)[0]
    assert r["missing_why"]["bbo"] == "ws:not_subscribed"
    assert r["missing_why"]["depth"].startswith(
        "ws:no_depth_seen:not_subscribed")
    assert r["hold_kind"] == "missing_input"


@pytest.mark.parametrize("prog,mk_reward,paying,want", [
    (None, None, None, "missing_input:reward:not_discovered"),
    ((0, None), None, None, "no_programme"),
    ((0, {"id": "p"}), None, None, "no_programme:not_paying_now"),
    ((0, {"id": "p"}), None, {"maxSpread": 3}, "programme_discovered_not_applied"),
    (None, {"maxSpread": 3}, None, "programme"),
])
def test_rc3_reward_state_from_discovery_memory(eng, monkeypatch, prog,
                                                mk_reward, paying, want):
    from src import pmus_sports_rewards as RW
    e, v, got, _ = eng
    monkeypatch.setattr(M, "rewards_on", lambda: True)
    monkeypatch.setattr(RW, "paying_period", lambda *a, **k: paying)
    e._prog = {} if prog is None else {S1: prog}
    mk = e.b.m(S1)
    if mk_reward:
        mk["reward"] = mk_reward
    e._hybrid_shadow(S1, mk, bbo={"bid": D("0.30"), "ask": D("0.70")})
    r = recs(got)[-1]
    assert r["context"]["reward_state"] == want
    assert ("reward" in r["missing_inputs"]) == want.startswith("missing")


def test_rc3_depth_probe_reasons_and_quiet_live_book():
    from src.pmus_two_sided_ws import TwoSidedWs
    now = [100.0]
    ws = TwoSidedWs(clock=lambda: now[0], log=lambda *a, **k: None)
    ws._want = {S1}
    assert ws.depth_probe(S1) == (None, "no_depth_seen")
    ws.connected, ws.conn_id = True, 1
    ws._top_qty = {S1: {"bid_qty": D(5), "ask_qty": D(7), "t": 100.0,
                        "conn": 1}}
    now[0] = 130.0                       # quiet book on the live socket
    d, why = ws.depth_probe(S1)
    assert why is None and d["bid_qty"] == D(5) and d["age_s"] == 30.0
    ws.conn_id = 2                       # reconnected: book reset pending
    assert ws.depth_probe(S1)[1].startswith("stale_other_connection")
    ws.connected = False
    assert ws.depth_probe(S1)[1].startswith("stale_disconnected")
    ws._top_qty[S1] = {"bid_qty": None, "ask_qty": None, "t": 130.0}
    assert ws.depth_probe(S1) == (None, "empty_levels")


def test_rc3_account_capacity_missing_carries_the_risk_reason(
        eng, monkeypatch):
    e, v, got, _ = eng
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    e._acct_risk = (time.monotonic(), {"ok": False,
                                       "reason": "ACCOUNT_RISK_SNAPSHOT_STALE"})
    e._hybrid_shadow(S1, e.b.m(S1), bbo={"bid": D("0.30"), "ask": D("0.70")})
    r = recs(got)[-1]
    assert r["missing_why"]["account_capacity"] == \
        "account_risk:ACCOUNT_RISK_SNAPSHOT_STALE"
    e.__dict__.pop("_acct_risk")
    e.__dict__.pop("_hs_trig")
    e._hybrid_shadow(S1, e.b.m(S1), bbo={"bid": D("0.31"), "ask": D("0.70")})
    assert recs(got)[-1]["missing_why"]["account_capacity"] == \
        "account_risk_not_evaluated_yet"


def test_rc3_perf_hook_median_below_1ms_with_a_large_book(eng, monkeypatch):
    """Production-sized book (2000 market records, 20 orders each) with
    every cap on: the whole-book walks (campaign unpaired, risk_report)
    are cached, so the hook's median stays below 1 ms (wall and CPU) and
    no information is dropped (every cap present, with its age)."""
    e, v, got, _ = eng
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("3"))
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    for i in range(2000):
        m = e.b.m("aec-old-%d" % i)
        m["done"] = i % 2 == 0
        m["pos"] = {"YES": "5", "NO": "3"}
        m["cost"] = {"YES": "2.5", "NO": "1.2"}
        m["orders"] = {"o%d_%d" % (i, j): {
            "side": "YES", "px": "0.5", "qty": "3", "filled": "3",
            "open": False} for j in range(20)}
    e._acct_risk = (time.monotonic(),
                    {"ok": True, "drawdown": {"capacity_usd": "10"}})
    calls = [0]
    real_rr = type(e).risk_report

    def rr(self):
        calls[0] += 1
        return real_rr(self)
    monkeypatch.setattr(type(e), "risk_report", rr)
    mk = e.b.m(S1)
    for i in range(120):
        e.__dict__.pop("_hs_trig", None)
        e._hybrid_shadow(S1, mk, forced="decision",
                         bbo={"bid": D("0.88"), "ask": D("0.89")})
    r = recs(got)[-100:]
    assert len(r) == 100
    med = sorted(x["eval_ms"] for x in r)[50]
    cpu = sorted(x["eval_cpu_ms"] for x in r)[50]
    assert med < 1.0 and cpu < 1.0, (med, cpu)
    assert calls[0] <= 3                       # cached, TTL 2 s
    caps = r[-1]["inputs"]["caps"]
    assert all(c["status"] != "missing" for c in caps.values()), caps
    for x in r:
        assert x["eval_ms"] >= x["eval_engine_ms"]


@pytest.mark.parametrize("event", ["place", "cancel", "cancel_all",
                                   "reserve", "release", "uncertain",
                                   "account_risk", "fill"])
def test_rc4_cached_risk_dropped_on_every_risk_event(eng, monkeypatch,
                                                     event):
    """RC4: the campaign-risk cache (TTL PMUS_L5_HYBRID_RISK_TTL_S) is
    dropped by every event that can move it, not only by a fill: the next
    sizing call recomputes risk_report even inside the TTL."""
    e, v, got, _ = eng
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("3"))
    calls = [0]
    real_rr = type(e).risk_report

    def rr(self):
        calls[0] += 1
        return real_rr(self)
    monkeypatch.setattr(type(e), "risk_report", rr)
    mk = e.b.m(S1)
    M.Engine._hybrid_sizing(e, S1, mk)
    M.Engine._hybrid_sizing(e, S1, mk)
    assert calls[0] == 1                       # cached inside the TTL
    M.Engine._hs_risk_dirty(e, event)
    M.Engine._hybrid_sizing(e, S1, mk)
    assert calls[0] == 2, event


def test_rc4_reservation_and_account_risk_paths_invalidate(eng, monkeypatch):
    """The real entry points (reserve_order, release_reservation) and a
    reservation written directly (fingerprint) all force a recompute."""
    e, v, got, _ = eng
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("3"))
    calls = [0]
    real_rr = type(e).risk_report

    def rr(self):
        calls[0] += 1
        return real_rr(self)
    monkeypatch.setattr(type(e), "risk_report", rr)
    mk = e.b.m(S1)
    M.Engine._hybrid_sizing(e, S1, mk)
    rid = e.reserve_order(S1, "YES", "0.5", "5", "open")
    M.Engine._hybrid_sizing(e, S1, mk)
    assert calls[0] == 2
    e.release_reservation(rid)
    M.Engine._hybrid_sizing(e, S1, mk)
    assert calls[0] == 3
    # a path that bypasses the hooks: reservation written directly
    e.b.d.setdefault("acct_reservations", {})["x"] = {
        "slug": S1, "side": "YES", "px": "0.5", "qty": "1"}
    M.Engine._hybrid_sizing(e, S1, mk)
    assert calls[0] == 4
    # a new account-risk verdict object
    e._acct_risk = (time.monotonic(), {"ok": True})
    M.Engine._hybrid_sizing(e, S1, mk)
    assert calls[0] == 5
