"""Offline only. Exercise inventory decisions on both sides of the book and
the session through the existing simulated venue. No forecasts or fill credit."""
from decimal import Decimal as D
from unittest.mock import Mock

import pytest

from tests.l5_btc5m_research_session import research_session  # noqa: F401

from src import l5_btc5m_execution as X
from src import l5_btc5m_profit_keep as PK
from src import l5_btc5m_runner as R
from src import l5_btc5m_winwin_seed as W
from tests import test_l5_btc5m_combined_accum_recovery as C
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_prepair_accum as PP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
FLAG = W.POSITION_BUILD_ENV
# Research inputs for the simulated session. No approval or environment file.
ENV = {**C.ON, FLAG: "ON", W.FINISH_GAP_ENV: "REPAIR", W.KEEP_VALID_RESTING_ENV: "1",
       W.INCREMENTAL_REPAIR_ENV: "ON", PK.ENV: '{"retain":0.60}', X.WW_OPEN_TAKER_LOSS_ENV: ".04",
       IP.WAIT: "30", IP.MOVE: "ON", X.FEE_ROOM_ENV: "ON", X.REBOUND_ENV: "ON",
       X.CANCEL_RECONCILE_ENV: "ON", X.RUNG_EDGE_ENV: "ON", X.FILL_REASSESS_ENV: "ON",
       W.PAYOFF_SLOTS_ENV: "ON", X.SIMUL_OPEN_ENV: "ON"}
OPEN = [(0., ".50", ".51"), (7.4, ".43", ".44"), (36., ".34", ".35")]
REV = OPEN + [(65., ".55", ".56")]
DRIFT = OPEN + [(65., ".08", ".09")]


def run(tmp, mp, rows=REV, switches=None, **kw):
    return C.run(tmp, mp, env={**ENV, **(switches or {})}, rows=rows, **kw)


def proposals(sim):
    return [s["winwin_set"]["position_build"] for s in IP.steps(sim)
            if "position_build" in (s.get("winwin_set") or {})]


def scenario(mp, heavy=DOWN):
    # Dec 22 at 15:31:46 and the reflected book. Observed quote and cap,
    # not a claim about fill timing. Rest age and size are test inputs.
    s = PP.inputs(mp, heavy)
    mp.setenv(FLAG, "ON")
    l = UP if heavy == DOWN else DOWN
    s["cost"][heavy] = D(".225")
    s["fills"] = [(heavy, D(".5"), D(".225"))]
    s["book"].update(bid=".52" if l == UP else ".47", ask=".53" if l == UP else ".48")
    return dict(qty=s["qty"], cost=s["cost"], fills=s["fills"], pending=[], cfg=s["cfg"],
                own=[(l, D(".5"), D(".46"))], own_age={l: 10}, book=s["book"], fee=D(0),
                limits=s["limits"], cap_usd=s["cap_usd"], t=106,
                completion=dict(side=l, qty=".50", cap_accumulation=".48"),
                orders=[dict(side=l, qty=D(".5"), price=D(".46"), post_only=True,
                             src="BASE", kind="COMPLEMENT")])


@pytest.mark.parametrize("heavy", [UP, DOWN])
def test_reprice_never_exceeds_controller_cap_or_bid(monkeypatch, heavy):
    s = scenario(monkeypatch, heavy)
    light = s["orders"][0]["side"]
    w, tr = W.position_bid(**s)
    assert w["side"] == light and w["price"] == D(".48") and w["post_only"]
    assert D(tr["floor_if_filled"]) == D(".035")
    assert s["orders"][0]["price"] == D(".46")
    s["completion"]["cap_accumulation"] = ".54"
    assert W.position_bid(**s)[0]["price"] == D(".52")
    s["book"].update(bid_shares="10" if light == DOWN else ".49",
                     ask_shares="10" if light == UP else ".49")
    assert W.position_bid(**s)[0] is None


@pytest.mark.parametrize("why", ["off", "typo", "flat", "bad_gap", "age", "dwell", "foreign", "pending",
                                 "duplicate", "depth", "stale", "ceiling", "cost", "unknown", "cap",
                                 "filled", "post", "late", "wrong_qty", "bad_fee", "model", "book"])
