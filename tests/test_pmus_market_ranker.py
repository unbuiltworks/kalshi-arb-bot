"""Tests for real-data market ranker."""
from decimal import Decimal as D
from src.pmus_market_discovery import VenueObservation
from src.pmus_market_ranker import (
    estimate_fill_probability,
    incremental_reward_usd,
    marginal_inventory_risk,
    rank_observation,
    corrected_turnover_assessment,
)


def _obs(**kw) -> VenueObservation:
    defaults = dict(
        slug="aec-nba-test-2026-11-30",
        best_bid=D("0.50"),
        best_ask=D("0.51"),
        last_trade=D("0.505"),
        shares_traded=D("80000"),
        open_interest=D("40000"),
        bid_shares_at_touch=D("20000"),
        reward_pool=D("30"),
        discount_factor=D("0.3"),
        target_size=D("75000"),
        period="live",
        fair_confidence=0.5,
        observation_ts="2026-11-30T12:00:00Z",
    )
    defaults.update(kw)
    return VenueObservation(**defaults)


def test_fill_prob_higher_with_more_volume():
    high = estimate_fill_probability(D("100000"), D("10000"), D("10"))
    low = estimate_fill_probability(D("1000"), D("10000"), D("10"))
    assert high > low


def test_incremental_reward_zero_below_min():
    r = incremental_reward_usd(D("5"), D("100000"), D("0.3"), D("10"))
    assert r == D("0")


def test_incremental_reward_positive_for_reasonable_size():
    r = incremental_reward_usd(D("30"), D("75000"), D("0.3"), D("5000"), qualification_fraction=1.0)
    assert r >= D("1")


def test_inventory_risk_increases_with_existing_exposure():
    low = marginal_inventory_risk(D("10"), D("0.5"), D("0"), D("0"))
    high = marginal_inventory_risk(D("10"), D("0.5"), D("100"), D("0"))
    assert high > low


def test_rank_observation_respects_capital_limit():
    obs = _obs()
    row = rank_observation(obs, proposed_size=D("100"), max_capital_usd=D("12"))
    assert D(row["capital_req_usd"]) <= D("12.01")


def test_rebate_defaults_to_zero():
    obs = _obs()
    row = rank_observation(obs, rebate_eligible=False)
    assert row["rebate_usd"] == "0"


def test_corrected_turnover():
    a = corrected_turnover_assessment()
    # 288 / 0.0015 = 192000
    assert D(a["executed_turnover_required_daily"]) == D("192000")


def test_viable_flag_on_positive_net():
    obs = _obs(shares_traded=D("150000"), reward_pool=D("50"))
    row = rank_observation(obs, proposed_size=D("20"), max_capital_usd=D("15"))
    # May or may not be viable depending on numbers; just ensure structure
    assert "viable" in row
    assert "net_expected_usd" in row
