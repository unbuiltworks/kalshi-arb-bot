"""Bounded 0.50 x3 proposal. Offline Session tests with explicit arrival outcomes."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import l5_btc5m_admission_check as A
from tests.l5_btc5m_inventory_first_admission import lane_env
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package
from tests.test_l5_btc5m_package_inventory_first import COMMON
from tests.test_l5_btc5m_winwin_live_fix2 import T0

ARGS = COMMON + ["--position-cycle", "--winwin-phased", "2", "--two-sided-open",
                 "--orders-per-window", "4", "--ww-open-taker-pair-cap", "1.15",
                 "--ww-open-taker-max-loss-usd", "0.04", "--ww-open-taker-wait-s", "30",
                 "--ww-open-taker-move-ticks", "8"]


def proposed():
    env = lane_env(_package(ARGS)["arm_set"])
    assert X.position_cycle_fault(env, arming=True) is None
    return env


def test_all_six_capabilities_on_exact_package():
    out = A.simulate_admission(proposed(), conservative_headroom="1.00")
    assert out["ok"] and not out["reservation_refusals"], out["failures"]
    assert out["capabilities"] == {c: "PASS" for c in A.CAPS}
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
            # REWRITTEN: existing cutoff 210; the limit of four counts the
            # orders that add new risk, wherever they fall among the sends.
            if o["t"] >= 210:
                assert D(o["qty"]) <= gap
        assert sum(1 for o in orders if o["post_only"] and D(o["qty"]) > D(
            o["inv_before"]["DOWN" if o["side"] == "UP" else "UP"])
            - D(o["inv_before"][o["side"]])) <= 4
        assert len(orders) <= 4 + X.CYCLE_REDUCING_SEND_BUDGET + X.CYCLE_TAKER_SEND_LIMIT
        if name in A.REQUIRED_IN["f_reaccumulate_after_rebalance"]:
            assert run["capabilities"]["f_reaccumulate_after_rebalance"]
            # Confirm a fresh maker buy from equal inventory after the
            # first completing submission, independent of the counters.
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


def arrival_run(tmp_path, *, reverse=False, depth=".50", move="0", fee=".02", points=None):
    source = A._lin(points or A.SCENARIOS["stranded_mild"])
    def path(t):
        b = source(t)
        if reverse:
            b = dict(b, bid=1-b["ask"], ask=1-b["bid"])
        return b

    events = []
    def prepare(sim):
        original = sim.venue.order
        def with_commission(oid):
            row = original(oid)
            if not sim.venue.by_oid[oid]["post_only"] and D(row["cumQuantity"]):
                row["commissionNotionalTotalCollected"] = {"value": fee}
            return row
        sim.venue.order = with_commission

    def arrival(sim, oid, intent):
        if intent["post_only"]:
            return
        v = sim.venue
        live = [q for q in v.by_oid if q != oid and q not in v.full and q not in v.retired]
        book = path(sim.clock()-T0.timestamp())
        price = book["ask"] if intent["side"] == "UP" else 1-book["bid"]
        limit = D(str(intent["price"]))
        filled = min(D(depth), D(str(intent["qty"]))) if price + D(move) <= limit else D(0)
        events.append((intent["reason"], intent["side"], limit, filled, live))
        if filled:
            v.fill(oid, filled)

    def close(sim, result):
        result["outstanding"] = len(sim.ex.live_orders())

    run = A.run_scenario(proposed(), "stranded_mild", path, workdir=str(tmp_path),
                         conservative=D(1), venue=D(10), prepare=prepare,
                         post_submit=arrival, inspect=close)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    assert run["reconcile"]["qty_match"] and run["outstanding"] == 0
    assert not run["first_reservation_refusal"]
    return run, events


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("depth,move,fee,filled,net", [
    (".50", "0", ".02", ".50", "-.040"),
    (".25", "0", ".01", ".25", "-.140"),
    ("0", "0", "0", "0", "-.240"),
    (".50", ".01", "0", "0", "-.240"),
])
def test_fee_depth_cancel_and_arrival(tmp_path, reverse, depth, move, fee, filled, net):
    r, events = arrival_run(tmp_path, reverse=reverse, depth=depth, move=move, fee=fee)
    assert events == [(X.TAKER_OPEN_COMPLETE_REASON, "UP" if reverse else "DOWN",
                       D(".56"), D(filled), [])]
    rc = r["reconcile"]
    assert r["recovery_check"]["ok"] == (D(filled) == D(".50"))
    assert D(rc["fees_usd"]) == D(fee)
    assert min(D(rc["payoff_if_up_usd"]), D(rc["payoff_if_down_usd"])) == D(net)
    if D(filled) == D(".50"):
        # Competitive opening costs .48; at the .56 clearing price
        # with the .02 fee the entire .04 allowance is spent. Resuming
        # with new directional risk here would violate the allowance.
        cross_index = next(i for i,o in enumerate(r["orders"]) if not o["post_only"])
        assert D(net) == -D(".04") and not r["orders"][cross_index+1:]


def test_slow_quote_cannot_send_after_add_cutoff(tmp_path):
    # A quote for a new bid can be fresh while arriving too late to send.
    # REWRITTEN (owner: existing timing): the cutoff for new risk is second
    # 210, not 260. Opening fills at 5; the one add fills at 100 and its
    # cover at 205, so the next NEW bid is first wanted at 205 and its
    # pre-send read returns at 210.
    from tests.l5_btc5m_inventory_first_admission import plateau
    state = {}
    def prepare(sim):
        ex, v = sim.ex, sim.venue
        original = ex.step
        def step(**kw):
            t = kw["t_in_window_s"]
            if t in (5, 100, 205):
                resting = [oid for oid in v.by_oid if oid not in v.full and oid not in v.retired]
                state[t] = len(resting)
                for oid in resting:
                    v.fill(oid)
            if t == 205:
                quote = ex.presend_quote
                def late_read():
                    value = quote()
                    if "delayed" not in state:
                        sim.clock.sleep(5)
                        state["delayed"] = sim.clock() - T0.timestamp()
                    return value
                ex.presend_quote = late_read
            return original(**kw)
        ex.step = step
    def inspect(sim, out):
        state["veto"] = [o["presend_abort"]["why"] for o in sim.ex.orders().values()
                         if o.get("presend_abort")]
        state["live"] = len(sim.ex.live_orders())

    r = A.run_scenario(proposed(), "slow_quote", plateau([(0, D(".50"))]),
                       workdir=str(tmp_path), conservative=D(1), venue=D(10),
                       prepare=prepare, inspect=inspect)
    assert not r.get("error") and r["preflight"] == "PASSED", r.get("error")
    assert state[5] == 2 and state[100] == state[205] == 1 and state["delayed"] == 210
    assert "POSITION_CYCLE_SEND_CUTOFF" in state["veto"]
    assert not state["live"] and r["reconcile"]["qty_match"]
    assert all(o["t"] < 205 for o in r["orders"])
    assert len(r["orders"]) == 4 and sum(1 for o in r["orders"] if D(o["qty"]) > D(
        o["inv_before"]["DOWN" if o["side"] == "UP" else "UP"]) - D(o["inv_before"][o["side"]])) == 3
