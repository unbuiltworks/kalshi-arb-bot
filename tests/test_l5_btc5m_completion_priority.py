"""Completion priority / extend profit guard / reservation pre-check (all
default OFF), pinned on the live 1425z state (campaign
btc5m-c99-20261215-1400z). MODELED payoffs; offline; no venue.

1425z at t>=144 s: UP 1.5 for $0.825, DOWN 2.0 for $0.745 (cost $1.57),
nothing resting; campaign room $1.6185; envelope aggregate $2.00.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_completion_priority as CP
from src import l5_btc5m_execution as X
from src import l5_persistent_mode as P
from src import l5_shared_reservation as R

from tests.test_l5_btc5m_hold_release import (          # noqa: F401
    T0, armed, live, rig)
from tests.test_l5_btc5m_execution import MARKET

QTY = {"UP": D("1.5"), "DOWN": D("2.0")}
COST = {"UP": D("0.825"), "DOWN": D("0.745")}
BASE_CAP = D("1.6185")
GROSS = D("2.00")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in CP.ALL_ENVS:
        monkeypatch.delenv(k, raising=False)


# ------------------------------------------------------------ pure arithmetic

def test_the_live_state_payoff_vector():
    w = CP.worst_vector(QTY, COST)
    assert w == {"UP": D("-0.07"), "DOWN": D("0.43")}


@pytest.mark.parametrize("px", ["0.23", "0.40", "0.54", "0.60", "0.74"])
def test_every_refused_live_completion_was_a_completion(px):
    c = CP.classify(QTY, COST, [], [("UP", D("0.5"), D(px), D("0"))])
    assert c["kind"] == CP.COMPLETION
    assert c["worst_before"] == D("-0.07")
    assert c["worst_after"] == c["worst_before"]      # never lowers the floor
    assert c["worst_if_filled"] > D("0")                  # Win-Win, MODELED


def test_completion_at_054_is_win_win_plus_016_modelled():
    c = CP.classify(QTY, COST, [], [("UP", D("0.5"), D("0.54"), D("0"))])
    assert c["payoff_if_filled"] == {"UP": D("0.16"), "DOWN": D("0.16")}


def test_heavy_side_add_and_over_gap_are_not_completions():
    assert CP.classify(QTY, COST, [], [("DOWN", D("0.5"), D("0.3"), D("0"))]
                       )["kind"] == CP.ADD
    assert CP.classify(QTY, COST, [], [("UP", D("1.0"), D("0.3"), D("0"))]
                       )["kind"] == CP.ADD
    #: our own working UP 0.5 already covers the gap
    assert CP.classify(QTY, COST, [("UP", D("0.5"), D("0.6"), D("0"))],
                       [("UP", D("0.5"), D("0.4"), D("0"))])["kind"] == CP.ADD


def test_a_completion_that_does_not_raise_the_floor_is_not_one():
    #: UP at 0.99 + fee: worst after below worst before
    c = CP.classify(QTY, COST, [], [("UP", D("0.5"), D("0.99"), D("0.05"))])
    assert c["kind"] == CP.ADD


def test_headroom():
    assert CP.completion_headroom(QTY, COST, []) == \
        D("0.5") * (D("0.96") - D("0.745") / D("2.0"))
    assert CP.completion_headroom(QTY, COST,
                                  [("UP", D("0.5"), D("0.6"), D("0"))]) == 0
    assert CP.completion_headroom({"UP": D("1"), "DOWN": D("1")},
                                  {"UP": D("0.5"), "DOWN": D("0.4")}, []) == 0


def test_priority_cap_lifts_completion_only_to_gross_and_only_within_loss():
    cap, why = CP.priority_cap(kind=CP.COMPLETION, base_cap=BASE_CAP,
                               gross_cap=GROSS, worst_after=D("0.16"),
                               others_held=D("0"), headroom=D("0"))
    assert (cap, why) == (GROSS, "LIFTED")
    #: others already fill the loss room -> no lift
    cap, why = CP.priority_cap(kind=CP.COMPLETION, base_cap=BASE_CAP,
                               gross_cap=GROSS, worst_after=D("-0.02"),
                               others_held=D("1.61"), headroom=D("0"))
    assert cap == BASE_CAP and why == "NO_LIFT:LOSS_ROOM"
    cap, _ = CP.priority_cap(kind=CP.COMPLETION, base_cap=BASE_CAP,
                             gross_cap=GROSS, worst_after=D("0.1"),
                             others_held=None, headroom=D("0"))
    assert cap == BASE_CAP
    #: never above gross even when the base is the gross
    cap, _ = CP.priority_cap(kind=CP.COMPLETION, base_cap=GROSS,
                             gross_cap=GROSS, worst_after=D("0.1"),
                             others_held=D("0"), headroom=D("0"))
    assert cap == GROSS


def test_priority_cap_only_lowers_an_add():
    for base in (D("0.5"), BASE_CAP, GROSS):
        for hr in (D("0"), D("0.29375"), D("3")):
            cap, _ = CP.priority_cap(kind=CP.ADD, base_cap=base,
                                     gross_cap=GROSS, worst_after=D("-1"),
                                     others_held=D("0"), headroom=hr)
            assert cap <= base and cap <= GROSS - hr


def test_guard_refuses_the_live_t126_extend():
    """t=126 s: UP 1.0 / DOWN 1.5 for $1.155, UP 0.5 @0.59 resting; the
    planner added DOWN 0.5 @0.24 (worst -0.155 -> -0.275)."""
    q = {"UP": D("1.0"), "DOWN": D("1.5")}
    c = {"UP": D("0.53") * D("0.5") * 2, "DOWN": D("0.625")}
    assert c["UP"] + c["DOWN"] == D("1.155")
    pend = [("UP", D("0.5"), D("0.59"), D("0"))]
    g = CP.guard_verdict(q, c, pend, [("DOWN", D("0.5"), D("0.24"), D("0"))],
                         D("0"))
    assert not g["ok"] and g["reason"] == CP.GUARD_REFUSAL
    assert D(g["detail"]["worst_before"]) == D("-0.155")
    assert D(g["detail"]["worst_after"]) == D("-0.275")
    #: the completion itself is never refused
    assert CP.guard_verdict(q, c, [], [("UP", D("0.5"), D("0.59"), D("0"))],
                            D("0"))["ok"]


def test_guard_needs_locked_profit_and_reads_retain_strictly(monkeypatch):
    q0 = {"UP": D("0"), "DOWN": D("0.5")}
    c0 = {"UP": D("0"), "DOWN": D("0.2")}
    assert CP.guard_verdict(q0, c0, [], [("DOWN", D("0.5"), D("0.3"),
                                          D("0"))], D("0"))["ok"]
    assert CP.guard_retain() == 0
    for bad in ("x", "-0.1", "1.5", "nan", ""):
        monkeypatch.setenv(CP.GUARD_RETAIN_ENV, bad)
        assert CP.guard_retain() is None
    monkeypatch.setenv(CP.GUARD_RETAIN_ENV, "0.5")
    assert CP.guard_retain() == D("0.5")
    q = {"UP": D("1"), "DOWN": D("1.5")}
    c = {"UP": D("0.5"), "DOWN": D("0.6")}
    g = CP.guard_verdict(q, c, [], [("DOWN", D("0.1"), D("0.3"), D("0"))],
                         None)
    assert not g["ok"] and g["reason"] == CP.GUARD_RETAIN_UNREADABLE


@pytest.mark.parametrize("v", ["on", "On", " ON", "ON ", "YES", "1", "true"])
def test_switches_are_exact_on(monkeypatch, v):
    for k in (CP.PRIORITY_ENV, CP.GUARD_ENV, CP.PRECHECK_ENV):
        monkeypatch.setenv(k, v)
    assert not CP.any_on()


# --------------------------------------------------- through the executor

def _envelope(monkeypatch, agg="2.00"):
    env = json.loads(__import__("os").environ[P.ENVELOPE_ENV])
    env.update(max_aggregate_usd=agg, max_per_market_usd=agg,
               max_daily_loss_usd="5.00", nonce="cpr-test-0001")
    monkeypatch.setenv(P.ENVELOPE_ENV, json.dumps(env))


def _live_1425z_state(ex):
    """The 1425z fills as ledger rows (synthetic keys), with their holds
    on the shared reservation exactly as `sync_reservation` leaves them."""
    rows = [("UP", "0.53"), ("UP", "0.53"), ("UP", "0.59"),
            ("DOWN", "0.44"), ("DOWN", "0.39"), ("DOWN", "0.24"),
            ("DOWN", "0.42")]
    inv = {"UP": [D("0"), D("0")], "DOWN": [D("0"), D("0")]}
    for i, (side, px) in enumerate(rows):
        k = "b5m-%024d" % (i + 1)
        cost = D(px) * D("0.5")
        ex._ledger["orders"][k] = {
            "client_order_id": k, "market": MARKET, "side": side,
            "price": px, "qty": "0.50", "venue_order_id": "v%d" % i,
            "state": X.FILLED, "filled_qty": "0.5", "filled_cost": str(cost),
            "created_at": (T0 + dt.timedelta(seconds=i)).isoformat(),
            "reason": "test", "slot": 0, "klass": "OPEN",
            "post_only": True}
        inv[side][0] += D("0.5")
        inv[side][1] += cost
        assert R.reserve(lane=X.STRATEGY, key=k, usd=cost, now=T0,
                         cap_usd="10")["ok"]
    ex._ledger["inventory"][MARKET] = {
        s: {"qty": str(v[0]), "cost": str(v[1])} for s, v in inv.items()}
    assert R.aggregate()["usd"] == D("1.57")


def test_executor_lifts_the_live_completion_and_not_the_extend(
        rig, monkeypatch):
    _envelope(monkeypatch)
    _live_1425z_state(rig.ex)
    monkeypatch.setenv(CP.PRIORITY_ENV, "ON")
    cap, why, ev = rig.ex._completion_priority(
        MARKET, [("UP", D("0.50"), D("0.54"), True)], BASE_CAP, T0)
    assert why is None and cap == GROSS and ev["priority"] == "LIFTED"
    assert D(ev["worst_if_filled"]) == D("0.16")
    #: the reservation itself still enforces the gross cap under its lock
    r = R.reserve(lane=X.STRATEGY, key="b5m-new", usd=D("0.27"), now=T0,
                  cap_usd=cap)
    assert r["ok"] and D(r["aggregate_usd"]) == D("1.84")
    #: the base cap (switch off) refuses exactly as live
    assert not R.reserve(lane=X.STRATEGY, key="b5m-new2", usd=D("0.20"),
                         now=T0, cap_usd=BASE_CAP)["ok"]
    #: a heavy-side extend gets no lift (and the gross cap less headroom)
    cap2, why2, ev2 = rig.ex._completion_priority(
        MARKET, [("DOWN", D("0.50"), D("0.30"), True)], BASE_CAP, T0)
    assert why2 is None and cap2 <= BASE_CAP and ev2["kind"] == CP.ADD


def test_executor_without_switches_returns_the_base_cap(rig, monkeypatch):
    _envelope(monkeypatch)
    _live_1425z_state(rig.ex)
    cap, why, _ = rig.ex._completion_priority(
        MARKET, [("UP", D("0.50"), D("0.54"), True)], BASE_CAP, T0)
    assert cap == BASE_CAP and why is None


def test_executor_guard_fails_closed_on_unreadable_state(rig, monkeypatch):
    _envelope(monkeypatch)
    _live_1425z_state(rig.ex)
    monkeypatch.setenv(CP.GUARD_ENV, "ON")
    rig.ex._ledger["inventory"][MARKET]["UP"]["qty"] = "9"   # mismatch
    cap, why, _ = rig.ex._completion_priority(
        MARKET, [("UP", D("0.50"), D("0.54"), True)], BASE_CAP, T0)
    assert cap is None and why == CP.GUARD_UNREADABLE
    #: priority alone: no lift, base cap
    monkeypatch.delenv(CP.GUARD_ENV)
    monkeypatch.setenv(CP.PRIORITY_ENV, "ON")
    cap, why, ev = rig.ex._completion_priority(
        MARKET, [("UP", D("0.50"), D("0.54"), True)], BASE_CAP, T0)
    assert cap == BASE_CAP and why is None
    assert ev["priority"] == "NO_LIFT:STATE_UNREADABLE"


def test_no_lift_when_other_holds_fill_the_loss_room(rig, monkeypatch):
    _envelope(monkeypatch)
    _live_1425z_state(rig.ex)
    monkeypatch.setenv(CP.PRIORITY_ENV, "ON")
    assert R.reserve(lane="OTHER_LANE", key="other-1", usd=D("0.40"),
                     now=T0, cap_usd="10")["ok"]
    cap, _, ev = rig.ex._completion_priority(
        MARKET, [("UP", D("0.50"), D("0.54"), True)], D("0.30"), T0)
    assert cap == D("0.30") and ev["priority"] == "NO_LIFT:LOSS_ROOM"


def test_snapshot_is_read_only(rig):
    before = open(R.path(), encoding="utf-8").read() \
        if __import__("os").path.exists(R.path()) else None
    s = R.snapshot()
    assert s["ok"]
    after = open(R.path(), encoding="utf-8").read() \
        if __import__("os").path.exists(R.path()) else None
    assert before == after


def test_place_source_order_precheck_before_claim():
    """The pre-check and guard sit after the reservation cap and before the
    single-use claim; nothing between them has a side effect."""
    import inspect
    src = inspect.getsource(X.Btc5mExecutor._place)
    i_cap = src.index("self._reservation_cap(market, now, report")
    i_cp = src.index("_CPM().any_on()")
    i_claim = src.index("AUTH.claim_btc5m_submission(")
    i_resv = src.index("RESV.reserve(lane=STRATEGY, key=coid")
    assert i_cap < i_cp < i_claim < i_resv


def test_guard_never_blocks_a_new_pair_leg_from_balanced_inventory():
    """1425z t=66.8 s: UP 0.5 / DOWN 0.5 matched at 0.95 (locked +0.025);
    the planner's MH_INIT pair legs are not same-side extends."""
    q = {"UP": D("0.5"), "DOWN": D("0.5")}
    c = {"UP": D("0.265"), "DOWN": D("0.21")}
    for leg in (("UP", D("0.5"), D("0.51"), D("0")),
                ("DOWN", D("0.5"), D("0.44"), D("0"))):
        assert CP.guard_verdict(q, c, [], [leg], D("0"))["ok"]
