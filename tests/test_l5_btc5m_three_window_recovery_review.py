"""Offline reduced-limit recovery review. Dec 18 base70 fixture, fresh
synthetic documents, not a release or live authorization. Displayed
liquidity at simulated arrival is conditional, never live fill evidence.
"""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from tests.test_l5_btc5m_r10_admission import A, LANE
from tests.test_l5_btc5m_winwin_live_fix2 import T0, ISSUED, CID


@pytest.fixture
def lane(monkeypatch):
    stage = dict(stage="0.5x3", contracts="0.50", windows="3", scaling="OPEN_QTY",
                 exposure_usd="1.00", side_usd="1.00", campaign_loss_usd="0.50",
                 daily_loss_usd="4", window_loss_usd="0.50", unmatched_usd="0.40",
                 taker_allowance_usd="0.04", taker_allowance_per_contract_usd="0.08")
    monkeypatch.setattr(P, "STAGE_TABLE", stage)
    kw = dict(t0=T0, issued=ISSUED, deployment=CID, n=3,
              accumulation=True, loss_usd="0.50", maker_only=False,
              window_loss_usd="0.50", exposure_usd="1.00", daily_loss_usd="4",
              stop_k="3", stop_usd="0.15")
    pkg = P.build(campaign_id=CID, accumulation_all=True, dynamic_accum=True,
                  open_qty="0.50", window_loss_usd_all="0.50", unmatched_usd="0.40",
                  release_sha="0"*40, hard_expiry=T0+dt.timedelta(minutes=15),
                  ww_open_taker_pair_cap="1.15", ww_open_taker_max_loss_usd=".04",
                  ww_open_taker_wait_s=30, ww_open_taker_move_ticks=20, **kw)
    assert not P.validate(pkg, **kw)
    arm = P.arm_set(pkg, dict(P.winwin_phased_vars(True, mode=2, two_sided_open=True),
                              L5_BTC5M_CAMPAIGN="ON", L5_BTC5M_ACCUMULATION="ALL"))
    # Existing dated fixture for strategy settings only. Its older S1 limits
    # do not belong to an all-window stage, and its authority is never copied.
    exclude = set(arm) | set(A.DOC_KEYS) | {"L5_BTC5M_STAGE_LIMITS",
                "L5_BTC5M_SIZE_AB_QTYS", "L5_BTC5M_SIZE_S1_LIMITS"}
    extras = {k: v for k, v in A.proposed(LANE, ".5", scaled=True).items()
              if k not in exclude and k.startswith("L5_BTC5M_")
              and not k.startswith("L5_BTC5M_HARD_EXPIRY")}
    merged = dict(arm, **extras)
    merged[X.TAKER_FEE_BOOKING_FLOOR_ENV] = "ON"
    merged[X.STRADDLE_PAYOFF_SIZING_ENV] = "ON"
    assert all(merged.get(k) in (None, "", "OFF") for k in X.OPEN_EXPERIMENTS)
    assert not P.validate(merged, **kw)
    assert not P.stage_failures(merged)
    assert json.loads(merged["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is True
    assert A.campaign_cap(merged) == D(".50")
    return merged


@pytest.mark.parametrize("lockin", [False, True])
def test_submission_capability_is_distinct_from_filled_recovery(lane, lockin):
    settings = dict(lane)
    if lockin:
        settings[MH.FB_LOCKIN_TRIGGER_ENV] = "0.00"
        settings[X.FB_LOCKIN_RECHECK_ENV] = "ON"
    r = A.simulate_admission(settings)
    assert r["ok"] and set(r["capabilities"].values()) == {"PASS"}
    assert not r["reservation_refusals"]
    assert not r["runs"]["stranded_mild"]["recovery_check"]["ok"]


def exercise(tmp, mp, lane, *, losses=(), depth=".50", bounce=False,
             slip="0", lockin=False):
    settings = dict(lane)
    if lockin:
        settings[MH.FB_LOCKIN_TRIGGER_ENV] = "0.00"
        settings[X.FB_LOCKIN_RECHECK_ENV] = "ON"
    prior = {P.slug(T0-dt.timedelta(minutes=5*(i+1))): "-" + x
             for i, x in enumerate(losses)}
    acct = A._account_doc

    def doc(*args):
        result = acct(*args)
        risk = result["account_risk"]
        risk["retired_results_utc_day"] = dict(utc_day=risk["utc_day"], results=prior)
        risk["utc_day_realized_usd"] = str(sum(map(D, prior.values()), D(0)))
        return result

    mp.setattr(A, "_account_doc", doc)

    def prep(sim):
        for i, (market, pnl) in enumerate(prior.items()):
            sim.ex._ledger["settled"][market] = dict(
                settlement_pnl=pnl, settled_at=(T0-dt.timedelta(seconds=i*300+1)).isoformat())
        assert sim.ex._save_or_halt()

    events = []
    remaining = D(depth)
    points = ([(0, .5), (8, .5), (14, .55), (34, .55), (35, .48), (300, .48)]
              if bounce else A.SCENARIOS["stranded_mild"])

    def arrival(sim, oid, intent):
        nonlocal remaining
        if intent["post_only"]:
            return
        assert intent["reason"] == "TAKER_OPEN_COMPLETE"
        book = sim.path(sim.clock()-T0.timestamp())
        offer = D(book["ask"]) if intent["side"] == "UP" else 1-D(book["bid"])
        offer += D(slip)
        limit = D(str(intent["price"]))
        qty = min(remaining, D(str(intent["qty"]))) if offer <= limit else D(0)
        events.append((sim.clock()-T0.timestamp(), intent["side"], offer, limit, qty))
        if qty:
            sim.venue.fill(oid, qty)
            remaining -= qty

    def inspect(sim, out):
        out["working"] = list(sim.ex.live_orders())

    result = A.run_scenario(settings, "stranded_mild", points, conservative=D(".7604"),
                            venue=D("20.7"), workdir=str(tmp), prepare=prep,
                            post_submit=arrival, inspect=inspect)
    assert not result.get("error") and result["preflight"] == "PASSED"
    assert result["reconcile"]["qty_match"] and not result["working"]
    assert all(D(o["qty"]) <= D(".50") for o in result["orders"])
    return result, events


@pytest.mark.parametrize("depth,slip,net", [
    ("0.50", "0", "-.0300"), ("0.25", "0", "-.1275"),
    ("0", "0", "-.2250"), ("0.50", ".02", "-.2250")])
@pytest.mark.parametrize("losses", [(), (".225",)])
def test_arrival_depth_and_prior_loss(tmp_path, monkeypatch, lane, depth, slip, net, losses):
    r, events = exercise(tmp_path, monkeypatch, lane, losses=losses, depth=depth, slip=slip)
    assert len(events) == 1
    assert r["recovery_check"]["ok"] is (D(depth) == D(".50") and D(slip) == 0)
    rec = r["reconcile"]
    assert D(rec["payoff_if_down_usd"]) == D(net)
    assert D(rec["payoff_if_up_usd"]) >= D(net)
    assert sum(map(D, losses)) + max(D(0), -D(net)) <= D(".50")


@pytest.mark.parametrize("lockin,at", [(False, 45), (True, 35)])
def test_existing_lockin_trigger_preserves_profitable_recovery(tmp_path, monkeypatch, lane, lockin, at):
    r, events = exercise(tmp_path, monkeypatch, lane, bounce=True, lockin=lockin)
    assert events == [(at, "UP", D(".49"), D(".50"), D(".50"))]
    rec = r["reconcile"]
    assert D(rec["payoff_if_up_usd"]) == D(rec["payoff_if_down_usd"]) == D(".005")
    assert r["recovery_check"]["ok"]


@pytest.mark.parametrize("bounce", [False, True])
def test_third_opening_refused_after_two_stranded_losses(tmp_path, monkeypatch, lane, bounce):
    r, events = exercise(tmp_path, monkeypatch, lane, losses=(".225", ".225"),
                         bounce=bounce, lockin=True)
    assert not events and r["sent"] == 0
    assert r["refusals"]["OPEN_PAIR_OR_SKIP:SET_PRECHECK:CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"]


def test_exact_review_schedule_and_expiry_release_pin(tmp_path, monkeypatch, lane):
    from src import l5_btc5m_readiness as READY
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    monkeypatch.setattr(F, "package", lambda: ({}, lane))
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating)
    # Run the real release-pin check, including when called under tests/conftest.py.
    # This zero SHA belongs only to the synthetic package built above.
    when = T0 + dt.timedelta(seconds=1)
    monkeypatch.setenv(X.MARKET_ENV, F.M0)
    for wrong, why in [(None, "RUNNING_SHA_UNKNOWN"), ("1" * 40, "RELEASE_SHA_MISMATCH")]:
        if wrong is None:
            monkeypatch.delenv(READY.RUNNING_SHA_ENV, raising=False)
        else:
            monkeypatch.setenv(READY.RUNNING_SHA_ENV, wrong)
        v = READY.evaluate(market=F.M0, now=when)
        assert not v["ready"] and "release_pin:" + why in v["blockers"]
    monkeypatch.setenv(READY.RUNNING_SHA_ENV, "0" * 40)
    for i in (-1, 0, 1, 2, 3):
        when = T0 + dt.timedelta(minutes=i * 5, seconds=1)
        market = P.slug(T0+dt.timedelta(minutes=i * 5))
        monkeypatch.setenv(X.MARKET_ENV, market)
        verdict = READY.evaluate(market=market, now=when)
        assert verdict["ready"] is (0 <= i < 3), verdict["blockers"]
    monkeypatch.setenv(X.LIVE_ENV, "")
    monkeypatch.setenv(X.MARKET_ENV, F.M0)
    assert not READY.evaluate(market=F.M0, now=T0+dt.timedelta(seconds=1))["ready"]


@pytest.mark.parametrize("depths,bounces,expected", [
    (("0",) * 3, (), ("-.225", "-.225", "0")),
    ((".25",) * 3, (), ("-.1275",) * 3),
    ((".50",) * 3, (), ("-.0300",) * 3),
    ((".50",) * 3, (0, 1, 2), (".005",) * 3),
    (("0", ".50", ".25"), (1,), ("-.225", ".005", "-.1275")),
])
def test_sequential_recovery_release_pin(tmp_path, monkeypatch, lane, depths, bounces, expected):
    """Three production Sessions on one simulated venue, clock, ledger,
    campaign, claim and reservation path. Simulated DOWN settlements publish
    immediately at close. Liquidity, fees and taker execution at the limit
    are assumptions. No seeded losses or reseeding between windows.
    """
    import contextlib
    import os
    from src import l5_behaviour_probe as PROBE
    from src import l5_btc5m_readiness as READY
    from src import l5_btc5m_runner as R
    from tests import test_l5_btc5m_winwin_live_fix2 as F

    for k in list(os.environ):
        if k.startswith(("L5_", "PMUS_")):
            monkeypatch.delenv(k)
    extra = dict(A.SERVICE_ENV)
    extra["RAILWAY_DEPLOYMENT_ID"] = CID
    extra[READY.RUNNING_SHA_ENV] = "0" * 40
    extra["L5_SHARED_RESERVATION"] = str(tmp_path / "reserve.json")
    monkeypatch.setattr(F, "package", lambda: ({}, lane))
    mild = A._lin(A.SCENARIOS["stranded_mild"])
    rebound = A._lin([(0, .5), (8, .5), (14, .55), (34, .55), (35, .48), (300, .48)])

    def path(t):
        j = max(0, min(2, int(t // 300)))
        return (rebound if j in bounces else mild)(t - j * 300)

    sim = F.Sim(tmp_path, monkeypatch, path, settle_px="0", extra_env=extra)
    sim.ex._ev_waiver_fn = PROBE.evaluate
    retired, crosses = {}, []
    submit, order, positions = sim.venue.submit, sim.venue.order, sim.venue.positions
    sim.venue.positions = lambda: [p for p in positions() if p["marketSlug"] not in retired]

    def arrival(intent):
        response = submit(intent)
        if not intent["post_only"]:
            book = path(sim.clock() - T0.timestamp())
            offer = D(book["ask"]) if intent["side"] == "UP" else 1 - D(book["bid"])
            assert offer <= D(intent["price"]) and D(intent["qty"]) == D(".50")
            crosses.append((intent["market"], intent["reason"], intent["side"]))
            if D(depths[i]):
                sim.venue.fill(response["order_id"], D(depths[i]))
        return response

    def with_fee(oid):
        row = order(oid)
        if not sim.venue.by_oid[oid]["post_only"]:
            fee = {D(0): "0", D(".25"): ".01", D(".50"): ".02"}[D(row["cumQuantity"])]
            row["commissionNotionalTotalCollected"] = {"value": fee}
        return row

    def risk(now, own):
        total = sum(map(D, retired.values()), D(0))
        doc = A._account_doc(now, D(".7604") + total, D("20.70"))
        r = doc["account_risk"]
        r["lifetime_realized_usd"] = str(D("-81.30") + total)
        r["retired_results_utc_day"] = dict(utc_day=r["utc_day"], results=dict(retired))
        r["utc_day_realized_usd"] = str(total)
        return R.account_risk(url="http://account.invalid/registry", now=now,
                              own_unaccounted=own, fetch=lambda _: doc,
                              own_pending=lambda: R.own_pending_reserve_context(sim.ex, now))

    sim.venue.order, sim.venue.submit = with_fee, arrival
    for i in range(3):
        start = T0 + dt.timedelta(seconds=i * 300)
        market = P.slug(start)
        monkeypatch.setenv(X.MARKET_ENV, market)
        sim.venue.settle_after_s = 300 * (i + 1)
        prior = {m: D(v) for m, v in retired.items()}
        assert sim.ex.day_settled_by_market() == prior
        verdict = X.campaign_loss_verdict(X.campaign_loss_halt_doc(), sim.ex.settled_history(), start)
        assert verdict["ok"] and set(verdict["markets"]) == set(prior)
        assert D(verdict["room_usd"]) == D(".50") + sum(min(0, p) for p in prior.values())
        session = R.Session(
            market=market, executor=sim.ex, transport=sim.venue,
            root=str(tmp_path / "root"), book_fn=sim._book,
            p_fn=lambda *_: {"ok": True, "p_up": "0.63"}, risk_fn=risk,
            halt_fn=F.TR.ok_halt, clock=sim.clock, sleep=sim.clock.sleep,
            max_windows=3, bounds_fn=lambda _, s=start: {
                "start": s.isoformat(),
                "end": (s + dt.timedelta(seconds=300)).isoformat(),
                "source": "VENUE"})
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
            report = session.run()
        assert report.get("transport_armed") and report["reconcile"]["agrees"]
        assert report["submit_uncertain"] == 0 and not sim.ex.live_orders()
        assert not sim.venue.open_orders() and not sim.ex.pending_settlement()
        assert sim.ex.sync_reservation()["ok"] and D(X.RESV.aggregate()["usd"]) == 0
        rec = A._reconcile(sim.ex, market)
        assert rec["qty_match"]
        net = D(report["settled_net_usd"])
        assert net == D(rec["payoff_if_down_usd"]) == D(expected[i])
        assert sim.ex.day_settled_by_market()[market] == net
        assert report["settlement"]["fees_in_cost"]
        retired[market] = str(net)
        if net == 0:
            assert report["submitted"] == 0
            why = "OPEN_PAIR_OR_SKIP:SET_PRECHECK:CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"
            assert any(why in (e.get("refused") or []) for e in session.events)
        else:
            side = "UP" if i in bounces else "DOWN"
            assert crosses[i:] == [(market, "TAKER_OPEN_COMPLETE", side)]
            assert D(rec["ledger_qty"][side]) == D(depths[i])
            assert D(rec["ledger_qty"]["DOWN" if side == "UP" else "UP"]) == D(".50")
    assert sim.ex.day_settled_by_market() == {m: D(v) for m, v in retired.items()}
