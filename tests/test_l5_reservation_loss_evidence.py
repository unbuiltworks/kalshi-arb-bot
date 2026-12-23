"""Dec 22 15:30Z prices. Room and external holds are synthetic boundary cases."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_submit_evidence import _outcome_run, armed, clean_env, opened  # noqa: F401


@pytest.mark.parametrize("price", ["0.49", "0.53"])
@pytest.mark.parametrize("room,other,ok", [(".244", "0", False), (".245", "0", True),
                                           (".250", ".01", False), (".255", ".01", True)])
def test_locked_budget(tmp_path, monkeypatch, price, room, other, ok):
    class E:
        market_worst_loss = X.Btc5mExecutor.market_worst_loss
        _resv_fee = staticmethod(X.Btc5mExecutor._resv_fee)
        _ledger = {"orders": {"own": {"market": "m"}}}
        _step_loss_room = D(room)

        def inventory(self, market):
            return {"DOWN": {"qty": "0.50", "cost": "0.225"}}

        def _resting(self, market, now):
            return []

    monkeypatch.delenv(X.TAKER_FEE_COEF_FLOOR_ENV, raising=False)
    r = X.RESV
    monkeypatch.setenv(r.PATH_ENV, str(tmp_path / "r.json"))
    monkeypatch.setattr(r, "aggregate_ceiling", lambda: D("1"))
    assert r.reserve(lane=X.STRATEGY, key="own", usd=".225", now="t", cap_usd=D("1"))["ok"]
    if D(other):
        assert r.reserve(lane="other", key="x", usd=other, now="t", cap_usd=D("1"))["ok"]
    exposure = dict(daily_loss_room_usd="4", scaled_campaign_loss_budget_usd=".50")
    why, terms = X.Btc5mExecutor._resv_split_terms(
        E(), "m", "UP", ".50", price, False, None, exposure)
    assert why is None and D(exposure["reservation_fee_usd"]) == D(".02")
    assert terms["kw"]["loss_usd"] == D(".245")
    result = r.reserve(lane=X.STRATEGY, key="new", usd=terms["usd"], now="t",
                       cap_usd=D("1"), **terms["kw"])
    assert result["ok"] is ok
    if not ok:
        assert result["reason"] == "RESERVATION_WOULD_EXCEED_LOSS_ROOM"
        assert D(result["other_holds_usd"]) == D(other)


def test_logging_only(tmp_path, capsys, monkeypatch, armed):
    def setup(r, mp):
        mp.setattr(X.RESV, "reserve", lambda **kw: dict(
            ok=False, reason="RESERVATION_WOULD_EXCEED_LOSS_ROOM",
            worst_case_loss_usd=".245", other_holds_usd=".01", loss_cap_usd=".25",
            private_key="do-not-log"))

    off, silent = _outcome_run(tmp_path / "off", capsys, monkeypatch, False, setup)
    on, events = _outcome_run(tmp_path / "on", capsys, monkeypatch, True, setup)
    assert on == off and not silent
    assert len(events) == 1 and events[0]["outcome"] == "GUARD_REFUSED"
    evidence = events[0]["reservation_loss"]
    assert evidence["loss_cap_usd"] == "0.25"
    assert evidence["worst_case_loss_usd"] == "0.245"
    assert evidence["other_holds_usd"] == "0.01"
    assert "do-not-log" not in str(events)


def test_invalid_evidence():
    f = X._reservation_loss_evidence
    why = "SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_LOSS_ROOM"
    assert not f(why, None, {}, "1")
    assert not f("other", {}, {}, "1")
    assert not f(why, {"loss_cap_usd": "NaN"}, {}, "invalid")
