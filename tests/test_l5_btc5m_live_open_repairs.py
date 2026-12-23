"""Offline regression for Dec 22. Recorded quotes are observations, not fills."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from unittest.mock import Mock

import pytest

from tests.l5_btc5m_research_session import research_session  # noqa: F401

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_runner as R
from src import l5_btc5m_winwin_seed as WW
from src import l5_btc5m_profit_keep as PK
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_open_pair_or_skip as O
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401
from tests.test_l5_btc5m_lockin_recheck import exercise


def trade(mp, *, reverse=False, on="ON", fresh=None, elapsed=None,
          reference=None, new_time=41, expired=False, **kw):
    ws = datetime(2026, 12, 22, 15, tzinfo=timezone.utc)
    mp.setattr(X.HX, "slug_window_start", lambda market: ws)
    side, heavy, offer, ref, delay = (
        ("DOWN", ".48", ".54", ".56", "15.28") if reverse else
        ("UP", ".44", ".59", ".68", "12.51"))

    def setup(ex, env):
        env.update({MH.OPEN_PATIENT_WAIT_ENV: "30", MH.OPEN_MOVE_FROM_FILL_ENV: "ON"})
        if on is not None:
            env[X.REBOUND_ENV] = on
        ex._open_fill_ref.return_value = dict(
            light=side, bid=D(reference or ref), t=D("25"))
        ex._now.return_value = ws + timedelta(seconds=new_time)
        if expired:
            ex._taker_open_granted.side_effect = lambda t: t < ws + timedelta(seconds=41)
        return ws + timedelta(seconds=40)

    def book(px):
        a = D("1.01") - D(px) if reverse else D(px)
        return dict(bid=a - D(".01"), ask=a, age_s="0.008",
                    bid_shares=D("400"), ask_shares=D("400"))

    return exercise(heavy=heavy, reverse=reverse, threshold="", setup=setup,
                    recorded=("40", book(offer), book(fresh or offer),
                              str(40 - D(elapsed or delay)), ref), **kw)


@pytest.mark.parametrize("reverse", [False, True])
def test_two_rebounds(monkeypatch, reverse):
    tr, ex = trade(monkeypatch, reverse=reverse)
    assert tr["eval"]["by_rebound"]
    assert tr["rebound_after_withdraw"]["ok"]
    ex._place.assert_called_once()
    leg = ex._place.call_args.args[1]
    assert leg["side"] == ("DOWN" if reverse else "UP")
    assert leg["price"] == D(".54" if reverse else ".59")
    assert leg["qty"] == D(".5")
    assert D(tr["plan"]["charge_usd"]) <= D(".03")


@pytest.mark.parametrize("kw", [
    dict(on=None), dict(on="OFF"), dict(on="on"), dict(elapsed="9.999"),
    dict(reference=".59"), dict(reference=".57"), dict(prior=True), dict(grant=False),
    dict(race=".5"), dict(race=".20"), dict(read_ok=False), dict(sync=False), dict(terminal=False),
    dict(split=False), dict(new_time=171), dict(new_time=39), dict(expired=True),
    dict(fresh=".60"), dict(fresh=".70"), dict(risk_fault=("STOP", {}))])
def test_no_send(monkeypatch, kw):
    tr, ex = trade(monkeypatch, **kw)
    ex._place.assert_not_called()


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("lag,allowed", [(2.992, True), (2.993, False), (4, False)])
def test_rebound_age_includes_pricing_delay(monkeypatch, reverse, lag, allowed):
    # The second quote was 8 ms old at read. The bound is inclusive at 3 s.
    tr, ex = trade(monkeypatch, reverse=reverse, new_time=40 + lag)
    assert tr["rebound_after_withdraw"]["ok"]
    assert ex._place.called is allowed
    if not allowed:
        assert tr["outcome"] == "REFUSED:REBOUND_STALE" and tr["hold_maker"]


def test_rebound_preview_delay(tmp_path):
    from src import l5_pmus_transport as T
    from tests.test_l5_btc5m_order_boundary import Wire
    from tests.test_l5_btc5m_r10_admission import A, LANE

    env = A.proposed(LANE, "0.5", scaled=True)
    env.update({IP.WAIT: "30", IP.MOVE: "ON", X.REBOUND_ENV: "ON", X.TAKER_SLIPPAGE_TICKS_ENV: "0"})
    wire = Wire()

    def setup(sim):
        submit = sim.venue.submit
        transport = T.PmusTransport(market_slug=IP.F.M0, series="BTC5M", http=wire,
                                    limiter=T.RateLimiter())
        transport.armed = True
        wire.after_preview = lambda: sim.clock.sleep(4)
        sim.venue.submit = lambda it: submit(it) if it["post_only"] else transport.submit(it)

    def inspect(sim, out):
        out["traces"] = [(s.get("maker_hybrid") or {}).get("fallback") or {} for s in sim.steps()]
        out["working"] = list(sim.ex.live_orders())

    def book(t):
        bid = D(".49") if t < 10 else D(".62") if t < 24 else D(".51")
        return dict(bid=bid, ask=bid + D(".02"), age_s=.05, bid_shares=500, ask_shares=500)

    r = A.run_scenario(env, "rebound", book, conservative=D(".7604"), venue=D("20"),
                       workdir=str(tmp_path), prepare=setup, inspect=inspect)
    assert not r.get("error"), r.get("error")
    assert any(f.get("eval", {}).get("by_rebound") for f in r["traces"]), r["traces"][:6]
    assert wire.paths == ["/v1/order/preview"]
    assert r["refusals"]["ORDER_CHECK:OPEN_RECOVERY_BOOK_STALE"] == 1
    assert not r["working"] and r["reconcile"]["qty_match"]
    assert X.HX.ORDER_CHECK.get() is None


def test_raced_partial_reduces_qty(monkeypatch):
    tr, ex = trade(monkeypatch, race=".20", fresh=".58")
    assert tr["rebound_after_withdraw"]["ok"]
    assert ex._place.call_args.args[1]["qty"] == D(".30")


@pytest.mark.parametrize("wake", [True, False])
@pytest.mark.parametrize("enabled", [True, False])
def test_cancel_pending_reenters_through_real_loop(tmp_path, monkeypatch, wake, enabled):
    env = {**IP.CAND, X.CANCEL_RECONCILE_ENV: "ON" if enabled else "OFF",
           R.OWN_FILL_WAKE_ENV: "ON" if wake else "OFF"}
    sim = IP.prod_run(tmp_path, monkeypatch, IP.FLAT, env, fill_at=[(7.4, "DOWN")], cancel_lag=3)
    IP.invariants(sim)
    first = next(t for t, f in IP.fb(sim) if f["outcome"] == "CANCEL_PENDING")
    t, _ = IP.taker_terms(sim)
    assert t - first == pytest.approx(1 if enabled else 5)


def test_acceleration_is_once_and_must_have_a_future_step(monkeypatch):
    monkeypatch.setenv(X.CANCEL_RECONCILE_ENV, "ON")
    sess = Mock(market="m", _wake=None)
    fb = dict(outcome="CANCEL_PENDING", eval=dict(verdict="CROSS"),
              open_state="OPENING_RECOVERY", light_cancel={"c": "PENDING"})
    rep = dict(maker_hybrid=dict(fallback=fb))
    due = R.cancel_reconcile_due
    assert due(sess, rep, {}, 10, 15, 50) == 15
    assert due(sess, rep, dict(ok=True), 10, 15, 15) == 15
    assert due(sess, dict(rep, halted_reason="STOP"), dict(ok=True), 10, 15, 50) == 15
    fb["light_cancel"]["bad"] = "REFUSED:UNCERTAIN"
    assert due(sess, rep, dict(ok=True), 10, 15, 50) == 15
    del fb["light_cancel"]["bad"]
    assert due(sess, rep, dict(ok=True), 10, 15, 50) == 11
    assert due(sess, rep, dict(ok=True), 11, 16, 50) == 16


def test_no_confirmation_no_cross(tmp_path, monkeypatch):
    sim = IP.prod_run(tmp_path, monkeypatch, IP.FLAT, {**IP.CAND, X.CANCEL_RECONCILE_ENV: "ON"},
                      fill_at=[(7.4, "DOWN")], cancel_lag=999)
    assert any(f["outcome"] == "CANCEL_PENDING" for _, f in IP.fb(sim))
    assert not IP.W.takers(sim)
    assert not sim.unconfirmed_cross


def pair():
    return [dict(kind="OPEN_2S", side=s, qty=D(".50"), price=D(".45"), post_only=True)
            for s in ("UP", "DOWN")]


def fit_env(mp):
    for key in (X.OPEN_PAIR_OR_SKIP_ENV, X.RESV_GROSS_LOSS_SPLIT_ENV, X.FEE_ROOM_ENV, X.WW_OPEN_TAKER_ENV):
        mp.setenv(key, "ON")
    mp.setenv(WW.OPEN_QTY_ENV, ".50")
    mp.setenv(WW.OPEN_QTY_STRICT_ENV, "ON")


def test_fee_room_before_open_and_actual_subset_loss(monkeypatch):
    # $0.225 one-sided risk fits $0.24, but its $0.02 potential fee does not.
    fit_env(monkeypatch)
    ex = Mock(max_live_orders=2, _step_loss_room=D("1"), _ledger={"orders": {}})
    ex.live_orders.return_value = {}
    ex.size_scaled.return_value = True
    ex._own_exposure.return_value = dict(resting=D(0), filled=D(0))
    ex._profit_lock_state.return_value = dict(
        ok=True, qty={"UP": D(0), "DOWN": D(0)}, cost={"UP": D(0), "DOWN": D(0)},
        pending=[], fills=[])
    ex.inventory.return_value = {s: dict(qty=D(0), cost=D(0)) for s in ("UP", "DOWN")}
    ex._resting.return_value = []
    ex._profit_lock_on.return_value = False
    ex._resv_fee = X.Btc5mExecutor._resv_fee
    ex.market_worst_loss = X.Btc5mExecutor.market_worst_loss.__get__(ex)
    ex._scaled_loss_fault = X.Btc5mExecutor._scaled_loss_fault.__get__(ex)
    monkeypatch.setattr(X, "lane_cap", lambda: D("2"))
    monkeypatch.setattr(WW, "subset_risk", lambda *a: dict(ok=True))
    monkeypatch.setattr(WW, "set_reserve_ok", lambda **k: True)
    monkeypatch.setattr(X.RESV, "snapshot", lambda: dict(ok=True, holds={}))
    monkeypatch.setattr(X.RESV, "aggregate", lambda: dict(ok=True, usd=D("0")))

    def cap(market, now, exposure):
        exposure.update(scaled_campaign_loss_budget_usd=".24")
        return D(2), None

    ex._reservation_cap.side_effect = cap

    def check(legs):
        return X.Btc5mExecutor._winwin_set_precheck(ex, "m", None, legs, {}, D(0), {})
    first = check(pair())
    assert first["why"] == "OPEN_RECOVERY_FEE_ROOM"
    assert D(first["detail"]["fee_buffer_usd"]) == D(".02")
    assert check([dict(w, price=D(".44")) for w in pair()])["ok"]
    assert check([dict(w, price=D(".49")) for w in pair()])["why"] == (
        "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM")
    monkeypatch.setenv(X.FEE_ROOM_ENV, "OFF")
    assert check(pair())["ok"]


@pytest.mark.parametrize("budget,enabled,accept", [
    (".24", "ON", False), (".245", "ON", True),
    (".24", "OFF", True), (".22", "ON", False)])
def test_strict_pair_or_skip_with_fee(tmp_path, monkeypatch, budget, enabled, accept):
    sim = O._sim(tmp_path, monkeypatch, on=True, cap=D(2))
    fit_env(monkeypatch)
    monkeypatch.setenv(X.FEE_ROOM_ENV, enabled)
    monkeypatch.setattr(sim.ex, "size_scaled", lambda: True)
    monkeypatch.setenv(X.RESV.PATH_ENV, str(tmp_path / "holds.json"))
    base_cap = sim.ex._reservation_cap

    def cap(market, now, exposure):
        c, why = base_cap(market, now, exposure)
        exposure["scaled_campaign_loss_budget_usd"] = budget
        return c, why

    monkeypatch.setattr(sim.ex, "_reservation_cap", cap)
    sim.session.run()
    orders = O.ww(sim)
    if accept:
        assert [D(str(w["qty"])) for w in orders[:2]] == [D(".50")] * 2
    else:
        assert orders == []
        if budget == ".24":
            assert any("OPEN_RECOVERY_FEE_ROOM" in str(e["refused"]) for e in sim.steps())


def test_retained_floor_includes_all_same_side_orders():
    orders = [dict(side="UP", qty=D(".09"), price=D(px)) for px in (".14", ".09")]
    out, _ = PK.shape(PK.config({PK.ENV: '{"retain":0.60}'}), orders, established=True,
                      qty={"UP": D(".62"), "DOWN": D(".62")},
                      cost={"UP": D(".30"), "DOWN": D(".2769")},
                      hw=D(".0431"), pending=[], fee=D(0), min_qty=D(".01"))
    assert [o["qty"] for o in out] == [D(".09"), D(".05")]
    assert sum(w["qty"]*w["price"] for w in out) <= D(".0431") * D(".40")


def test_rung_filter_preserves_completions_and_repair():
    orders = [dict(w, kind="LADDER_RUNG", side="UP", price=D(p))
              for w, p in zip(pair() + pair()[:1], (".14", ".12", ".10"))]
    comp = dict(orders[0], kind="COMPLEMENT")
    orders.append(comp)
    book = dict(bid=".14", ask=".15", age_s=".1")
    def check(up=".5", cost=".23", b=book, fee="0"):
        return X.screen_rungs(orders, {"UP": D(up), "DOWN": D(".5")},
                              {"UP": D(cost), "DOWN": D(cost)}, b, ".98", fee, ".5")[0]
    assert check() == [orders[1], comp]
    assert check(up=".48") == orders
    assert check(up=".52") == [comp]
    assert check(cost=".26") == orders
    assert check(b=None) == [comp]
    assert check(b=dict(book, age_s=".6")) == [comp]
    assert check(fee=".01") == [orders[2], comp]


def test_filtered_ladder_in_real_loop(tmp_path, monkeypatch):
    from tests import test_l5_btc5m_finish_gap as G
    monkeypatch.setenv(X.RUNG_EDGE_ENV, "ON")
    monkeypatch.setenv(PK.ENV, '{"retain":0.60}')
    sim = G.run(tmp_path, monkeypatch, G.A.TWO_RUNGS + [(150., "DOWN")],
                G.A.REVERSAL, switch="REPAIR")
    G.A.safe(sim)
    assert any(r.get("rung_vetoes") for _, r in G.A.ps_traces(sim))
    assert min(G.A.payoff(sim).values()) == D(".1124")
    assert not any(s == "UP" and 40.1 < t < 150 for t,s,p,q in sim.posts)
