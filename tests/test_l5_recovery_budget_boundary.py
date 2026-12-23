"""Offline only. Isolate price and reservation feasibility, never assume a fill."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_taker_open as T


class Position:
    market_worst_loss = X.Btc5mExecutor.market_worst_loss
    _resv_fee = staticmethod(X.Btc5mExecutor._resv_fee)
    _ledger = {"orders": {"own": {"market": "m"}}}
    _step_loss_room = D("1")

    def inventory(self, market):
        return {"DOWN": {"qty": "0.50", "cost": "0.225"}}

    def _resting(self, market, now):
        return []


@pytest.mark.parametrize("ask", ["0.49", "0.53"])
@pytest.mark.parametrize("stop,prior,other,expected", [
    (".70", ".46", "0", ".36"), (".70", ".455", "0", ".50"),
    (".70", ".46", ".01", None), (".50", "0", "0", ".50"),
    (".50", ".225", "0", ".50"), (".50", ".46", "0", None),
    (".50", ".26", "0", ".36"), (".50", ".265", "0", ".36"),
    (".50", ".266", "0", None)])
def test_fee_budget_with_real_reservation(tmp_path, monkeypatch, ask, stop, prior, other, expected):
    monkeypatch.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)
    r = X.RESV
    monkeypatch.setenv(r.PATH_ENV, str(tmp_path / "r.json"))
    monkeypatch.setattr(r, "aggregate_ceiling", lambda: D("1"))
    assert r.reserve(lane=X.STRATEGY, key="own", usd=".225", now="t", cap_usd=D("1"))["ok"]
    if D(other):
        assert r.reserve(lane="other", key="x", usd=other, now="t", cap_usd=D("1"))["ok"]
    pos = Position()
    budget = D(stop) - D(prior)

    def terms(q, px):
        exp = dict(daily_loss_room_usd="4", scaled_campaign_loss_budget_usd=str(budget))
        why, result = X.Btc5mExecutor._resv_split_terms(pos, "m", "UP", q, px, False, None, exp)
        assert why is None
        return result

    def screen(legs):
        # Research callback only. Production planner does not include this fee screen.
        ((side, q, px, fee),) = legs
        kw = terms(q, px)["kw"]
        return kw["loss_usd"] + D(other) <= kw["loss_cap_usd"], "LOSS_ROOM"

    def reserve(q):
        t = terms(q, D(ask))
        return r.reserve(lane=X.STRATEGY, key="candidate-" + str(q), usd=t["usd"],
                         now="t", cap_usd=D("1"), **t["kw"])

    plan = T.plan_light_partial(
        book=dict(ask=ask, ask_shares="5", bid=str(D(ask)-D(".01")), bid_shares="5"),
        cfg=dict(pair_cap=D("1.15"), max_open_loss_usd=D(".04"), pair_ceiling_all_in=D("1.15")),
        light="UP", gap=D(".50"), heavy_avg=D(".45"), room_usd=D(".04"),
        coef=D(".11"), slip_ticks=0, haircut=X.TAKER_DEPTH_HAIRCUT, min_qty=X.MIN_QTY,
        risk_ok=screen, venue_rounding=True, per_contract=D(".08"))
    if expected is None:
        assert not plan["ok"]
        assert reserve(D(".01"))["reason"] == "RESERVATION_WOULD_EXCEED_LOSS_ROOM"
        return
    assert plan["ok"] and D(plan["qty"]) == D(expected)
    if D(expected) < D(".50"):
        assert reserve(D(expected)+D(".01"))["reason"] == "RESERVATION_WOULD_EXCEED_LOSS_ROOM"
    assert reserve(D(expected))["ok"]
