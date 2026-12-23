"""Synthetic maker-only windows. An add is exposure until the other side
actually fills. No use of live settings, real account or trading transport.
"""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as W
from tests import l5_btc5m_prepair_activity as activity
from tests import test_l5_btc5m_combined_accum_recovery as C
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_prepair_accum as PP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401
from tests.test_l5_btc5m_pairfirst import CFG
from tests.test_l5_btc5m_r10_admission import A, LANE
from tests.test_l5_btc5m_winwin_live_fix2 import T0, ISSUED, CID

START, SWINGS = activity.START, activity.SWINGS


@pytest.fixture
def maker(monkeypatch):
    # Reconstruct the three-window review from the dated fixture. Use the
    # existing opt-ins, leaving general C6 replenishment and takers off.
    stage = dict(stage="0.5x3", contracts="0.50", windows="3", scaling="OPEN_QTY",
                 exposure_usd="1.00", side_usd="1.00", campaign_loss_usd="0.50",
                 daily_loss_usd="4", window_loss_usd="0.50", unmatched_usd="0.40",
                 taker_allowance_usd="0.04", taker_allowance_per_contract_usd="0.08")
    monkeypatch.setattr(P, "STAGE_TABLE", stage)
    kw = dict(t0=T0, issued=ISSUED, deployment=CID, n=3,
              accumulation=True, loss_usd="0.50", maker_only=True,
              window_loss_usd="0.50", exposure_usd="1.00", daily_loss_usd="4",
              stop_k="3", stop_usd="0.15")
    pkg = P.build(campaign_id=CID, accumulation_all=True, dynamic_accum=True,
                  open_qty="0.50", window_loss_usd_all="0.50", unmatched_usd="0.40",
                  release_sha="0"*40, hard_expiry=T0+dt.timedelta(minutes=15), **kw)
    arm = P.arm_set(pkg, dict(L5_BTC5M_CAMPAIGN="ON", L5_BTC5M_ACCUMULATION="ALL"))
    exclude = set(arm) | set(A.DOC_KEYS) | {"L5_BTC5M_STAGE_LIMITS",
                "L5_BTC5M_SIZE_AB_QTYS", "L5_BTC5M_SIZE_S1_LIMITS"}
    extras = {k: v for k, v in A.proposed(LANE, ".5", scaled=True).items()
              if k not in exclude and k.startswith("L5_BTC5M_")
              and not k.startswith(("L5_BTC5M_HARD_EXPIRY", "L5_BTC5M_WW_OPEN_TAKER_"))}
    base = dict(arm, **extras)
    flags = ("SIMUL_OPEN WHOLEPOS_SIZING WHOLEPOS_SURPLUS WHOLE_POSITION_REBALANCE WW_FILL_REASSESS "
             "WW_PAYOFF_SLOTS OPEN_MOVE_FROM_FILL FINISHED_WINDOW_WORST_CASE PREV_WINDOW_READ_RETRY "
             "RUNTIME_CONSERVATIVE_LIFETIME RELEASE_PIN OPEN_PAIR_LINK_ON_SECOND OPEN_PAIR_ABORT_ONCE "
             "OPEN_REDECIDE_STABLE OPEN_PRECLAIM_RECHECK LATENCY_DETAIL PREPARE_IO_DETAIL LATENCY_MEASURE")
    base.update({"L5_BTC5M_" + key: "ON" for key in flags.split()})
    base.update(L5_BTC5M_STRADDLE_MAX_SIDE_USD="1.00", L5_BTC5M_WW_PROFIT_KEEP='{"retain":0.60}',
                L5_BTC5M_WW_FINISH_GAP="REPAIR", L5_BTC5M_KEEP_VALID_RESTING="1",
                L5_BTC5M_OPEN_PATIENT_WAIT_S="30")
    env = {**base, W.PREPAIR_ACCUM_ENV: "ON", DI.PARAMS_ENV: '{"speculative":"ON"}'}
    assert DI.engine_config(env)["replenish"] == "OFF"
    assert not A.limits_not_raised(base, env) and not P.validate(env, **kw)
    assert not P.stage_failures(env) and not X.blocked_open_experiments(env)
    assert json.loads(env["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    assert env.get(X.WW_OPEN_TAKER_ENV) != "ON"
    return env


def exercise(tmp, env, points, heavy="UP"):
    def inspect(sim, out):
        out["coverage"] = [v for e in sim.steps()
                           if (v := (e.get("winwin_set") or {}).get("prepair_coverage"))]
        out["working"] = list(sim.ex.live_orders())
    if heavy == "DOWN":
        points = [(t, round(1-m, 3)) for t, m in points]
    r = A.run_scenario(env, "maker", points, conservative=D(".7604"),
                       venue=D("20.7"), workdir=str(tmp), inspect=inspect)
    assert not r.get("error") and r["preflight"] == "PASSED"
    assert r["reconcile"]["qty_match"] and not r["working"]
    assert not r["first_reservation_refusal"] and r["orders"]
    assert all(o["post_only"] and D(o["qty"]) <= D(".50") for o in r["orders"])
    assert D(r["peak_reserved_gross_usd"]) <= D("1")
    assert D(r["peak_worst_case_loss_usd"]) <= D(".50")
    return r


def floor(r):
    return min(D(r["reconcile"]["payoff_if_" + s + "_usd"]) for s in ("up", "down"))


@pytest.mark.parametrize("heavy,light", [("UP", "DOWN"), ("DOWN", "UP")])
def test_covered_add_then_replenish_after_reversals(tmp_path, maker, heavy, light):
    r = exercise(tmp_path, maker, SWINGS, heavy)
    orders = r["orders"]
    assert {o["side"] for o in orders[:2]} == {heavy, light}
    assert all(D(o["qty"]) == D(".50") for o in orders[:2])
    add, balance = orders[2:4]
    assert add["side"] == heavy and D(add["price"]) == D(".38") and D(add["qty"]) == D(".10")
    assert add["inv_before"] == {heavy: "0.50", light: "0"}
    # The add filled, the original opposite bid is still in queue. Only
    # after that .50 actually fills is the remaining .10 sent.
    assert any(D(v["gap"]) == D(".60") and D(v["quoted"]) == D(".50")
               and D(v["residual"]) == D(".10") for v in r["coverage"])
    assert balance["side"] == light and D(balance["qty"]) == D(".10")
    assert balance["inv_before"] == {heavy: "0.60", light: "0.50"}
    assert {o["side"] for o in orders[4:]} == {heavy, light}
    assert set(map(D, r["reconcile"]["ledger_qty"].values())) == {D(".77")}
    assert floor(r) == D(".0702")
    # The separate admission test for a taker fill must still fail.
    assert not r["recovery_check"]["ok"] and not r["recovery_check"]["attempts"]


@pytest.mark.parametrize("peak,worst", [(.51, "-.0080"), (.52, ".0024")])
def test_short_bounce_with_continuous_completion(tmp_path, maker, peak, worst):
    env = {**maker, W.COMPLETION_CONT_ENV: "ON"}
    path = START + [(100, peak), (110, peak), (115, .38), (300, .38)]
    control = exercise(tmp_path, {**env, W.PREPAIR_ACCUM_ENV: "OFF"}, path)
    assert floor(control) == D("-.225") and not control["coverage"]
    r = exercise(tmp_path, env, path)
    assert floor(r) == D(worst)
    q = r["reconcile"]["ledger_qty"]
    assert D(q["UP"]) == D(".60") and D(q["DOWN"]) < D(".60")
    if peak == .52:
        assert D(q["DOWN"]) == D(".52")


@pytest.mark.parametrize("override,expected", [
    ({}, ".60"), ({DI.PARAMS_ENV: '{"speculative":"OFF"}'}, ".50"),
    ({W.PREPAIR_ACCUM_ENV: "on"}, ".50")])
def test_one_way_move_keeps_working_missing_side_inside_budget(tmp_path, maker, override, expected):
    r = exercise(tmp_path, {**maker, **override}, A.SCENARIOS["stranded"])
    q = r["reconcile"]["ledger_qty"]
    assert D(q["UP"]) == D(expected) and not D(q["DOWN"])
    assert floor(r) == (D("-.263") if not override else D("-.225"))
    assert floor(r) >= -D(".225") - W.PREPAIR_INCREMENT_USD
    assert any(o["t"] >= 210 and o["side"] == "DOWN" for o in r["orders"])
    assert all(o["side"] != "UP" for o in r["orders"] if o["t"] >= 210)


@pytest.mark.parametrize("heavy,light", [("UP", "DOWN"), ("DOWN", "UP")])
def test_uncovered_resting_add_is_removed(monkeypatch, heavy, light):
    monkeypatch.delenv(W.OPEN_QTY_ENV, raising=False)
    qty = {heavy: D(".62"), light: D(".10")}
    comp = dict(side=light, qty=D(".52"), price=D(".45"), post_only=True, kind="COMPLEMENT")
    add = {"side": heavy, "qty": D(".05"), "price": D(".14"), "class": "PREPAIR", "post_only": True}
    old = (heavy, add["qty"], add["price"])
    for own in [[], [old], [old, (light, D(".50"), D(".45"))]]:
        keep, tr = W.prepair_coverage(orders=[add, comp], qty=qty, cfg=CFG, confirmed=own)
        assert [o["side"] for o in keep] == [light] and keep[0]["qty"] == D(".52")
        assert tr["why"] == "AWAIT_CONFIRMED_COMPLEMENT"
    keep, _ = W.prepair_coverage(orders=[add, comp], qty=qty, cfg=CFG,
                                 confirmed=[(light, D(".52"), D(".45"))])
    assert keep[0]["prepair_cover"] and keep[1]["prepair_add"]
    assert W.prepair_coverage(orders=[add], qty=qty, cfg=CFG, confirmed=[])[0] == []


def test_whole_set_and_complement_refusal_cannot_leave_a_solo_add(tmp_path, monkeypatch):
    decisions = []

    def inject(sim):
        check = sim.ex._winwin_set_precheck

        def precheck(market, now, orders, *args, **kwargs):
            if sim._t() > 0:
                kinds = [o["kind"] for o in orders]
                decisions.append(kinds)
                if "COMPLEMENT" in kinds:
                    return {"ok": False, "why": "SHARED_RESERVATION"}
            return check(market, now, orders, *args, **kwargs)
        sim.ex._winwin_set_precheck = precheck

    # Scripted withdrawal of the first missing bid on a changed book.
    # The replacement pair fails precheck. The add alone would fit.
    env = {**PP.ENV, W.FINISH_GAP_ENV: "OFF", W.ATOMIC_SET_ENV: "ON"}
    sim = C.run(tmp_path, monkeypatch, C.REV, env, extra=inject)
    IP.invariants(sim, takers=0)
    assert ["COMPLEMENT", "EXTEND"] in decisions and ["COMPLEMENT"] in decisions
    assert ["EXTEND"] not in decisions
    assert not [e for e in C.sends(sim) if e[2] == "UP" and e[1] >= 70]


@pytest.mark.parametrize("restart,lag", [((), 0), ((47.,), 0), ((), 3)])
def test_missing_bid_resized_after_a_fill_without_stage_cap(tmp_path, monkeypatch, restart, lag):
    env = {**PP.ENV, W.FINISH_GAP_ENV: "ON"}
    sim = C.run(tmp_path, monkeypatch, C.REV, env, restart_at=restart, cancel_lag=lag)
    if lag:
        # The fake venue defers every cancellation, including at expiry.
        n = len(sim.venue.sent)
        for _ in range(lag):
            assert all(r["cancel_requested"] for r in sim.ex.live_orders().values())
            sim.ex.poll()
        assert not sim.ex.live_orders() and len(sim.venue.sent) == n
        assert sim.ex.settle(IP.F.M0, False)["provisional"] is False
        assert sim.ex.sync_reservation()["ok"]
    IP.invariants(sim, takers=0)
    # In unscaled mode the whole .62 may be bid at once. No reliance
    # on a smaller remaining order for the next discounted purchase.
    events = [e for e in sim.ev if 35 <= e[1] < 65]
    assert events[0][0:3] == ["CANCEL", 35., "DOWN"]
    replaced = [e for e in events if e[0] == "SEND"]
    assert replaced and replaced[0][2] == "DOWN" and D(replaced[0][4]) == D(".62")
    assert replaced[0][1] > (40 if lag else 35)
    # The .62 matched before the next .06 rung filled. Require actual
    # venue quantities after that rung, including across the restart.
    assert (IP.qty(sim, "UP"), IP.qty(sim, "DOWN")) == (D(".62"), D(".68"))
    assert C.A.venue_book(sim)[0] == {"UP": D(".62"), "DOWN": D(".68")}
    assert min(C.pay(sim).values()) == D(".0302")


def test_partial_add_recomputed_after_cancellation_race(tmp_path, monkeypatch):
    env = {**PP.ENV, W.FINISH_GAP_ENV: "ON"}
    sim = C.run(tmp_path, monkeypatch, C.REV, env,
                rec={"partial": (22., "UP", ".02"), "race_after": 22., "stale": (75., 90.)})
    IP.invariants(sim, takers=0)
    assert sim.partial and sim.race and not sim.stale_sends
    assert sim.race[0][2] == "DOWN"
    assert not [e for e in C.sends(sim) if 22 <= e[1] <= sim.race[0][0]]
    # Original opposite maker won the cancel race. The next missing-side
    # order must be for .02, with the .50 already on the venue ledger.
    light = [D(e[4]) for e in C.sends(sim) if e[2] == "DOWN" and 25 < e[1] < 65]
    assert light == [D(".02"), D(".11")]
    assert any(r["vq"]["UP"] == r["vq"]["DOWN"] == D(".61") for r in sim.trace)
    assert min(C.pay(sim).values()) == D(".0305")


def test_id_then_rejection_never_backs_an_add(tmp_path, monkeypatch):
    rejected = set()

    def inject(sim):
        v = sim.venue
        send, read = v.submit, v.order

        def submit(order):
            ack = send(order)
            if order["side"] == "DOWN" and sim._t() >= 35:
                oid = ack["order_id"]
                rejected.add(oid)
                v.retired.add(oid)
            return ack

        def order(oid):
            row = read(oid)
            if oid in rejected:
                return dict(row, state="ORDER_STATE_REJECTED", leavesQuantity="0")
            return row

        v.submit, v.order = submit, order

    sim = C.run(tmp_path, monkeypatch, C.REV, {**PP.ENV, W.FINISH_GAP_ENV: "ON"}, extra=inject)
    IP.invariants(sim, takers=0)
    assert rejected and all(sim.venue.reads[oid] > 0 for oid in rejected)
    assert not [e for e in C.sends(sim) if e[2] == "UP" and e[1] >= 35]
    assert IP.qty(sim, "DOWN") == 0 and IP.qty(sim, "UP") == D(".62")


@pytest.mark.parametrize("bad", [
    {"quantity": ".25", "leavesQuantity": ".25"}, {"quantity": ".25"},
    {"leavesQuantity": None}, {"id": "wrong-order"}])
def test_missing_or_contradictory_live_cover_cannot_back_add(tmp_path, monkeypatch, bad):
    changed = []

    def inject(sim):
        read = sim.venue.order

        def order(oid):
            row = read(oid)
            if (sim.venue.by_oid[oid]["side"] == "DOWN"
                    and row["state"] == "ORDER_STATE_NEW" and sim._t() >= 12):
                changed.append(oid)
                return dict(row, **bad)
            return row
        sim.venue.order = order

    sim = C.run(tmp_path, monkeypatch, C.REV, {**PP.ENV, W.FINISH_GAP_ENV: "ON"}, extra=inject)
    IP.invariants(sim, takers=0)
    assert changed
    assert not [e for e in C.sends(sim) if e[2] == "UP" and 12 <= e[1] < 65]
    assert IP.qty(sim, "UP") >= D(".50")


def test_activity_check_requires_effective_settings(maker):
    original = dict(maker)
    for name in (W.PREPAIR_ACCUM_ENV, DI.PARAMS_ENV, "L5_BTC5M_WW_CHEAP_LADDER",
                 "L5_BTC5M_WHOLEPOS_SIZING", "L5_BTC5M_WW_FILL_REASSESS"):
        with pytest.raises(ValueError):
            activity.check({k: v for k, v in maker.items() if k != name})
    with pytest.raises(ValueError):
        activity.check({**maker, X.WW_OPEN_TAKER_ENV: "ON"})
    got = activity.check(maker)
    assert maker == original and set(got) == {"UP", "DOWN"}
    for result in got.values():
        assert D(result["discounted_qty"]) == D(".10")
        assert D(result["rebalanced_qty"]) == D(".60")
        assert D(result["final_qty_each"]) == D(".77")


def test_activity_check_accepts_reprice_and_split_repair(maker):
    got = activity.check({**maker, W.COMPLETION_CONT_ENV: "ON"})
    assert set(got) == {"UP", "DOWN"}
    for result in got.values():
        assert D(result["discounted_qty"]) == D(".10")
        assert D(result["rebalanced_qty"]) == D(".60")
        assert D(result["final_qty_each"]) == D(".70")
