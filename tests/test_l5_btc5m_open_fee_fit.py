"""Offline Session with real claims and reservations. Books, arrival depth and
account records are synthetic. The Dec 18 base70 fixture supplies the strategy.
"""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from tests.l5_btc5m_research_session import research_session  # noqa: F401

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.test_l5_btc5m_r10_admission import A, LANE


def run(path, mp, *, switch="ON", ask=".49", losses=(".22", ".24"), stop=".70",
        depth="0", reverse=False, bounce=None, late_hold=False, grant=True,
        lockin=False, cancel_fill=False, slip="0", stale=False, minimum=".01", buffer=False, delay_reservation=False):
    env = A.proposed(LANE, "0.5", scaled=True)
    if switch is not None:
        env[X.OPEN_FEE_FIT_ENV] = switch
    env[X.TAKER_SLIPPAGE_TICKS_ENV] = "0"
    env[X.TAKER_FEE_BOOKING_FLOOR_ENV] = "ON"
    if buffer:
        env[X.FEE_ROOM_ENV] = "ON"
    if lockin:
        env["L5_BTC5M_FB_LOCKIN_TRIGGER"] = "0.00"
        env[X.FB_LOCKIN_RECHECK_ENV] = "ON"
        env[X.WW_OPEN_TAKER_WAIT_ENV] = "200"
    if not grant:
        envelope = json.loads(env["L5_PERSISTENT_ENVELOPE"])
        envelope["taker_allowed"] = False
        env["L5_PERSISTENT_ENVELOPE"] = json.dumps(envelope)
    halt = json.loads(env[X.CAMPAIGN_LOSS_HALT_ENV])
    halt.update(max_loss_usd=stop, stop_consecutive_losses=3)
    env[X.CAMPAIGN_LOSS_HALT_ENV] = json.dumps(halt)
    prior = {F.PKG.slug(F.T0 - dt.timedelta(minutes=5*(i+1))): "-" + x
             for i, x in enumerate(losses)}
    acct = A._account_doc

    def doc(*args):
        d = acct(*args)
        r = d["account_risk"]
        r["retired_results_utc_day"] = dict(utc_day=r["utc_day"], results=prior)
        r["utc_day_realized_usd"] = str(sum(map(D, prior.values()), D(0)))
        return d

    mp.setattr(A, "_account_doc", doc)
    reserve = X.RESV.reserve
    raced = []

    def compete(**kw):
        if late_hold and not raced and kw.get("usd") == D(".1864"):
            # Another lane wins the lock between the quote and reserve.
            raced.append(reserve(lane="other", key="external", usd=".01",
                                 now=kw["now"], cap_usd=D("1")))
        return reserve(**kw)

    mp.setattr(X.RESV, "reserve", compete)

    def prep(sim):
        if delay_reservation:
            def delayed(**kw):
                result = compete(**kw)
                if kw.get("usd") == D(".1864"):
                    sim.clock.sleep(4)
                return result
            mp.setattr(X.RESV, "reserve", delayed)
        for i, (m, x) in enumerate(prior.items()):
            sim.ex._ledger["settled"][m] = dict(
                settlement_pnl=x, settled_at=(F.T0-dt.timedelta(seconds=300*i+1)).isoformat())
        assert sim.ex._save_or_halt()
        if cancel_fill:
            cancel = sim.venue.cancel

            def race(oid, *args, **kwargs):
                if sim.clock() - F.T0.timestamp() >= 35:
                    sim.venue.fill_on_cancel.add(oid)
                return cancel(oid, *args, **kwargs)

            mp.setattr(sim.venue, "cancel", race)
        if stale:
            real_price = X._TO().plan_light_partial

            def slow(**kw):
                p = real_price(**kw)
                if p.get("ok") and D(p["qty"]) == D(".36"):
                    sim.clock.sleep(4)
                return p

            mp.setattr(X._TO(), "plan_light_partial", slow)

    def inspect(sim, out):
        fb = [(s.get("maker_hybrid") or {}).get("fallback") or {} for s in sim.steps()]
        out["trace"] = [x for x in fb if x.get("fee_fit") or x.get("attempt") or x.get("raced_fill")]
        out["raced"] = raced
        out["working"] = list(sim.ex.live_orders())

    def book(t):
        mid = D(".50") if t < 10 else D(".55") if t < 35 else D(ask)-D(".01")
        if bounce and t >= 70:
            mid = D(bounce)
        if reverse:
            mid = 1 - mid
        return dict(bid=mid-D(".01"), ask=mid+D(".01"), age_s=.05,
                    bid_shares=500, ask_shares=500, min_trade_qty=minimum)

    def on_arrival(sim, oid, intent):
        if intent["post_only"]:
            return
        b = book(sim.clock() - F.T0.timestamp())
        offer = b["ask"] if intent["side"] == "UP" else 1 - b["bid"]
        if offer + D(slip) <= D(str(intent["price"])) and D(depth) > 0:
            sim.venue.fill(oid, min(D(depth), D(str(intent["qty"]))))

    r = A.run_scenario(env, "stranded_mild", book, conservative=D(".7604"),
                       venue=D("20"), workdir=str(path), prepare=prep,
                       inspect=inspect, post_submit=on_arrival)
    assert not r.get("error"), r.get("error")
    assert not r["working"] and r["reconcile"]["qty_match"]
    r["crosses"] = [o for o in r["orders"] if not o["post_only"]]
    return r