def test_keep_ordinary_path_when_unproven(monkeypatch, why):
    s = scenario(monkeypatch)
    if why == "off":
        monkeypatch.delenv(FLAG)
    elif why == "typo":
        monkeypatch.setenv(FLAG, "on")
    elif why == "flat":
        s["qty"][DOWN] = D(0)
    elif why == "bad_gap":
        s["orders"][0]["qty"] = D(".51")
    elif why == "age":
        s["own_age"] = {}
    elif why == "dwell":
        s["own_age"][UP] = 9.99
    elif why == "foreign":
        s["own"] = [(DOWN, D(".5"), D(".1"))]
    elif why == "pending":
        s["pending"] = [(UP, D(".1"), D(".3"), D(0))]
    elif why == "duplicate":
        s["own"] *= 2
    elif why == "depth":
        s["book"]["bid_shares"] = None
    elif why == "stale":
        s["book"]["age_s"] = 200
    elif why == "ceiling":
        s["completion"]["cap_accumulation"] = ".47"
    elif why == "cost":
        s["cost"][DOWN] += D(".01")
    elif why == "unknown":
        s["completion"]["cap_accumulation"] = "NaN"
    elif why == "cap":
        s["cap_usd"] = D(".46")
    elif why == "filled":
        s["fills"] = []
    elif why == "post":
        s["orders"][0]["post_only"] = False
    elif why == "late":
        s["t"] = 299
    elif why == "wrong_qty":
        s["completion"]["qty"] = ".4"
    elif why == "bad_fee":
        s["fee"] = D("-.01")
    elif why == "model":
        s["orders"][0]["src"] = "REPLENISH"
    elif why == "book":
        s["book"]["ask"] = ".51"
    else:
        raise AssertionError(why)
    assert W.position_bid(**s)[0] is None


@pytest.mark.parametrize("h,l", [(UP, DOWN), (DOWN, UP)])
def test_build_smallest_useful_clip_and_check_actual_affordable_quote(monkeypatch, h, l):
    s = PP.inputs(monkeypatch, h)
    monkeypatch.setenv(FLAG, "ON")
    s["book"].update(bid=".43" if h == UP else ".56", ask=".44" if h == UP else ".57")
    s["fills"] = [(h, D(".50"), D(".225"))]
    s["cost"][h] = D(".225")
    s["want"][0]["price"] = D(".44")
    add, why = W.prepair_add(**s)
    assert add and add["post_only"] and add["side"] == h, why
    assert (add["qty"], add["price"]) == (D(".10"), D(".37"))
    tr = add["build"]
    assert D(tr["floor_no_completion"]) == D("-.262")
    assert D(tr["conditional_qty"]) == D(".60")
    assert D(tr["old_cap"]) < D(tr["conditional_bid"]) < D(tr["opposite_bid"])
    assert D(tr["floor_if_paired"]) == D(".60") - D(".262") - D(".60")*D(tr["conditional_bid"])
    assert D("-.005") + D(".09")*D(".07") < W.PAYOFF_MIN_IMPROVE
    field = "bid_shares" if l == UP else "ask_shares"
    s["book"][field] = ".59"
    assert W.prepair_add(**s) == (None, "FULL_GAP_DEPTH")
    s["book"][field] = "10"
    s["book"].update(bid=".25" if h == UP else ".74", ask=".26" if h == UP else ".75")
    assert W.prepair_add(**s) == (None, "CANNOT_REPAIR_FULL_GAP")


@pytest.mark.parametrize("which", ["OFF", "on", ""])
def test_disabling_position_build_changes_nothing(tmp_path, monkeypatch, which):
    env = dict(ENV)
    del env[FLAG]
    base = C.run(tmp_path, monkeypatch, env=env, rows=REV)
    sim = run(tmp_path, monkeypatch, switches={FLAG: which})
    assert sorted(C.sends(base)) == sorted(C.sends(sim))
    assert C.pay(base) == C.pay(sim) and not proposals(sim)


