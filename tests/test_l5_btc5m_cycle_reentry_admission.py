"""WINWIN_SURPLUS_REENTRY_V1 on the exact immediate-IOC package (offline).

The admission harness, its six scenarios and its grader are used unchanged.
Simulated fills and a zero maker fee: mechanism evidence only, never evidence
of profit. The rule is a separate opt-in setting; with it absent the package
is the chronological limit of four (tests/test_l5_btc5m_cycle_reentry_default.py).
"""
import contextlib
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_cycle_admission as CA
from tests.l5_btc5m_inventory_first_admission import lane_env
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package

UP, DOWN = "UP", "DOWN"
FLAG = "--cycle-winwin-reentry"


def reentry_package(n="2"):
    return _package(CA.ARGS + [FLAG, str(n)])


def reentry_env(n="2"):
    env = lane_env(reentry_package(n)["arm_set"])
    assert env[X.CYCLE_REENTRY_ENV] == str(n)
    assert X.position_cycle_fault(env, arming=True) is None
    return env


@contextlib.contextmanager
def recording():
    """The unchanged `A.run_scenario`, with the durable rows, the step
    reports' planner traces and the session report kept beside each run."""
    real = A.run_scenario
    kept = {}

    def run_scenario(env, name, points, **kw):
        user, user_prepare = kw.pop("inspect", None), kw.pop("prepare", None)
        traces = []

        def prepare(sim):
            step = sim.ex.step

            def traced(**k):
                rep = step(**k)
                traces.append(dict(rep.get("winwin") or {}, t=k.get("t_in_window_s")))
                return rep
            sim.ex.step = traced
            if user_prepare is not None:
                user_prepare(sim)

        def inspect(sim, out):
            kept[name] = {
                "rows": [dict(r, client_order_id=c) for c, r in sorted(
                    sim.ex._ledger["orders"].items(),
                    key=lambda kv: (str(kv[1].get("created_at")), kv[0]))],
                "traces": traces,
                "report": [e for e in sim.session.events
                           if e["kind"] == "L5_BTC5M_SESSION_REPORT"],
                "counts": X.cycle_window_counts(sim.ex._ledger["orders"], A_market(sim)),
                "reentry": X.cycle_reentry_counts(sim.ex._ledger["orders"], A_market(sim)),
                "live": len(sim.ex.live_orders())}
            if user is not None:
                user(sim, out)
        return real(env, name, points, inspect=inspect, prepare=prepare, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(A, "run_scenario", run_scenario)
        yield kept


def A_market(sim):
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    return F.M0


def gap_of(o):
    return D(o["inv_before"][DOWN if o["side"] == UP else UP]) - D(o["inv_before"][o["side"]])


def marked(rows):
    return [r for r in rows if r.get(X.CYCLE_REENTRY_KEY)]


@pytest.fixture(scope="module")
def two():
    with recording() as kept:
        out = A.simulate_admission(reentry_env("2"), conservative_headroom="1.00")
    return out, kept


def test_all_six_on_reentry_package(two):
    out, _ = two
    assert out["ok"] and not out["reservation_refusals"], out["failures"]
    assert out["capabilities"] == {c: "PASS" for c in A.CAPS}
    # the per-run assertions of test_all_six_capabilities_on_exact_package
    for name, run in out["runs"].items():
        assert run["preflight"] == "PASSED" and run["reconcile"]["qty_match"]
        assert not run["refusals"] and run["maker_only"]
        orders = run["orders"]
        assert len([o for o in orders if not o["post_only"]]) <= 1
        for i, o in enumerate(orders):
            assert o["t"] < 270
            other = "DOWN" if o["side"] == "UP" else "UP"
            gap = D(o["inv_before"][other]) - D(o["inv_before"][o["side"]])
            if not o["post_only"]:
                assert o["reason"] == X.TAKER_OPEN_COMPLETE_REASON and o["t"] <= 120
                assert D(o["qty"]) <= gap and D(o["inv_before"][o["side"]]) == 0
            if o["t"] >= 210:
                assert D(o["qty"]) <= gap
        assert sum(1 for o in orders if o["post_only"] and D(o["qty"]) > D(
            o["inv_before"]["DOWN" if o["side"] == "UP" else "UP"])
            - D(o["inv_before"][o["side"]])) <= 4
        assert len(orders) <= 4 + X.CYCLE_REDUCING_SEND_BUDGET + X.CYCLE_TAKER_SEND_LIMIT
        if name in A.REQUIRED_IN["f_reaccumulate_after_rebalance"]:
            assert run["capabilities"]["f_reaccumulate_after_rebalance"]
            seen = False
            for o in orders:
                q = list(map(D, o["inv_before"].values()))
                if seen and min(q) > 0 and q[0] == q[1] and o["post_only"]:
                    break
                if 0 < min(q) < max(q) and D(o["inv_before"][o["side"]]) == min(q):
                    seen = True
            else:
                pytest.fail(name + " never resumed after matching")
    assert not out["runs"]["stranded_mild"]["recovery_check"]["ok"]


def test_every_send_past_the_fourth_is_a_cover_or_one_marked_reentry(two):
    out, kept = two
    assert {n: len(r["orders"]) for n, r in out["runs"].items()} == {
        "oscillating": 6, "oscillating_fast": 7, "stranded": 4, "stranded_mild": 4,
        "falling": 4, "reversals": 8}
    for name, run in out["runs"].items():
        orders, rows = run["orders"], kept[name]["rows"]
        re_rows = marked(rows)
        assert len(orders) <= 4 + X.CYCLE_REDUCING_SEND_BUDGET == 10
        assert len(re_rows) <= 2 and kept[name]["reentry"]["sent"] == len(re_rows)
        assert kept[name]["counts"][X.CYCLE_RISK] <= X.CYCLE_REENTRY_NEW_RISK_SENDS == 4
        assert kept[name]["reentry"]["stake_usd"] <= X.CYCLE_REENTRY_WINDOW_USD
        assert [o["t"] for o in orders] == sorted(o["t"] for o in orders)
        beyond = [o for o in orders[4:] if D(o["qty"]) > gap_of(o)]
        # everything else past the fourth is a cover never above the gap
        assert len(beyond) == len(re_rows), (name, beyond)
        for o, row in zip(beyond, re_rows):
            q = o["inv_before"]
            assert o["post_only"] is True and D(o["qty"]) == D(".01") == X.CYCLE_REENTRY_QTY
            assert D(q[UP]) == D(q[DOWN]) > 0 and o["t"] < X.CYCLE_ADD_STOP_S
            assert (row["side"], D(row["price"]), D(row["qty"])) == (
                o["side"], D(o["price"]), D(o["qty"]))
            assert row[X.CYCLE_CLASS_KEY] == X.CYCLE_RISK and row["post_only"] is True
            floor, stake = D(row[X.CYCLE_REENTRY_FLOOR_KEY]), D(row[X.CYCLE_REENTRY_STAKE_KEY])
            assert floor > 0 and stake == D(o["qty"]) * D(o["price"])
            assert stake <= floor / 2
        # a filled re-entry is covered by ONE maker order of exactly its gap
        for i, o in enumerate(orders[4:], 4):
            if o in beyond:
                continue
            assert o["post_only"] is True and D(o["qty"]) == gap_of(o) == D(".01")
        # the session report states what the rule did, from the rows
        (rep,) = kept[name]["report"]
        doc = rep["winwin_reentry"]
        assert doc["policy"] == "WINWIN_SURPLUS_REENTRY_V1" and doc["setting"] == "2"
        assert doc["sent"] == len(re_rows) and doc["sends"] == len(orders)
        assert doc["bounds"] == {"per_window": 2, "new_risk_sends": 4, "sends": 10,
                                 "window_usd": "0.02"}
        assert not kept[name]["live"]
    # no opening pair, no balanced Win-Win position: nothing changes
    for name in ("stranded", "stranded_mild", "falling"):
        assert not marked(kept[name]["rows"])
    final = {n: (r["reconcile"]["payoff_if_up_usd"], r["reconcile"]["payoff_if_down_usd"],
                 r["reconcile"]["fees_usd"]) for n, r in out["runs"].items()}
    assert final == {
        "oscillating": ("0.0100", "0.0100", "0"), "oscillating_fast": ("0.0114", "0.0114", "0"),
        "stranded": ("0.2600", "-0.2400", "0"), "stranded_mild": ("0.2600", "-0.2400", "0"),
        "falling": ("0.1600", "-0.3400", "0"), "reversals": ("0.0111", "0.0111", "0")}
    # the planner trace names the state on every step
    states = {t.get("reentry_state") for t in kept["reversals"]["traces"] if "reentry_state" in t}
    assert "ELIGIBLE" in states and "REENTRY_NOT_PAST_FOURTH" in states
    assert any(t.get("why") == "WINWIN_REENTRY" for t in kept["reversals"]["traces"])


def test_one_reentry_cannot_reaccumulate_in_reversals():
    """Why the package value is 2: in `reversals` sends 1-4 are the opening,
    the crossing order and its maker re-send, so the add is the fifth, its
    cover the sixth and re-accumulation needs a seventh, the second re-entry."""
    with recording() as kept:
        out = A.simulate_admission(reentry_env("1"), conservative_headroom="1.00")
    assert out["capabilities"] == dict({c: "PASS" for c in A.CAPS},
                                       f_reaccumulate_after_rebalance="FAIL")
    assert out["failures"] == ["f_reaccumulate_after_rebalance"]
    assert not out["runs"]["reversals"]["capabilities"]["f_reaccumulate_after_rebalance"]
    assert out["runs"]["oscillating_fast"]["capabilities"]["f_reaccumulate_after_rebalance"]
    for name, run in out["runs"].items():
        assert not run["refusals"] and len(marked(kept[name]["rows"])) <= 1
        assert len(run["orders"]) <= 10
    assert len(out["runs"]["reversals"]["orders"]) == 6


@pytest.mark.parametrize("reverse", [False, True])
def test_nothing_is_sent_after_a_filled_crossing_order(tmp_path, monkeypatch, reverse):
    """The unchanged arrival run, on the re-entry package: the crossing order
    fills completely, the pair ends at -0.025 and no order follows it."""
    env = reentry_env("2")
    monkeypatch.setattr(CA, "proposed", lambda: env)
    r, events = CA.arrival_run(tmp_path, reverse=reverse, depth=".50", move="0", fee=".02")
    assert events == [(X.TAKER_OPEN_COMPLETE_REASON, "UP" if reverse else "DOWN",
                       D(".53"), D(".50"), [])]
    rc = r["reconcile"]
    assert r["recovery_check"]["ok"] and D(rc["fees_usd"]) == D(".02")
    assert min(D(rc["payoff_if_up_usd"]), D(rc["payoff_if_down_usd"])) == D("-.025")
    cross = next(i for i, o in enumerate(r["orders"]) if not o["post_only"])
    assert not r["orders"][cross + 1:] and not r["refusals"]
