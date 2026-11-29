"""Per-window competition lists in the schedule, and single-writer lease
fencing (2026-11-29). Tests only: no network, no orders, no money."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_campaign_chain as CC
from src import pmus_sports_two_sided as M
from src.pmus_state_lease import WriterLease
from tests.test_pmus_campaign_chain import (  # noqa: F401
    W, chain_env, chained, _hold, T0, H)
from tests.test_pmus_four_market import A, B, four  # noqa: F401
from tests.test_pmus_sports_continuous_controller import eng  # noqa: F401
from tests.test_pmus_campaign_chain_review import FakeClock


# ------------------------------------------------------------ parser
def test_scoped_windows_parse_and_report_scope():
    raw = ",".join([W(T0, T0 + H) + "@tennis",
                    W(T0 + H, T0 + 2 * H) + "@nba+nfl+nhl",
                    W(T0 + 2 * H, T0 + 3 * H)])
    ws = CC.parse_schedule_scoped(raw, 6 * H)
    assert [w[2] for w in ws] == [frozenset({"tennis"}),
                                  frozenset({"nba", "nfl", "nhl"}), None]
    # the plain parser keeps its old shape
    assert CC.parse_schedule(raw, 6 * H) == [(s, e) for s, e, _ in ws]
    assert CC.schedule_state(ws, T0 + 1, 600)["scope"] == ["tennis"]
    assert CC.schedule_state(ws, T0 + H + 1, 600)["scope"] == \
        ["nba", "nfl", "nhl"]
    assert "scope" not in CC.schedule_state(ws, T0 + 2 * H + 1, 600)


@pytest.mark.parametrize("suffix", ["@", "@tennis+", "@+nba", "@ten nis",
                                    "@nba,nfl", "@nba@nfl", "@NBA!"])
def test_malformed_scope_fails_closed(monkeypatch, suffix):
    bad = W(T0, T0 + H) + suffix
    with pytest.raises(Exception):
        CC.parse_schedule_scoped(bad, 6 * H)
    chain_env(monkeypatch, sched=bad)
    st = M.lock_state(T0 + 1)
    assert st["all"] and st["why"] == "schedule_invalid"


def test_competition_matching():
    assert CC.competition_in_scope("atp", frozenset({"tennis"}))
    assert CC.competition_in_scope("wta", frozenset({"tennis"}))
    assert not CC.competition_in_scope("nba", frozenset({"tennis"}))
    assert CC.competition_in_scope("epl", frozenset({"soccer"}))
    assert CC.competition_in_scope("nba", frozenset({"nba", "nfl"}))
    assert not CC.competition_in_scope("zzz", frozenset({"soccer"}))
    assert not CC.competition_in_scope("?", frozenset({"tennis"}))
    assert CC.competition_in_scope("anything", None)


# ------------------------------------------------------------ engine
def _sched(monkeypatch, now, scope1, scope2=""):
    chain_env(monkeypatch, sched=W(now - 3 * H, now - H) + scope1 + "," +
              W(now - H, now + H) + scope2)


def test_window_scope_restricts_new_openings_only(chained, monkeypatch):
    e, v, w1, _w2 = chained
    now = time.time()
    _sched(monkeypatch, now, "", "@tennis")          # A, B are cfb
    assert M.window_scope() == frozenset({"tennis"})
    assert e.scope_block(A) == "window_competition_not_permitted"
    assert e.final_gate(A, "YES", D("0.40"), D("1"), "rn1_open") is not None
    n = len(v.orders)
    e.place(A, "YES", D("0.40"), D("1"), "rn1_open")
    assert len(v.orders) == n                         # opening refused
    _sched(monkeypatch, now, "", "@football")
    assert e.scope_block(A) is None
    _sched(monkeypatch, now, "", "@cfb+nba")
    assert e.scope_block(A) is None
    _sched(monkeypatch, now, "", "")                  # no @: unchanged
    assert M.window_scope() is None and e.scope_block(A) is None


def test_carried_inventory_completes_after_scope_change(chained,
                                                        monkeypatch):
    """Inventory opened in a football window; the next window is tennis
    only: the risk-reducing completion (sized by completion_room) still
    passes every gate and is sent."""
    e, v, w1, _w2 = chained
    now = time.time()
    _sched(monkeypatch, now, "@football", "@tennis")
    _hold(e, A, "2", "0", "0.80", "0", w1[0] + 60)
    room = e.completion_room(A, "NO")
    assert room == D("2")
    assert e.final_gate(A, "NO", D("0.40"), room,
                        "two_sided_complete") is None
    n = len(v.orders)
    e.place(A, "NO", D("0.40"), room, "two_sided_complete")
    assert len(v.orders) == n + 1
    # still no new first leg in the carried market
    assert e.scope_block(A) == "window_competition_not_permitted"


def test_window_scope_never_widens_the_static_allowlist(chained,
                                                        monkeypatch):
    e, _v, _w1, _w2 = chained
    now = time.time()
    _sched(monkeypatch, now, "", "@cfb")
    monkeypatch.setattr(M, "STRICT_SPORTS", True)
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS", frozenset({"nba"}))
    assert e.scope_block(A) == "competition_not_permitted"
    monkeypatch.setattr(M, "OPEN_GATE_ALLOW_SPORTS", frozenset({"cfb"}))
    assert e.scope_block(A) is None


def test_crypto_is_not_scoped_by_a_window_list(chained, monkeypatch):
    e, _v, _w1, _w2 = chained
    now = time.time()
    _sched(monkeypatch, now, "", "@tennis")
    monkeypatch.setattr(M.CR, "is_crypto", lambda s: s == "aec-btc-x-y-z")
    assert e.scope_block("aec-btc-x-y-z") is None
    assert e.scope_block(A) == "window_competition_not_permitted"


# ------------------------------------------------------------ lease
def _no_flock(monkeypatch):
    """A volume shared across hosts: flock is not enforced."""
    monkeypatch.setattr(WriterLease, "_flock", lambda self: True)
    monkeypatch.setattr(WriterLease, "_unflock", lambda self: None)


def test_takeover_needs_ttl_plus_margin(tmp_path, monkeypatch):
    _no_flock(monkeypatch)
    c = FakeClock(1000.0)
    old = WriterLease(tmp_path, ttl_s=60, clock=c, heartbeat_s=10)
    new = WriterLease(tmp_path, ttl_s=60, clock=c, heartbeat_s=10)
    assert old.margin_s >= 20
    assert old.try_acquire() and old.fence() is None
    c.t += 61
    assert not old.held() and old.fence() is not None   # holder stops at TTL
    assert not new.try_acquire()                         # taker must wait
    c.t += old.margin_s
    assert new.try_acquire() and new.fence() is None


def test_margin_is_at_least_two_heartbeats(tmp_path):
    l_ = WriterLease(tmp_path, ttl_s=60, heartbeat_s=15, margin_s=1)
    assert l_.margin_s == 30


def test_stalled_process_wakes_after_takeover_sends_nothing(
        chained, monkeypatch):
    _no_flock(monkeypatch)
    e, v, w1, _w2 = chained
    sd = M.chain_ledger_path(e.b).parent
    frozen = FakeClock(time.time())                  # the stalled process
    live = FakeClock(frozen.t)
    old = WriterLease(sd, clock=frozen)
    assert old.try_acquire()
    e.lease = old
    _hold(e, A, "2", "0", "0.80", "0", w1[0] + 60)
    path = M.chain_ledger_path(e.b)
    e.chain_ledger_update({"realized_net_usd": "0",
                           "open_residual_worst_usd": "0"})
    ledger_before = path.read_text()
    # old freezes; the other process takes over after TTL + margin
    live.t += old.ttl_s + old.margin_s + 1
    new = WriterLease(sd, clock=live)
    assert new.try_acquire()
    lease_bytes = old.lease_path.read_bytes()
    # old wakes with its clock still frozen: held() alone would say yes
    assert old._held
    assert old.fence() == "fence_lease_taken_over"
    n = len(v.orders)
    for stage, side in (("two_sided_complete", "NO"), ("rn1_open", "YES")):
        e.place(A, side, D("0.40"), D("1"), stage)
    assert len(v.orders) == n                         # nothing sent
    assert not old.heartbeat()                        # refuses, no rewrite
    e.chain_ledger_update({"realized_net_usd": "999"})
    assert old.lease_path.read_bytes() == lease_bytes
    assert path.read_text() == ledger_before
    new.release()


def test_fence_runs_immediately_before_the_send(chained, monkeypatch):
    """Lease lost between the gates and the send (inside the window the
    gates do not see): the fence catches it, the reservation is released."""
    _no_flock(monkeypatch)
    e, v, w1, _w2 = chained
    sd = M.chain_ledger_path(e.b).parent
    c = FakeClock(time.time())
    old = WriterLease(sd, clock=c)
    assert old.try_acquire()
    e.lease = old
    _hold(e, A, "2", "0", "0.80", "0", w1[0] + 60)
    real_reserve = e.reserve_order

    def reserve_then_lose(*a, **k):
        rid = real_reserve(*a, **k)
        other = WriterLease(sd, clock=FakeClock(c.t + 10 ** 6))
        assert other.try_acquire()                   # taken over meanwhile
        return rid
    monkeypatch.setattr(e, "reserve_order", reserve_then_lose)
    n = len(v.orders)
    e.place(A, "NO", D("0.40"), D("1"), "two_sided_complete")
    assert len(v.orders) == n
    assert not (e.b.d.get("reservations") or {}) or all(
        r.get("state") != "reserved"
        for r in (e.b.d.get("reservations") or {}).values())


def test_cancels_stay_ungated(chained, monkeypatch):
    _no_flock(monkeypatch)
    e, v, _w1, _w2 = chained
    sd = M.chain_ledger_path(e.b).parent
    old = WriterLease(sd, clock=FakeClock(time.time()))
    assert old.try_acquire()
    e.lease = old
    WriterLease(sd, clock=FakeClock(time.time() + 10 ** 6)).try_acquire()
    assert old.fence() is not None
    called = []
    monkeypatch.setattr(e.v, "cancel", lambda *a, **k: called.append(a),
                        raising=False)
    e.v.cancel("x")
    assert called
