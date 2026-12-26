"""Two-sided late replenishment through the production Session and executor.

All venue orders and fills below are scripted. A pair of inter-snapshot
prints is a test stimulus, never evidence of real execution.
"""
from decimal import Decimal as D
from itertools import product

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as admission
from tests.l5_btc5m_inventory_first_admission import lane_env, plateau
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package
from tests.test_l5_btc5m_package_inventory_first import COMMON
from tests.test_l5_btc5m_winwin_live_fix2 import T0

UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)


@pytest.fixture(params=[False, True], ids=["maker-only", "bounded-recovery"])
def lane(request):
    flags = (["--ww-open-taker-pair-cap", "1.15", "--ww-open-taker-max-loss-usd", "0.04",
              "--ww-open-taker-wait-s", "0", "--ww-open-taker-move-ticks", "8"]
             if request.param else ["--maker-only"])
    args = COMMON + ["--winwin-phased", "2", "--two-sided-open", "--orders-per-window", "4",
                     "--position-cycle"] + flags
    env = lane_env(_package(args)["arm_set"])
    assert env["L5_BTC5M_POSITION_CYCLE"] == "ON"
    assert env["L5_BTC5M_MAX_ORDERS_PER_WINDOW"] == "4"
    assert (env.get("L5_BTC5M_WW_OPEN_TAKER_RECOVERY") == "ON") == request.param
    return env


def _run(tmp_path, env, *, first, prints=(5, 240), moves=()):
    path = plateau([(0, D(".50"))] + [
        (t, D(p) if first == UP else 1-D(p)) for t, p in moves])
    log = {"prints": {}, "fills": [], "live": {}, "checks": [], "peak": D(0)}

    def active(v):
        return {o: order for o, order in v.accepted_snapshot().items()
                if o not in v.full and o not in v.retired}

    def position(v):
        # Independent venue-side reconstruction. These scenarios have no fees.
        qty = {UP: D(0), DOWN: D(0)}
        cash = D(0)
        for key, order in v.accepted_snapshot().items():
            fill = D(v.cum[key])
            qty[order["side"]] += fill
            cash += fill * D(str(order["price"]))
        return qty, cash

    def observe(v):
        # Evaluate all combinations of full and partial outstanding fills.
        # Record violations outside Session so a caught exception cannot hide one.
        qty, cash = position(v)
        floor = min(qty.values()) - cash
        log["peak"] = max(log["peak"], floor)
        live = active(v)
        lo, hi, gap = floor, cash, abs(qty[UP]-qty[DOWN])
        grids = [range(1 + int((D(str(o["qty"]))-D(v.cum[k]))*100)) for k, o in live.items()]
        for prefix in product(*grids):
            shares, paid = dict(qty), cash
            for n, o in zip(prefix, live.values()):
                q = D(n) / 100
                shares[o["side"]] += q
                paid += q * D(str(o["price"]))
            lo = min(lo, min(shares.values())-paid)
            hi = max(hi, paid)
            gap = max(gap, abs(shares[UP]-shares[DOWN]))
        log["checks"].append((log["peak"], lo, hi, gap, len(live)))

    def prepare(sim):
        v = sim.venue
        fill, step, submit = v.fill, sim.ex.step, v.submit

        def record_submit(intent):
            ack = submit(intent)
            observe(v)
            return ack

        def record_fill(oid, qty=None):
            fill(oid, qty)
            log["fills"].append((sim.clock()-T0.timestamp(), v.by_oid[oid]["side"], D(v.cum[oid])))
            observe(v)

        def observe_step(**kwargs):
            t = kwargs["t_in_window_s"]
            if t in prints:
                # Fill only existing live orders. Neither price nor size is
                # injected. Vary which side fills first across mirror paths.
                live = active(v)
                log["prints"][t] = [o["side"] for o in live.values()]
                for oid in sorted(live, key=lambda key: live[key]["side"] != first):
                    v.fill(oid)
            result = step(**kwargs)
            log["live"][t] = {o["side"]: D(str(o["qty"])) - D(v.cum[k])
                              for k, o in active(v).items()}
            observe(v)
            return result

        v.submit, v.fill = record_submit, record_fill
        sim.ex.step = observe_step

    def inspect(sim, _):
        log["remaining"] = active(sim.venue)
        log["qty"], log["cash"] = position(sim.venue)

    run = admission.run_scenario(env, "late_two_sided", path, workdir=str(tmp_path),
                                 conservative=D("1"), venue=D("1"), prepare=prepare, inspect=inspect)
    assert "error" not in run, run.get("error")
    assert run["transport_armed"] and not run["preflight_failed"], run["preflight_failed"]
    assert not run["blocked"] and run["first_reservation_refusal"] is None
    assert run["maker_only"] and 0 < D(run["peak_reserved_gross_usd"]) <= 1
    assert not log["remaining"] and run["reconcile"]["qty_match"]
    assert D(run["reconcile"]["fees_usd"]) == 0
    for s in SIDES:
        assert log["qty"][s] == D(run["reconcile"]["rows_qty"][s])
        assert log["qty"][s]-log["cash"] == D(run["reconcile"]["payoff_if_"+s.lower()+"_usd"])
    assert log["peak"] > 0
    for peak, worst, gross, imbalance, count in log["checks"]:
        assert count <= 2 and gross <= 1 and imbalance <= D(".50")
        assert worst >= (peak/2 if peak > 0 else D("-.40"))
    orders = run["orders"]
    assert {o["side"] for o in orders[:2]} == set(SIDES)
    assert all(o["t"] == 0 and D(o["qty"]) == D(".50") for o in orders[:2])
    assert sorted(log["prints"][5]) == sorted(SIDES)
    # The scripted opening pair already filled in full. Even when recovery
    # is explicitly enabled for stranded openings it cannot buy later adds
    # or their hedges as takers. Check every actual transport submission.
    for idx, order in enumerate(orders):
        assert order["t"] < 270
        assert order["post_only"] is True and order["reason"] == "WINWIN_SEED"
        side = order["side"]
        other = DOWN if side == UP else UP
        gap = D(order["inv_before"][other])-D(order["inv_before"][side])
        q = D(order["qty"])
        assert 0 < q <= D(".50") and abs(gap-q) <= D(".50")
        # REWRITTEN (owner: existing timing). No new risk from second 210;
        # at most four orders that add new risk in the window, whatever
        # their position among the sends.
        if order["t"] >= 210:
            assert q <= gap
    assert len(_new_risk(orders)) <= 4
    assert len(orders) - len(_new_risk(orders)) <= X.CYCLE_REDUCING_SEND_BUDGET
    return orders, log


