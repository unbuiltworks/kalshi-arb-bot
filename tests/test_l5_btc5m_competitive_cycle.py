"""Exercise the revised default-off position-cycle through Session.

All fills, cancellations, depth and dates belong to the synthetic venue.
No claim about venue fill probability or account profitability.
"""
from decimal import Decimal as D
import pytest
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_cycle_admission import proposed, arrival_run
from tests.l5_btc5m_inventory_first_admission import plateau
from tests.test_l5_btc5m_winwin_live_fix2 import T0, M0

UP, DOWN = "UP", "DOWN"


@pytest.mark.parametrize("bid,ask,expected", [
    (".49", ".51", ".48"), # near touch fallback within hard cap
    (".45", ".55", ".45"), # at bid reaches original preferred pair target
    (".43", ".57", ".44"), # strict inside, depth available in the fixture
])
def test_competitive_opening_at_transport(tmp_path, bid, ask, expected):
    def path(t):
        return {"bid": D(bid), "ask": D(ask), "age_s": .1}
    trace = []
    def observe(sim):
        original = sim.ex.step
        def step(**kw):
            result = original(**kw)
            trace.append(result.get("winwin") or {})
            return result
        sim.ex.step = step
    r = A.run_scenario(proposed(), "touch", path, workdir=str(tmp_path),
                       conservative=D(1), venue=D(10), prepare=observe)
    assert "error" not in r and r["preflight"] == "PASSED", r.get("error")
    opens = r["orders"][:2]
    assert len(opens) == 2 and {o["side"] for o in opens} == {UP, DOWN}
    assert all(o["t"] == 0 and o["post_only"] and D(o["qty"]) == D(".50")
               and D(o["price"]) == D(expected) for o in opens)
    assert sum(D(o["price"]) for o in opens) <= D(".98")
    assert r["reconcile"]["qty_match"]


@pytest.mark.parametrize("heavy", [UP, DOWN])
def test_recover_actual_gap_after_pre_pair_add(tmp_path, heavy):
    light = DOWN if heavy == UP else UP
    # REWRITTEN FIXTURE for the immediate IOC (the 30-second variant is gone):
    # the last point is .48, not .45. The immediate path also applies the
    # fee-inclusive per-contract bound (.08), and with the book at .45 (light
    # offer .56) it refuses every check (NO_CROSS:LIGHT_ABOVE_CAP observed up
    # to the deadline), so nothing would be recovered and nothing sized.
    # By hand at 45 s: heavy mid .48, heavy bid .47, light offer 1 - .47 = .53.
    # Held: .20 @ .48 from the partial opening fill + the pre-pair add
    # .01 @ .17 = .0977 for .21. Cross .21 @ .53 = .1113, fee .01.
    # Paid .0977 + .1113 + .01 = .2190 for a .21 pair: -.0090 either way,
    # i.e. .043 per contract, inside .08 and inside the $0.04 allowance.
    path = plateau([(t, D(p) if heavy == UP else 1-D(p)) for t,p in
                    [(0,".50"), (5,".38"), (10,".20"), (35,".10"), (45,".48")]])
    initial, events, plans = {}, [], []
    def prepare(sim):
        v = sim.venue
        fill, read, step = v.fill, v.order, sim.ex.step
        def on_fill(oid, quantity=None):
            if oid == initial.get(heavy) and D(v.cum[oid]) == 0:
                fill(oid, D(".20"))
                v.retired.add(oid)
            else:
                fill(oid, quantity)
            events.append((sim.clock()-T0.timestamp(), v.by_oid[oid]["side"],
                           D(v.cum[oid]), v.by_oid[oid]["post_only"], oid))
        def fees(oid):
            result = read(oid)
            if not v.by_oid[oid]["post_only"] and D(result["cumQuantity"]):
                result["commissionNotionalTotalCollected"] = {"value": ".01"}
            return result
        def trace(**kw):
            r = step(**kw)
            fb = ((r.get("maker_hybrid") or {}).get("fallback") or {})
            if fb:
                plans.append((kw["t_in_window_s"], fb))
            return r
        v.fill, v.order, sim.ex.step = on_fill, fees, trace
    def arrival(sim, oid, intent):
        if intent["post_only"]:
            initial.setdefault(intent["side"], oid)
            return
        v = sim.venue
        assert not [k for k in v.by_oid if k != oid and k not in v.full and k not in v.retired]
        assert intent["side"] == light
        q = D(intent["qty"])
        qty = sim.ex.inventory(M0)
        assert q <= qty[heavy]["qty"] - qty[light]["qty"]
        assert qty[light]["qty"] == 0 and qty[heavy]["qty"] > D(".20")
        b = path(sim.clock()-T0.timestamp())
        ask = b["ask"] if light == UP else 1-b["bid"]
        assert D(intent["price"]) >= D(ask)
        v.fill(oid, q)
    def inspect(sim, r):
        r["remaining"] = len(sim.ex.live_orders())
    r = A.run_scenario(proposed(), "prepair_plus_recovery", path, workdir=str(tmp_path),
                       conservative=D(1), venue=D(10), prepare=prepare,
                       post_submit=arrival, inspect=inspect)
    assert "error" not in r and r["preflight"] == "PASSED", r.get("error")
    additions = [o for o in r["orders"] if o["post_only"] and o["side"] == heavy
                 and D(o["inv_before"][heavy]) > 0 and D(o["inv_before"][light]) == 0]
    assert additions
    assert any(e[3] and e[1] == heavy and e[4] != initial[heavy] for e in events)
    recovery = [o for o in r["orders"] if not o["post_only"]]
    assert len(recovery) == 1 and recovery[0]["t"] <= 120, (r["orders"], [(t,f.get("outcome"),(f.get("plan") or {}).get("why"),(f.get("eval") or {}).get("heavy_avg")) for t,f in plans], events)
    cross = recovery[0]
    assert D(cross["inv_before"][heavy]) > D(".20") and D(cross["inv_before"][light]) == 0
    assert D(cross["qty"]) == D(cross["inv_before"][heavy])
    assert D(cross["qty"]) == D(".21") and D(cross["price"]) == D(".53") and cross["t"] == 45
    assert all(D(r["reconcile"]["payoff_if_"+s.lower()+"_usd"]) == D("-.0090") for s in (UP, DOWN))
    # chronological sends: two opening legs, a maker cover of the partial
    # fill, the pre-pair add (fourth), then only gap-reducing orders
    assert [o["post_only"] for o in r["orders"]] == [True] * 5 + [False]
    assert all(o["side"] == light and D(o["qty"]) <= D(o["inv_before"][heavy]) - D(o["inv_before"][light])
               for o in r["orders"][4:])
    assert r["reconcile"]["qty_match"] and r["recovery_check"]["ok"] and r["remaining"] == 0
    assert D(r["reconcile"]["fees_usd"]) == D(".01")
    assert all(D(r["reconcile"]["payoff_if_"+s.lower()+"_usd"]) >= D("-.04") for s in (UP, DOWN))


