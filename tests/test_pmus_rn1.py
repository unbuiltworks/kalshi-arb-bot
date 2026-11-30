"""Unit tests for PMUS RN1 profit-first inventory controller and markout analysis."""

import pytest
from src.pmus_rn1_replica import PMUSRN1Controller, MarkoutRecord


def test_sport_allowlist_cricket_exclusion():
    ctrl = PMUSRN1Controller(paper=True)
    assert ctrl.is_sport_allowed("NFL-2026") is True
    assert ctrl.is_sport_allowed("NBA-GAME-1") is True
    assert ctrl.is_sport_allowed("CRICKET-TEST-MATCH") is False
    assert ctrl.is_sport_allowed("cricket_match_1") is False


def test_marginal_edge_profit_first():
    ctrl = PMUSRN1Controller(paper=True)
    # Trading edge positive without rewards
    total_ev, passed = ctrl.evaluate_marginal_edge(base_edge_cents=5, reward_component_cents=2.0)
    assert passed is True
    assert total_ev == 7

    # Trading edge negative before rewards -> must not pass solely on rewards
    total_ev, passed = ctrl.evaluate_marginal_edge(base_edge_cents=-2, reward_component_cents=10.0, adverse_selection_penalty_cents=1)
    assert passed is False


def test_markout_analysis_recording():
    ctrl = PMUSRN1Controller(paper=True)
    future_prices = {5: 52.0, 30: 55.0, 120: 48.0, 300: 50.0}
    record = ctrl.record_fill_markout("NFL-GAME", "yes", 50, 1000000, future_prices)
    assert record.missing_price_coverage is False
    assert record.markouts[5] == 2.0
    assert record.markouts[300] == 0.0

    # Test missing price coverage
    record_missing = ctrl.record_fill_markout("NFL-GAME", "yes", 50, 1000000, {})
    assert record_missing.missing_price_coverage is True


def test_conservative_reward_accounting():
    ctrl = PMUSRN1Controller(paper=True)
    # Unverified threshold -> zero payout
    payout_unverified = ctrl.attribute_rewards_conservative("prog_1", 1000.0, 0.01, verified_threshold_met=False)
    assert payout_unverified == 0.0

    # Verified threshold -> exact-once incremental reward
    payout_verified = ctrl.attribute_rewards_conservative("prog_1", 1000.0, 0.01, verified_threshold_met=True)
    assert payout_verified == 10.0