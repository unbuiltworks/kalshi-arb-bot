"""Bounded 0.50 x3 proposal. Offline Session tests with explicit arrival outcomes."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests.l5_btc5m_inventory_first_admission import lane_env
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package
from tests.test_l5_btc5m_package_inventory_first import COMMON
from tests.test_l5_btc5m_winwin_live_fix2 import T0

ARGS = COMMON + ["--position-cycle", "--winwin-phased", "2", "--two-sided-open",
                 "--orders-per-window", "4", "--ww-open-taker-pair-cap", "1.15",
                 "--ww-open-taker-max-loss-usd", "0.04", "--ww-open-taker-wait-s", "0",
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
    # REWRITTEN for the .53 immediate price: .50*(.48+.53)+.02 = .525 paid
    # for a .50 pair; a .25 partial leaves .25 uncovered: .25-.3825.
    (".50", "0", ".02", ".50", "-.025"),
    (".25", "0", ".01", ".25", "-.1325"),
    ("0", "0", "0", "0", "-.240"),
    (".50", ".01", "0", "0", "-.240"),
])
def test_fee_depth_cancel_and_arrival(tmp_path, reverse, depth, move, fee, filled, net):
    r, events = arrival_run(tmp_path, reverse=reverse, depth=depth, move=move, fee=fee)
    # REWRITTEN: immediate IOC only. It is priced at the offer of the first
    # eligible check (.53), not after an 8 tick move (.56).
    assert events == [(X.TAKER_OPEN_COMPLETE_REASON, "UP" if reverse else "DOWN",
                       D(".53"), D(filled), [])]
    rc = r["reconcile"]
    assert r["recovery_check"]["ok"] == (D(filled) == D(".50"))
    assert D(rc["fees_usd"]) == D(fee)
    assert min(D(rc["payoff_if_up_usd"]), D(rc["payoff_if_down_usd"])) == D(net)
    if D(filled) == D(".50"):
        # Competitive opening costs .48; at the .53 clearing price with
        # the .02 fee the pair is under water by .025, inside the .04
        # allowance. Resuming with new directional risk here would spend
        # the allowance on something it was not granted for.
        cross_index = next(i for i,o in enumerate(r["orders"]) if not o["post_only"])
        assert -D(".04") <= D(net) < 0 and not r["orders"][cross_index+1:]


def test_slow_quote_cannot_send_after_add_cutoff(tmp_path):
    # A quote for a new bid can be fresh while arriving too late to send.
    # REDESIGNED for the chronological limit of four sends. Three sends before
    # the late decision: the two opening legs (filled at 5) and one add that
    # rests from 5. At 205 the venue reports that resting add cancelled with
    # no fill, so the planner wants it back: a fourth send, new risk, decided
    # at 205, inside the limit. Its pre-send read returns at 210, the existing
    # cutoff for new risk, and the send is vetoed there.
    from tests.l5_btc5m_inventory_first_admission import plateau
    state = {}
    def prepare(sim):
        ex, v = sim.ex, sim.venue
        original = ex.step
        def step(**kw):
            t = kw["t_in_window_s"]
            if t in (5, 205):
                resting = [oid for oid in v.by_oid if oid not in v.full and oid not in v.retired]
                state[t] = len(resting)
                if t == 5:
                    for oid in resting:
                        v.fill(oid)
                else:
                    v.retired.update(resting)          # cancelled by the venue, unfilled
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
        rows = list(sim.ex.orders().values())
        state["veto"] = [o["presend_abort"]["why"] for o in rows if o.get("presend_abort")]
        state["vetoed"] = [o for o in rows if o.get("presend_abort")]
        state["counts"] = X.cycle_window_counts(sim.ex._ledger["orders"], rows[0]["market"])
        state["live"] = len(sim.ex.live_orders())

    r = A.run_scenario(proposed(), "slow_quote", plateau([(0, D(".50"))]),
                       workdir=str(tmp_path), conservative=D(1), venue=D(10),
                       prepare=prepare, inspect=inspect)
    assert not r.get("error") and r["preflight"] == "PASSED", r.get("error")
    assert state[5] == 2 and state[205] == 1 and state["delayed"] == 210
    assert state["veto"] == ["POSITION_CYCLE_SEND_CUTOFF"]
    assert not state["live"] and r["reconcile"]["qty_match"]
    # nothing reached the venue after the opening legs and the first add
    assert [o["t"] for o in r["orders"]] == [0, 0, 5]
    assert state["counts"]["sent"] == 3 and state["counts"]["aborted"] == 1
    (late,) = state["vetoed"]
    add = r["orders"][2]
    # the vetoed order was the same new-risk add again, not a reduction
    assert late["side"] == add["side"] and D(late["qty"]) == D(add["qty"]) == D(".02")
    assert late[X.CYCLE_CLASS_KEY] == X.CYCLE_RISK and late.get(X.CYCLE_REPLACE_KEY) is True
    assert D(r["final_inventory"]["UP"]["qty"]) == D(r["final_inventory"]["DOWN"]["qty"]) == D(".50")


# ---- the chronological four-send limit on the exact immediate-IOC package ----
# Separate from the six-capability admission above, which is left as it is.

def _gap_of(o):
    return D(o["inv_before"]["DOWN" if o["side"] == "UP" else "UP"]) - D(o["inv_before"][o["side"]])


def test_no_new_risk_is_sent_after_the_fourth_send_in_any_scenario():
    """The unchanged harness scenarios, the real planner and executor. What
    the run shows: once four orders were sent the planner proposes nothing
    that adds risk, so the sends simply stop (no refusal is recorded)."""
    out = A.simulate_admission(proposed(), conservative_headroom="1.00")
    assert set(out["runs"]) == set(A.SCENARIOS)
    assert {n: len(r["orders"]) for n, r in out["runs"].items()} == {
        "oscillating": 4, "oscillating_fast": 5, "stranded": 4, "stranded_mild": 4,
        "falling": 4, "reversals": 4}
    for name, run in out["runs"].items():
        orders = run["orders"]
        assert run["preflight"] == "PASSED" and not run["refusals"], (name, run["refusals"])
        assert len(orders) <= 4 + X.CYCLE_REDUCING_SEND_BUDGET == 10
        assert len([o for o in orders if not o["post_only"]]) <= X.CYCLE_TAKER_SEND_LIMIT
        assert [o["t"] for o in orders] == sorted(o["t"] for o in orders)
        for o in orders[4:]:
            # beyond the fourth: only the light side, never more than the gap
            assert D(o["qty"]) <= _gap_of(o), (name, o)
    fifth = out["runs"]["oscillating_fast"]["orders"][4]
    assert (fifth["t"], fifth["side"], D(fifth["qty"]), fifth["post_only"]) == (45, "DOWN", D(".01"), True)
    assert fifth["inv_before"] == {"UP": "0.51", "DOWN": "0.50"}      # a cover of the .01 gap


@pytest.mark.parametrize("name,t,price,sent,inventory", [
    ("oscillating", 80, ".32", 4, ".50"),
    ("oscillating_fast", 85, ".41", 5, ".51"),      # the fifth send was the reducing cover
    ("reversals", 80, ".47", 4, ".50"),
])
def test_the_executor_refuses_the_first_new_risk_order_past_four_sends(
        monkeypatch, name, t, price, sent, inventory):
    """The executor's own refusal, in the state the scenario reaches. In the
    real run the planner never asks (test above), so here the planner alone
    is told it still has sends; everything else is the unchanged harness.
    The first order past the limit is a .01 add from a balanced position and
    `_place` refuses it: WINDOW_ORDER_CAP, and it is never sent."""
    real_plan = WW.position_cycle

    def plan(**kw):
        kw["slots"] = max(kw.get("slots") or 0, 2)
        return real_plan(**kw)
    monkeypatch.setattr(WW, "position_cycle", plan)
    refused = []
    real_step = X.Btc5mExecutor.step

    def step(self, **kw):
        out = real_step(self, **kw)
        for w in out.get("refused") or ():
            if isinstance(w, dict) and w.get("reason") == "WINDOW_ORDER_CAP":
                inv = self.inventory(kw["market"])
                refused.append((kw["t_in_window_s"], w["order"]["side"], D(str(w["order"]["qty"])),
                                D(str(w["order"]["price"])), w["sent"], w["cap"],
                                {s: inv[s]["qty"] for s in inv}))
        return out
    monkeypatch.setattr(X.Btc5mExecutor, "step", step)
    out = A.simulate_admission(proposed(), {name: A.SCENARIOS[name]}, conservative_headroom="1.00")
    run = out["runs"][name]
    assert refused, run["orders"]
    assert refused[0] == (t, "DOWN", D(".01"), D(price), sent, 4,
                          {"UP": D(inventory), "DOWN": D(inventory)})
    # every refusal was of an order that adds risk, with the limit reached
    assert all(r[4] >= 4 and r[5] == 4 for r in refused)
    # and none of them reached the venue: beyond the fourth send only covers
    assert len(run["orders"]) == sent
    assert all(D(o["qty"]) <= _gap_of(o) for o in run["orders"][4:])