def _gap(order):
    other = DOWN if order["side"] == UP else UP
    return D(order["inv_before"][other]) - D(order["inv_before"][order["side"]])


def _new_risk(orders):
    return [o for o in orders if D(o["qty"]) > _gap(o)]


# REWRITTEN BELOW (owner: "preserve existing timing and order limits"). The
# four tests that pinned replenishment at 240-260 s and an eight-send budget
# now pin the same safety intent at the existing cutoffs: new risk stops at
# 210 s, a fill at the cutoff may only be covered, the planner sends nothing
# from 270 s, and the fifth order that adds risk is never sent.
@pytest.mark.parametrize("first,second", [(UP, DOWN), (DOWN, UP)])
def test_add_is_hedged_before_the_cutoff(tmp_path, lane, first, second):
    orders, log = _run(tmp_path, lane, first=first, prints=(5, 190),
                       moves=[(195, ".35"), (205, ".70")])
    [added] = log["prints"][190]
    cover = next(o for o in orders if o["t"] == 190)
    assert cover["side"] != added and D(cover["qty"]) == _gap(cover) > 0
    assert all(D(o["qty"]) <= _gap(o) for o in orders if o["t"] >= 210)
    assert min(log["qty"].values()) - log["cash"] >= log["peak"]/2


@pytest.mark.parametrize("last", [205, 210])
def test_add_filled_at_the_boundary_is_only_covered(tmp_path, lane, last):
    orders, log = _run(tmp_path, lane, first=UP, prints=(5, last))
    [added] = log["prints"][last]
    late = [o for o in orders if o["t"] >= last]
    assert len(late) == 1 and late[0]["side"] != added
    assert D(late[0]["qty"]) == _gap(late[0]) > 0
    assert not _new_risk([o for o in orders if o["t"] >= 210])
    # the cover keeps working to the runner's stop; nothing else is live
    assert set(log["live"][265]) == {late[0]["side"]}


@pytest.mark.parametrize("first,second", [(UP, DOWN), (DOWN, UP)])
def test_pending_add_fills_at_cutoff_only_cover_can_replace(tmp_path, lane, monkeypatch, first, second):
    # At t=210 the previously submitted add can still trade. The side
    # needed to close the resulting imbalance must remain eligible.
    planner = WW.position_cycle
    boundary = {}

    def check_cutoff(**kwargs):
        # Session stops stepping at 270. Independently present the same
        # eligible hedge to the real planner at and beyond its own cutoff.
        if kwargs["t"] == 265:
            for when in (270, 275, 295):
                boundary[when] = planner(**dict(kwargs, t=when))
        return planner(**kwargs)

    monkeypatch.setattr(WW, "position_cycle", check_cutoff)
    # With balanced inventory one add rests, on the same side in both
    # mirrors: `first` varies which opening leg fills first; the book then
    # falls through that resting add in either case.
    orders, log = _run(tmp_path, lane, first=first, prints=(5,),
                       moves=[(210, ".35" if first == UP else ".65")])
    assert set(boundary) == {270, 275, 295}
    assert all(not offers and why["why"] == "CUTOFF" for offers, why in boundary.values())
    [(_, filled, _)] = [f for f in log["fills"] if f[0] == 210]
    after = [o for o in orders if o["t"] >= 210]
    assert len(after) == 1 and after[0]["side"] != filled
    assert D(after[0]["qty"]) == abs(log["qty"][UP] - log["qty"][DOWN]) > 0
    assert D(after[0]["qty"]) == _gap(after[0])
    assert set(log["live"][265]) == {after[0]["side"]}
    assert min(log["qty"].values()) - log["cash"] >= log["peak"]/2


def test_four_sends_then_only_reducing(tmp_path, lane):
    # REWRITTEN for the chronological limit (was: four NEW-RISK orders, then
    # covers). Every send counts: two opening legs, one add, its cover. That
    # is four. Time and retained surplus cannot authorize another add, on
    # either side, however often the book prints through.
    orders, log = _run(tmp_path, lane, first=UP, prints=(5, 10, 15, 20, 25, 30, 35, 40))
    assert len(orders) == 4 and [o["t"] for o in orders[:2]] == [0, 0]
    risk = _new_risk(orders)
    assert len(risk) == 3 and risk == orders[:3]
    cover = orders[3]
    assert cover["side"] != risk[2]["side"] and D(cover["qty"]) == _gap(cover) == D(risk[2]["qty"])
    assert max(o["t"] for o in orders) <= 10
    assert log["qty"][UP] == log["qty"][DOWN] > D(".50")
    assert not log["live"][30] and not log["live"][40]