@pytest.mark.parametrize("opts", [{}, {"cancel_lag": 3}, {"restart_at": [42.]},
                                  {"restart_at": [49.]}, {"rec": {"partial": (22., UP, ".02")}}])
def test_build_resizes_to_real_gap_only(tmp_path, monkeypatch, opts):
    sim = run(tmp_path, monkeypatch, **opts)
    IP.invariants(sim, takers=0)
    adds = [x for x in C.sends(sim) if x[2] == UP and 0 < x[1] < 65]
    assert len(adds) == 1 and adds[0][3:6] == ["0.37", "0.10", True]
    gap = D(".52") if "rec" in opts else D(".60")
    assert IP.qty(sim, DOWN) == IP.qty(sim, UP) == gap
    assert all(D(q) == gap for _, t, side, p, q, _ in C.sends(sim) if side == DOWN and 0 < t < 65)
    if not opts:
        assert any(p["why"] == "MISSING_SIDE" and D(p["gap"]) == gap for p in proposals(sim))
        assert C.pay(sim) == {UP: D(".05"), DOWN: D(".05")}
    # Same journal and fee-inclusive accounting on both settlement outcomes.
    monkeypatch.setenv(X.ACCUM_SPLIT_ENV, "ON")
    assert sim.ex._accum_split(IP.F.M0, None)["net_usd"] is None
    for winner in (UP, DOWN):
        split = sim.ex._accum_split(IP.F.M0, winner == UP)
        assert D(split["net_usd"]) == C.pay(sim)[winner]


def test_failed_reversal_counts_full_cost_and_no_rescue_credit(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, rows=DRIFT)
    IP.invariants(sim, takers=0)
    assert C.pay(sim) == {UP: D(".338"), DOWN: D("-.262")}
    assert IP.qty(sim, DOWN) == 0 and IP.qty(sim, UP) == D(".60")
    assert len([x for x in C.sends(sim) if x[2] == UP and x[1] > 0]) == 1


def test_cancel_race_and_missing_confirmation(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, rec={"race_after": 38.})
    IP.invariants(sim)
    assert sim.race and IP.qty(sim, UP) == IP.qty(sim, DOWN) == D(".60")
    assert all(D(x[4]) <= D(".10") for x in C.sends(sim) if x[1] >= 40 and x[2] == DOWN)
    stuck = run(tmp_path, monkeypatch, cancel_lag=10**6)
    assert not stuck.unconfirmed_cross and not IP.W.takers(stuck)
    assert not [e for e in C.sends(stuck) if e[1] >= 40]


def test_capped_recovery_permission_and_real_fee(tmp_path, monkeypatch):
    def charge(sim):
        get = sim.venue.order
        def order(oid):
            row = get(oid)
            if not sim.venue.by_oid[oid]["post_only"]:
                row["commissionNotionalTotalCollected"] = {"value": ".02"}
            return row
        sim.venue.order = order

    rows = OPEN + [(65., ".50", ".51")]
    sim = run(tmp_path, monkeypatch, rows=rows, after=charge)
    IP.invariants(sim)
    tk, = [e for e in C.sends(sim) if not e[5]]
    assert tk[2:5] == [DOWN, "0.51", "0.60"]
    st = sim.ex._profit_lock_state(IP.F.M0)
    assert st["ok"] and W.floor(st["qty"], st["cost"]) == D(".012")
    disabled = run(tmp_path, monkeypatch, rows=rows, switches={C.TAKER:"OFF"})
    IP.invariants(disabled, takers=0)


@pytest.mark.parametrize("flag", [C.COMB, C.PREPAIR])
def test_existing_permissions_still_required(tmp_path, monkeypatch, flag):
    sim = run(tmp_path, monkeypatch, switches={flag:"OFF"})
    IP.invariants(sim)
    assert not [x for x in C.sends(sim) if x[2] == UP and 0 < x[1] < 65]


def test_at_bid_open_then_capped_recovery(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, rows=C.REV, switches=C.B.ARMS["atbid"])
    IP.invariants(sim)
    assert sorted((x[2], D(x[3])) for x in C.sends(sim) if not x[1]) == [(DOWN,D(".49")), (UP,D(".49"))]
    assert all(D(x[4]) == D(".50") for x in C.sends(sim) if not x[1])
    assert not [x for x in C.sends(sim) if x[2] == UP and 0 < x[1] < 65]


