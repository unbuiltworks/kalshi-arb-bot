"""Offline: real reservation cap, durable prior results and synthetic maker orders."""
import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_preclaim_quote as P
from tests import test_l5_btc5m_size_ab_integration as S


@pytest.mark.parametrize("settled,pending", [(0, 0), (1, 0), (2, 0), (1, 1), (0, 2)])
@pytest.mark.parametrize("early", ["ON", "OFF"])
def test_room(tmp_path, monkeypatch, settled, pending, early):
    sim, sc = P.start(tmp_path, monkeypatch, [P.DEC]*6, on=early)
    d = X.campaign_loss_halt_doc()
    d.update(issued_utc=(S.T0-dt.timedelta(minutes=10)).isoformat(),
             max_loss_usd="0.50", started_utc=(S.T0-dt.timedelta(minutes=11)).isoformat(),
             venue_results={})
    ledger = sim.ex._ledger
    for i in range(1, settled + pending + 1):
        m = S._prior(i)
        if i > pending:
            ledger["settled"][m] = {
                "settled_at": (S.T0-dt.timedelta(seconds=300*(i-1)+1)).isoformat(),
                "settlement_pnl": "-0.225"}
        else:
            cid = X.COID_PREFIX + str(i)
            ledger["orders"][cid] = {
                "client_order_id": cid, "market": m, "side": "UP", "price": "0.45",
                "qty": "0.50", "state": X.FILLED, "filled_qty": "0.50",
                "filled_cost": "0.225", "venue_order_id": "fixture-" + str(i),
                "post_only": True, "mode": "MAKER"}
            ledger["inventory"][m] = {"UP": {"qty": "0.50", "cost": "0.225"}}
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV, json.dumps(d))
    assert sim.ex._save_or_halt()
    again = X.Btc5mExecutor(sim.ex.transport, sim.ex.ledger_path)
    assert again._ledger_ok
    assert not X.size_scaled_stage()
    room = D("0.50") - D("0.225") * (settled + pending)
    exp = {}
    cap, err = again._reservation_cap(sim.session.market, S.T0, exp)
    assert err is None and cap == room, (err, cap, exp)
    assert D(exp["pending_worst_case_usd"]) == D("0.225") * pending
    assert D(exp["campaign_loss_halt"]["lost_usd"]) == D("0.225") * settled
    if not pending:
        report = P.first(sim, monkeypatch)
        if settled:
            assert not sim.venue.sent and not report["placed"]
            detail = report["refused"][0]["detail"]
            assert detail["reason"] == "RESERVATION_WOULD_EXCEED_CAP"
            assert D(detail["cap_usd"]) == room < D(detail["adding"])
        else:
            assert len(P.pairs(sim)) == 2


@pytest.mark.parametrize("losses", [0, 1, 2])
def test_scaled_budget_on_half_contract_legs(tmp_path, monkeypatch, losses):
    # Separate scaled-stage control. Test the actual loss check in isolation.
    from tests import test_l5_btc5m_stage5_scaled_e2e as F
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating)
    assert X.size_scaled_stage()
    ex = sim.ex
    start = F.T0 - dt.timedelta(minutes=11)
    d = X.campaign_loss_halt_doc()
    d.update(started_utc=start.isoformat(), issued_utc=start.isoformat(),
             max_loss_usd="0.50", venue_results={})
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV, json.dumps(d))
    for i in range(losses):
        ex._ledger["settled"][F.PKG.slug(F.T0-dt.timedelta(minutes=5*(i+1)))] = {
            "settlement_pnl": "-0.225",
            "settled_at": (F.T0-dt.timedelta(seconds=300*i+1)).isoformat()}
    exposure = {}
    cap, err = ex._reservation_cap(F.M0, F.T0, exposure)
    assert err is None and cap > D("0.50")
    assert D(exposure["scaled_campaign_loss_budget_usd"]) == D("0.50") - D("0.225")*losses
    ex._step_loss_room = D("1.00")
    legs = [(side, D("0.50"), D("0.45")) for side in ("UP", "DOWN")]
    fault = ex._scaled_loss_fault(F.M0, legs, F.T0, exposure)
    if losses == 2:
        assert fault[0] == "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"
        assert D(fault[1]["budget_usd"]) == D("0.05")
    else:
        assert fault is None
