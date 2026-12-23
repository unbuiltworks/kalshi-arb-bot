"""#251. A new at-bid pair must fit one full recovery reservation.
No research session fixture or production authorization is used.
"""
from decimal import Decimal as D
from unittest.mock import Mock
import pytest
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_open_keep_bid import profile
from tests.test_l5_btc5m_prepair_coverage import maker
from tests.test_l5_btc5m_three_window_recovery_review import lane, exercise

@pytest.fixture
def at_bid(lane, maker):
    v = profile(lane, "ON")
    for k in ("KEEP_VALID_RESTING", "WINWIN_SEED_PARAMS", "WW_FILL_REASSESS", "WW_PAYOFF_SLOTS"):
        v["L5_BTC5M_"+k] = maker["L5_BTC5M_"+k]
    v.pop(X.TAKER_FEE_BOOKING_FLOOR_ENV, None)
    v.update(L5_BTC5M_TAKER_SLIPPAGE_TICKS="0",
             L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING="VENUE")
    assert not X.blocked_open_experiments(v)
    return v

@pytest.mark.parametrize("losses,expected", [
    ((), "fill"), ((".235",), "fill"), ((".2351",), "fee"),
    ((".245",), "fee"), ((".12", ".125"), "fee"),
    ((".245", ".245"), "stop"), ((".345",), "stop"),
])
def test_at_bid_precheck_before_either_opening(tmp_path, monkeypatch, at_bid, losses, expected):
    result, events = exercise(tmp_path, monkeypatch, at_bid, losses=losses)
    # The admission reporter includes every reason containing RESERVATION,
    # even a set precheck that correctly prevented both opening orders.
    if expected == "fee":
        veto = result["first_reservation_refusal"]
        assert veto["reason"] == "OPEN_PAIR_OR_SKIP:SET_PRECHECK:OPEN_RECOVERY_RESERVATION_ROOM"
        assert D(veto["detail"]["detail"]["fee_buffer_usd"]) == D(".02")
    else:
        assert not result["first_reservation_refusal"]
    assert not any("SHARED_RESERVATION:" in k for k in result["refusals"])
    assert not result["working"] and result["reconcile"]["qty_match"]
    if expected == "fill":
        assert result["recovery_check"]["ok"] and len(events) == 1
        assert events[0][-1] == D(".50")
    else:
        assert result["sent"] == 0 and not events
        key = ("OPEN_RECOVERY_RESERVATION_ROOM" if expected == "fee"
               else "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM")
        assert result["refusals"].get("OPEN_PAIR_OR_SKIP:SET_PRECHECK:" + key)

@pytest.mark.parametrize("step,daily,campaign,other,expected", [
    (".265", ".265", ".265", "0", None),
    (".2649", "1", "1", "0", "OPEN_RECOVERY_RESERVATION_ROOM"),
    ("1", ".2649", "1", "0", "OPEN_RECOVERY_RESERVATION_ROOM"),
    ("1", "1", ".2649", "0", "OPEN_RECOVERY_RESERVATION_ROOM"),
    ("1", "1", ".265", ".001", "OPEN_RECOVERY_RESERVATION_ROOM"),
    ("1", "1", ".266", ".001", None),
    ("1", None, "1", "0", "OPEN_RECOVERY_ROOM_UNREADABLE"),
    ("1", "1", None, "0", "CAMPAIGN_LOSS_BUDGET_UNREADABLE"),
])
def test_tightest_room_and_competing_hold(monkeypatch, step, daily, campaign, other, expected):
    ex = Mock(_ledger={"orders": {}}, _step_loss_room=D(step))
    ex.market_worst_loss.side_effect = [D(".245"), D(0)]
    ex._resv_fee = X.Btc5mExecutor._resv_fee
    ex._finished_loss.return_value = {}
    monkeypatch.setattr(X.RESV, "snapshot", lambda: dict(
        ok=True, holds={"unrelated": dict(lane="other", usd=D(other))}))
    exposure = dict(daily_loss_room_usd=daily, scaled_campaign_loss_budget_usd=campaign)
    r = X.Btc5mExecutor._scaled_loss_fault(ex, "m", [], None, exposure, recovery_qty=D(".50"))
    assert (r[0] if r else None) == expected
    assert exposure["scaled_campaign_loss_budget_usd"] == campaign
    assert exposure["daily_loss_room_usd"] == daily