def test_no_add_if_complement_missing_or_room_exhausted(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k,v)
    ex = Mock()
    x = X.Btc5mExecutor._build_clip_ready
    state = dict(fills=[(UP,D(".50"),D(".225"))], qty={UP:D(".50"),DOWN:D(0)},
                 cost={UP:D(".225"),DOWN:D(0)},pending=[(DOWN,D(".5"),D(".44"),D(0))])
    w = dict(side=UP,qty=D(".1"),price=D(".37"))
    def reason():
        return x(ex, "m", None, state, state, w)
    ex.live_orders.return_value = {}
    assert reason() == "BUILD_NEEDS_LIVE_COMPLEMENT"
    r = dict(market="m", state=X.LIVE, side=DOWN, venue_order_id="a", post_only=True, price=".44")
    ex.live_orders.return_value = {"a": r}
    assert x(ex,"m",None,state,dict(state,pending=[]),w) == "BUILD_STATE_CHANGED"
    ex._reservation_cap.return_value=(D(1), None)
    assert reason() == "BUILD_FEE_ROOM_UNKNOWN"
    def cap(m,t,out):
        out["scaled_campaign_loss_budget_usd"] = ".28"
        return D("2"), None
    ex._reservation_cap.side_effect=cap
    ex._resv_fee=X.Btc5mExecutor._resv_fee
    ex._scaled_loss_fault.return_value=("CAMPAIGN_LOSS_HALT",None)
    assert reason() == "BUILD_FEE_ROOM"
    assert D(ex._scaled_loss_fault.call_args.args[-1]["scaled_campaign_loss_budget_usd"]) == D(".26")
    ex._scaled_loss_fault.return_value=None
    assert reason() is None
    r["cancel_requested"]=True
    assert reason() == "BUILD_NEEDS_LIVE_COMPLEMENT"


def test_resolution_requires_exact_on():
    for mode in ("ON","on","OFF"):
        assert R.execution_resolution_doc({FLAG:mode})["execution_resolved"][FLAG] is (mode == "ON")


@pytest.mark.parametrize("n,expected", [
    (0, "-.0250"), (1, "-.0310"), (2, "-.0166"), (3, "-.0226"),
    (4, "-.0082"), (5, "-.0142"), (6, ".0002")])
def test_repair_with_all_switches_after_taker_fee(tmp_path, monkeypatch, n, expected):
    from tests import test_l5_btc5m_incremental_repair as IR
    for k, v in ENV.items():
        monkeypatch.setitem(IP.PROD, k, v)
    sim, st = IR.run(tmp_path, monkeypatch, IR.CYCLES[:n])
    assert W.floor(st["qty"], st["cost"]) == D(expected)
    assert len(st["fills"]) == n + 2
    assert sum(c for s, q, c in st["fills"][:2]) == D(".525")
    if n:
        # Once the 5c maker rests, its size must not jump from .12 to
        # .39 and trigger alternating cancellations on a steady book.
        assert [z[2:] for z in sim.posts if 55 < z[0] < 75] == [(D(".05"), D(".12"))]
    if n == 6:
        assert st["qty"] == {UP: D(".86"), DOWN: D(".86")}
        assert W.payoffs(st["qty"], st["cost"]) == {UP: D(expected), DOWN: D(expected)}


@pytest.mark.parametrize("h,paid,rest,limit,bid,ask,age,t,depth", [
    # Dec 22 14:55, 15:00, 15:30. Recheck the recorded proposed bid and
    # computed limit. No assertion about an alternate fill or settlement.
    (DOWN, ".220", ".45", ".48", ".58", ".59", ".008", "71.41", "624.28"),
    (UP,   ".240", ".41", ".45", ".46", ".47", ".040", "83.28", "122.71"),
    (DOWN, ".225", ".46", ".48", ".52", ".53", ".058", "90.81", "1180")])