@pytest.mark.parametrize("reverse", [False, True])
def test_small_recovery_loss_cannot_fund_a_maker_add(tmp_path, reverse):
    # A .03 fee-inclusive loss leaves a cent unused in the IOC budget.
    # Neither that cent nor a later reversal creates spendable surplus.
    r, events = arrival_run(tmp_path, reverse=reverse, points=[
        (0, .50), (8, .50), (14, .47), (60, .47), (80, .20),
        (110, .80), (170, .30), (240, .70), (300, .47)])
    assert events and events[0][2:4] == (D(".54"), D(".50"))
    cross = next(i for i,o in enumerate(r["orders"]) if not o["post_only"])
    fresh = r["orders"][cross+1:]
    assert not fresh and not r["capabilities"]["f_reaccumulate_after_rebalance"]
    assert D(r["reconcile"]["fees_usd"]) == D(".02")
    assert all(D(r["reconcile"]["payoff_if_" + s + "_usd"]) == D("-.03")
               for s in ("up", "down"))
    assert r["recovery_check"]["ok"] and r["reconcile"]["qty_match"]


def test_delayed_opening_does_not_extend_absolute_recovery_deadline(tmp_path):
    # No fresh authenticated book through most of the opening phase.
    # The first leg fills around second 90; the complementary ask only
    # comes within the recovery allowance after the absolute deadline.
    def path(t):
        m = D(".50") if t < 90 else D(".34") if t < 125 else D(".45")
        return {"bid": m-D(".01"), "ask": m+D(".01"),
                "age_s": 60 if 0 <= t < 75 else .1}
    fallbacks = []
    def prepare(sim):
        book = sim.venue.ws_book
        snapshot = book.snapshot
        def stale_until_ready(slug):
            q = snapshot(slug)
            if 0 <= sim.clock() - T0.timestamp() < 75:
                q["stream_age_s"] = "60"
            return q
        book.snapshot = stale_until_ready
        real = sim.ex.step
        def step(**kw):
            r = real(**kw)
            fb = (r.get("maker_hybrid") or {}).get("fallback") or {}
            if fb:
                fallbacks.append((kw["t_in_window_s"], fb))
            return r
        sim.ex.step = step
    r = A.run_scenario(proposed(), "late_open", path, workdir=str(tmp_path),
                       conservative=D(1), venue=D(10), prepare=prepare)
    assert "error" not in r and r["preflight"] == "PASSED", r.get("error")
    assert len(r["orders"]) >= 2 and r["orders"][0]["t"] >= 75
    assert all(o["post_only"] for o in r["orders"])
    assert D(r["reconcile"]["rows_qty"][UP]) > 0
    assert D(r["reconcile"]["rows_qty"][DOWN]) == 0
    assert any(t > 120 and fb.get("outcome") == "HANDED_OVER:PAST_DEADLINE"
               and D(fb["deadline_s"]) == 120 for t,fb in fallbacks), [(t,fb.get("outcome"),fb.get("deadline_s"),fb.get("state")) for t,fb in fallbacks if t >= 100]
    assert r["reconcile"]["qty_match"]


def test_rejected_opening_sibling_does_not_create_unbounded_exposure(tmp_path):
    # A fake venue acknowledges a post but kills that one leg unfilled.
    # The bounded-recovery package must not infer an unfilled acknowledgement
    # is a fill or expand risk past the existing limits.
    env = proposed()
    events = []
    def path(t):
        m = D(".50") if t < 10 else D(".34")
        return {"bid": m-D(".01"), "ask": m+D(".01"), "age_s": .1}
    def arrival(sim, oid, intent):
        if not events and intent["post_only"]:
            events.append((oid, intent["side"]))
            sim.venue.retired.add(oid)
    def inspect(sim,r):
        r["remaining"] = len(sim.ex.live_orders())
        r["rejected_cum"] = sim.venue.cum[events[0][0]]
    r = A.run_scenario(env, "rejected_sibling", path, workdir=str(tmp_path),
                       conservative=D(1), venue=D(10), post_submit=arrival, inspect=inspect)
    assert "error" not in r and r["preflight"] == "PASSED"
    assert events and D(r["rejected_cum"]) == 0
    assert r["reconcile"]["qty_match"] and r["remaining"] == 0
    assert D(r["peak_reserved_gross_usd"]) <= 1
    assert D(r["peak_worst_case_loss_usd"]) <= D(".40")
    assert len([o for o in r["orders"] if not o["post_only"]]) <= 1
