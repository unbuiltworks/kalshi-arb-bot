"""Three synthetic, spaced markets. One clock, venue, ledger and campaign.

The fake venue publishes DOWN at close. The displayed ask can disappear
between quoting and execution. Recovery fills are priced at their limit,
with the simulated venue reporting a rounded commission for each IOC.
"""
import contextlib
import datetime as dt
import os
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_execution as X
from src import l5_btc5m_hard_expiry as HX
from src import l5_btc5m_readiness as READY
from src import l5_btc5m_runner as R
from tests import l5_btc5m_admission_check as A
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.l5_btc5m_inventory_first_admission import lane_env
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package
from tests.test_l5_btc5m_package_inventory_first import COMMON, SPACED_15

START = SPACED_15[0]
EXPIRY = SPACED_15[-1] + dt.timedelta(minutes=5)
FEES = {D(0): "0", D(".25"): ".01", D(".50"): ".02"}


@pytest.fixture
def campaign(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith(("L5_", "PMUS_")):
            monkeypatch.delenv(k)
    args = COMMON + ["--winwin-phased", "2", "--two-sided-open", "--orders-per-window", "4",
                     "--position-cycle", "--ww-open-taker-pair-cap", "1.15",
                     "--ww-open-taker-max-loss-usd", "0.04", "--ww-open-taker-wait-s", "0",
                     "--ww-open-taker-move-ticks", "8"]
    lane = lane_env(_package(args)["arm_set"])
    import json
    assert lane[X.WW_OPEN_TAKER_WAIT_ENV] == "0"
    assert all(json.loads(lane[k])[X.FIRST_CHECK_FIELD] == X.FIRST_CHECK_POLICY
               for k in X.FIRST_CHECK_DOCS)
    assert X.resv_gross_loss_split_on(lane)
    assert lane[X.WINDOW_ORDER_CAP_ENV] == "4"
    assert lane["L5_BTC5M_WW_OPEN_TAKER_RECOVERY"] == "ON"
    assert lane[X.POSITION_CYCLE_ENV] == "ON" and not X.position_cycle_fault(lane, arming=True)
    monkeypatch.setattr(F, "T0", START)
    monkeypatch.setattr(F, "M0", P.slug(START))
    monkeypatch.setattr(F, "CID", "offline")
    monkeypatch.setattr(F, "package", lambda: ({}, lane))
    extra = dict(A.SERVICE_ENV)
    extra["RAILWAY_DEPLOYMENT_ID"] = "offline"
    extra[READY.RUNNING_SHA_ENV] = "0" * 40
    extra["L5_SHARED_RESERVATION"] = str(tmp_path / "reserve.json")
    mild = A._lin(A.SCENARIOS["stranded_mild"])
    # The venue states its fee coefficient: a crossing is refused without it.
    sim = F.Sim(tmp_path, monkeypatch,
                lambda t: dict(mild(max(0, t) % 900), fee_coefficient=D(".11")),
                settle_px="0", extra_env=extra)
    sim.ex._ev_waiver_fn = PROBE.evaluate
    return sim


@pytest.mark.parametrize("depth,expected", [
    ("0", ("-.240", "-.240", "0")),
    (".25", ("-.1325", "-.1325", "0")),
    (".50", ("-.0250",) * 3),
], ids=["third-window-refused", "partial-recovery", "full-recovery"])
def test_spaced_recovery(campaign, tmp_path, monkeypatch, depth, expected):
    sim = campaign
    retired, account, sends = {}, {}, []
    submit, order, positions = sim.venue.submit, sim.venue.order, sim.venue.positions
    sim.venue.positions = lambda: [p for p in positions() if p["marketSlug"] not in retired]

    def arrival(intent):
        response = submit(intent)
        sends.append((sim.clock(), dict(intent)))
        if not intent["post_only"]:
            oid = response["order_id"]
            if D(depth):
                sim.venue.fill(oid, D(depth))
            if oid not in sim.venue.full:
                sim.venue.retired.add(oid)
        return response

    def with_fee(oid):
        row = order(oid)
        row["marketSlug"] = sim.venue.by_oid[oid]["market"]
        if not sim.venue.by_oid[oid]["post_only"]:
            fee = FEES[D(row["cumQuantity"])]
            row["commissionNotionalTotalCollected"] = {"value": fee}
        return row

    def risk(now, own):
        total = sum(map(D, account.values()), D(0))
        doc = A._account_doc(now, D(".7604") + total, D("20.70"))
        r = doc["account_risk"]
        r["lifetime_realized_usd"] = str(D("-81.30") + total)
        r["retired_results_utc_day"] = dict(utc_day=r["utc_day"], results=dict(account))
        r["utc_day_realized_usd"] = str(total)
        return R.account_risk(url="http://account.invalid/registry", now=now,
                              own_unaccounted=own, fetch=lambda _: doc,
                              own_pending=lambda: R.own_pending_reserve_context(sim.ex, now))

    sim.venue.order, sim.venue.submit = with_fee, arrival
    for i, start in enumerate(SPACED_15):
        market = P.slug(start)
        if i:
            sim.clock.sleep(start.timestamp() - 40 - sim.clock())
        monkeypatch.setenv(X.MARKET_ENV, market)
        sim.venue.settle_after_s = (start - START).total_seconds() + 300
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
        first = len(sends)
        with open(os.devnull, "w") as sink, contextlib.redirect_stdout(sink):
            report = session.run()

        assert report.get("transport_armed") and report["reconcile"]["agrees"]
        assert report["reconcile_after_settlement"]["agrees"] and report["close"]["clean"]
        assert not report["settlement"]["unresolved_orders"]
        assert report["submit_uncertain"] == 0 and not sim.ex.live_orders()
        assert not sim.venue.open_orders() and not sim.ex.pending_settlement()
        assert sim.ex.sync_reservation()["ok"] and D(X.RESV.aggregate()["usd"]) == 0
        rec = A._reconcile(sim.ex, market)
        assert rec["qty_match"]
        net = D(report["settled_net_usd"])
        assert net == D(rec["payoff_if_down_usd"]) == D(expected[i])
        assert sim.ex.day_settled_by_market()[market] == net
        assert report["venue_fees"]["complete"]
        assert D(rec["fees_usd"]) == D(report["venue_fees"]["total_usd"]) == (D(FEES[D(depth)]) if net != 0 else D(0))
        retired[market] = str(net)
        # The account service compares gross redemption minus cost. Campaign
        # loss limits use the fee-inclusive net, checked before the next open.
        account[market] = str(sum((
            D(sim.venue.cum[oid]) * ((1 if o["side"] == "DOWN" else 0) - D(o["price"]))
            for oid, o in sim.venue.by_oid.items() if o["market"] == market), D(0)))
        assert D(account[market]) == D(report["settlement"]["settlement_pnl"])
        assert net == D(account[market]) - D(rec["fees_usd"])
        window = sends[first:]
        assert report["submitted"] == len(window) <= 8
        assert all(o["market"] == market and 0 <= t - start.timestamp() < 270
                   for t, o in window)
        if net == 0:
            assert not window and i == 2
            assert D(verdict["room_usd"]) == D(".50") + sum(map(D, expected[:2]))
            assert D(verdict["room_usd"]) < D(".24")
            why = "OPEN_PAIR_OR_SKIP:SET_PRECHECK:CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"
            assert any(why in (e.get("refused") or []) for e in session.events)
        else:
            (cross,) = [j for j, (_, order) in enumerate(window) if not order["post_only"]]
            at, taker = window[cross]
            assert taker["reason"] == "TAKER_OPEN_COMPLETE" and taker["side"] == "DOWN"
            assert D(taker["qty"]) == D(".50") and D(taker["price"]) == D(".53")
            assert at-start.timestamp() == 10
            assert cross == 2
            assert {o["side"] for _,o in window[:2]} == {"UP","DOWN"}
            assert all(t == start.timestamp() and o["post_only"] and D(o["qty"]) == D(".50")
                       and D(o["price"]) == D(".48") for t, o in window[:2])
            book = sim.path(at - START.timestamp())
            assert 1 - D(book["bid"]) == D(taker["price"])
            later = [o for _, o in window[cross + 1:]]
            assert all(o["post_only"] for o in later)
            if D(depth) == D(".50"):
                # The matched loss is final. No unspent recovery room
                # can fund a fresh directional order.
                assert net == -D(".0250")
                assert not later and len(window) == 3
                assert window[-1][0] - start.timestamp() == 10
            else:
                assert len(later) == 1 and later[0]["side"] == "DOWN"
                assert D(later[0]["price"]) == D(".50")
                assert D(later[0]["qty"]) == D(".50") - D(depth)
                assert window[-1][0] - start.timestamp() == 15
            assert net == -D(".24") + D(depth)*(1-D(".53")) - D(FEES[D(depth)])
            assert D(rec["ledger_qty"]["DOWN"]) == D(depth)
            assert D(rec["ledger_qty"]["UP"]) == D(".50")
    assert sim.ex.day_settled_by_market() == {m: D(v) for m, v in retired.items()}

    assert sum(map(D, retired.values())) == {"0": D("-.48"), ".25": D("-.265"), ".50": D("-.075")}[depth]
    assert HX.effective()["expiry"] == EXPIRY
    for market in (P.slug(SPACED_15[-1]), P.slug(EXPIRY)):
        monkeypatch.setenv(X.MARKET_ENV, market)
        late = READY.evaluate(market=market, now=EXPIRY + dt.timedelta(seconds=1))
        assert not late["ready"] and "hard_expiry:" + HX.EXPIRED in late["blockers"]
