"""Tests for pmus_market_ranker."""
from decimal import Decimal as D
import pytest

from src.pmus_market_ranker import (
    rank_market,
    rank_markets,
    realistic_target_assessment,
    sample_ranked_list,
)


def test_zero_activity_zero_reward_scores_zero():
    r = rank_market("thin", recent_volume=0, recent_trades=0, reward_usd_per_hour=0)
    assert D(r["score"]) == 0


def test_activity_from_volume_and_trades_not_depth():
    high_vol = rank_market(
        "high",
        recent_volume=10000,
        recent_trades=200,
        touch_depth=500,
        expected_edge=0.02,
        reward_usd_per_hour=5,
        fair_confidence=0.8,
    )
    low_vol = rank_market(
        "low",
        recent_volume=100,
        recent_trades=2,
        touch_depth=10,
        expected_edge=0.01,
        fair_confidence=0.5,
    )
    assert D(high_vol["activity"]) > D(low_vol["activity"])
    assert D(high_vol["score"]) > D(low_vol["score"])


def test_reward_led_vs_trading_led():
    reward = rank_market(
        "reward",
        recent_volume=500,
        expected_edge=0,
        reward_usd_per_hour=10,
        fair_confidence=0.7,
    )
    trading = rank_market(
        "trading",
        recent_volume=2000,
        expected_edge=0.02,
        reward_usd_per_hour=0,
        fair_confidence=0.7,
    )
    assert reward["opportunity_type"] == "reward-led"
    assert trading["opportunity_type"] == "trading-led"
    assert D(reward["reward_per_h"]) > 0
    assert D(trading["trading_per_h"]) > 0


def test_fair_confidence_scales_score():
    high = rank_market(
        "h",
        recent_volume=1000,
        expected_edge=0.015,
        reward_usd_per_hour=2,
        fair_confidence=0.9,
    )
    low = rank_market(
        "l",
        recent_volume=1000,
        expected_edge=0.015,
        reward_usd_per_hour=2,
        fair_confidence=0.3,
    )
    assert D(high["score"]) > D(low["score"])


def test_rebate_eligible_flag_preserved():
    r = rank_market("r", rebate_eligible=True)
    assert r["rebate_eligible"] is True


def test_rank_markets_orders_by_score():
    rows = [
        {"slug": "a", "recent_volume": 0, "expected_edge": 0, "reward_usd_per_hour": 0},
        {
            "slug": "b",
            "recent_volume": 5000,
            "expected_edge": 0.015,
            "reward_usd_per_hour": 5,
            "fair_confidence": 0.8,
        },
        {"slug": "c", "recent_volume": 100, "expected_edge": 0.001, "fair_confidence": 0.5},
    ]
    ranked = rank_markets(rows)
    assert ranked[0]["slug"] == "b"
    assert ranked[-1]["slug"] in ("a", "c")
    assert D(ranked[0]["score"]) >= D(ranked[1]["score"])


def test_realistic_target_assessment_structure():
    a = realistic_target_assessment()
    assert "target_daily_usd" in a
    assert D(a["target_daily_usd"]) == 480
    assert "approximate_turnover_needed_daily" in a
    assert "zero fills" in a["notes"]


def test_sample_ranked_list_prefers_active_sports():
    ranked = sample_ranked_list()
    assert len(ranked) >= 5
    # Thin Czech table tennis should rank low.
    slugs = [r["slug"] for r in ranked]
    assert "czech-table-tennis-example" in slugs
    assert slugs.index("czech-table-tennis-example") > 2
    # NBA/NFL should appear near top.
    top_cats = {r["category"] for r in ranked[:3]}
    assert top_cats & {"NBA", "NFL"}


def test_hours_to_settlement_affects_turnover():
    short = rank_market("s", recent_volume=1000, expected_edge=0.01, hours_to_settlement=2)
    long = rank_market("l", recent_volume=1000, expected_edge=0.01, hours_to_settlement=48)
    assert D(short["trading_per_h"]) > D(long["trading_per_h"])