@pytest.mark.parametrize("ask", [".49", ".53"])
@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("depth", ["0", ".18", ".36"])
def test_reservation_and_fill(tmp_path, monkeypatch, ask, reverse, depth):
    r = run(tmp_path, monkeypatch, ask=ask, reverse=reverse, depth=depth)
    assert r["preflight"] == "PASSED"
    order, = r["crosses"]
    light = "DOWN" if reverse else "UP"
    assert order["side"] == light and D(order["qty"]) == D(".36")
    assert D(order["price"]) == D(ask) and order["reason"] == X.TAKER_OPEN_COMPLETE_REASON
    tr = r["trace"][0]
    assert D(tr["fee_fit"]["available_usd"]) == D(".015")
    assert D(tr["fee_fit"]["requested"]) == D(".50")
    assert D(tr["fee_fit"]["selected"]) == D(".36")
    assert tr["outcome"] == {"0": "NONE", ".18": "PARTIAL", ".36": "FILLED"}[depth]
    rec = r["reconcile"]
    fee = D(".01") if D(depth) else D(0)
    assert D(rec["fees_usd"]) == fee
    assert D(rec["ledger_qty"][light]) == D(depth)
    assert D(rec["payoff_if_" + light.lower() + "_usd"]) == D(depth)*(1-D(ask))-D(".225")-fee
    assert not r["recovery_check"]["ok"]  # A partial hedge is not a balanced opening.


@pytest.mark.parametrize("switch", [None, "OFF", "yes"])
def test_default_unchanged(tmp_path, monkeypatch, switch):
    r = run(tmp_path, monkeypatch, switch=switch)
    assert not r["crosses"]
    assert r["refusals"]["SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_LOSS_ROOM"]


def test_normal_size_with_room(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, stop=".50", losses=(".225",), depth=".50")
    order, = r["crosses"]
    assert D(order["qty"]) == D(".50") and r["recovery_check"]["ok"]


def test_budget_spent(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, stop=".50")
    assert r["preflight"] == "PASSED" and not r["orders"]


def test_late_hold_still_blocks(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, late_hold=True)
    assert r["raced"][0]["ok"] and not r["crosses"]
    assert r["refusals"]["SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_LOSS_ROOM"]


@pytest.mark.parametrize("case,expected", [
    (dict(grant=False), "REFUSED:ENVELOPE_NO_TAKER_GRANT"),
    (dict(losses=(".22", ".25")), "REFUSED:FEE_ROOM"),
    (dict(minimum=".40"), "REFUSED:FEE_FIT:WINDOW_RISK"),
    (dict(stale=True), "REFUSED:FEE_FIT_STALE")])
def test_no_cross(tmp_path, monkeypatch, case, expected):
    r = run(tmp_path, monkeypatch, **case)
    assert not r["crosses"] and r["recovery_outcomes"][expected]


def test_slow_reservation_cannot_send_stale_quote(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, depth=".36", delay_reservation=True)
    assert D(r["trace"][0]["fee_fit"]["selected"]) == D(".36")
    assert r["refusals"]["ORDER_CHECK:OPEN_RECOVERY_BOOK_STALE"] == 1
    assert not r["crosses"] and not r["working"]
    assert D(r["reconcile"]["fees_usd"]) == 0
    assert D(r["reconcile"]["payoff_if_up_usd"]) == D("-.225")


def test_cancel_race(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, cancel_fill=True)
    assert r["trace"][0]["raced_fill"] and not r["crosses"]


def test_lockin_no_fill_on_move(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, lockin=True, depth=".50", slip=".02")
    order, = r["crosses"]
    assert D(order["qty"]) == D(".36")
    assert r["trace"][0]["eval"]["by_lockin"]
    assert r["trace"][0]["outcome"] == "NONE"


@pytest.mark.parametrize("ask,net", [(".49", ".0284"), (".53", ".0098")])
@pytest.mark.parametrize("reverse", [True, False])
def test_maker_finishes_remaining_gap(tmp_path, monkeypatch, ask, net, reverse):
    r = run(tmp_path, monkeypatch, ask=ask, reverse=reverse, bounce=".42", depth=".36")
    order, = r["crosses"]
    assert D(order["qty"]) == D(".36")
    assert any(o["side"] == order["side"] and o["post_only"] and D(o["qty"]) == D(".14")
               for o in r["orders"])
    rec = r["reconcile"]
    assert D(rec["fees_usd"]) == D(".01")
    assert D(rec["payoff_if_up_usd"]) == D(rec["payoff_if_down_usd"]) == D(net)


def test_opening_buffer_still_refuses(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, buffer=True)
    assert r["preflight"] == "PASSED" and not r["orders"]


def test_mode_reporting():
    from src import l5_btc5m_runner as runner
    key = X.OPEN_FEE_FIT_ENV
    assert not runner.execution_resolution_doc({})
    for flag in ("ON", "OFF", "on"):
        assert runner.execution_resolution_doc({key: flag})["execution_resolved"][key] is (flag == "ON")


def test_remaining_gap_can_still_be_quoted(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, minimum=".20", depth=".50")
    order, = r["crosses"]
    assert D(order["qty"]) == D(".30")


def test_tight_reduced_budget_after_one_loss(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, stop=".50", losses=(".26",), depth=".36")
    order, = r["crosses"]
    assert D(order["qty"]) == D(".36")
    assert D(r["reconcile"]["payoff_if_up_usd"]) == D("-.0514")