def test_recorded_uneven_opening_quotes(monkeypatch, h, paid, rest, limit, bid, ask, age, t, depth):
    s = scenario(monkeypatch, h)
    l = s["orders"][0]["side"]
    s["book"].update(bid=bid, ask=ask, age_s=age)
    s["book"]["bid_shares" if l == UP else "ask_shares"] = depth
    s["t"] = D(t)
    s["fills"] = [(h, D(".5"), D(paid))]
    s["cost"][h] = D(paid)
    s["orders"][0]["price"] = D(rest)
    s["own"] = [(l, D(".5"), D(rest))]
    s["completion"]["cap_accumulation"] = limit
    w, tr = W.position_bid(**s)
    assert w["price"] == D(limit) < W.ask_of(l, s["book"])
    assert D(tr["floor_if_filled"]) == D(".5") - D(paid) - D(".5")*D(limit)


@pytest.mark.parametrize("budget,ok", [(".2819",False), (".2820",True)])
def test_real_campaign_loss_check_leaves_room_for_taker_fee(tmp_path, monkeypatch, budget, ok):
    from datetime import datetime, timezone
    now = datetime(2026, 12, 22, 15, 30, tzinfo=timezone.utc)
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv(X.RESV.PATH_ENV, str(tmp_path / "holds.json"))
    monkeypatch.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)
    ex = X.Btc5mExecutor(Mock(spec=[]), str(tmp_path / "orders.json"), now_fn=lambda: now)
    ex._step_loss_room = D("1")
    monkeypatch.setattr(ex, "size_scaled", lambda: True)
    m = IP.F.M0
    ex._ledger["inventory"][m] = {UP: dict(qty=".50", cost=".225"), DOWN: dict(qty="0", cost="0")}
    rows = ex._ledger["orders"]
    for key, side, px, state, qty, paid in [
            ("a", UP, ".45", X.FILLED, ".5", ".225"), ("b", DOWN, ".44", X.LIVE, "0", "0")]:
        rows[key] = dict(market=m, side=side, filled_cost=paid, filled_qty=qty, qty=".50",
                         price=px, post_only=True, state=state, venue_order_id=key,
                         created_at=now.isoformat(), reason=W.REASON, open_pair=True)
    def cap(market, when, exposure):
        exposure["scaled_campaign_loss_budget_usd"] = budget
        return D("2"), None
    monkeypatch.setattr(ex, "_reservation_cap", cap)
    st = ex._profit_lock_state(m)
    assert st["ok"]
    assert ex.market_worst_loss(m, now, [(UP, D(".1"), D(".37"))]) == D(".262")
    reason = ex._build_clip_ready(m, now, st, st, dict(side=UP, qty=D(".10"), price=D(".37")))
    assert reason == (None if ok else "BUILD_FEE_ROOM")


@pytest.mark.parametrize("when", ["prepair", "taker"])
def test_uncertain_submission_never_replaced(tmp_path, monkeypatch, when):
    def inject(sim):
        v = sim.venue
        send, listed = v.submit, v.open_orders
        # Real venue rows have no client order ID. The ordinary fake
        # echoes it, allowing the long-standing exact recovery to succeed.
        v.open_orders = lambda: [{k: x for k, x in row.items() if k != "clientOrderId"}
                                 for row in listed()]
        sim.failed = []

        def submit(order):
            target = (order["side"] == UP and sim._t() > 0) if when == "prepair" else not order["post_only"]
            if target and not sim.failed:
                sim.failed.append(sim._t())
                sim.lost = send(order)["order_id"]
                raise ConnectionError("lost acknowledgement")
            return send(order)
        v.submit = submit
    sim = run(tmp_path, monkeypatch, rows=OPEN + [(65., ".50", ".51")], extra=inject)
    assert len(sim.failed) == 1 and sim.unconfirmed_cross == []
    uncertain, = [r for r in sim.ex._ledger["orders"].values() if r["state"] == X.UNCERTAIN]
    assert not uncertain.get("venue_order_id") and D(uncertain["filled_qty"]) == 0
    assert not any(oid == sim.lost for oid, _ in sim.venue.cancelled)
    assert not [e for e in C.sends(sim) if e[1] > sim.failed[0]]
    assert len(IP.W.takers(sim)) <= 1
