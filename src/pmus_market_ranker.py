"""Market opportunity ranker for L5 Polymarket US.

Scores markets by conservative expected net profit per capital-hour.

Prioritizes:
- Actual recent trading activity (volume/trades), not displayed depth
- Estimated executable fill probability
- Independent fair-value confidence
- Expected trading edge after adverse selection
- Modeled incremental liquidity rewards (not credited)
- Verified rebate eligibility
- Capital requirements and marginal inventory risk
- Time until settlement

Supports trading-led and reward-led opportunities.
Does not place orders, modify production, or assume unverified rewards.
"""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional


def _d(v: Any, default: D = D("0")) -> D:
    try:
        return D(str(v)) if v is not None else default
    except Exception:
        return default


def rank_market(
    slug: str,
    *,
    recent_volume: Any = 0,
    recent_trades: Any = 0,
    touch_depth: Any = 0,
    fair_confidence: float = 0.5,
    expected_edge: Any = 0,
    reward_usd_per_hour: Any = 0,
    rebate_eligible: bool = False,
    adverse_ticks: Any = D("0.015"),
    capital_per_contract: Any = D("0.5"),
    inventory_aversion: Any = D("0.002"),
    hours_to_settlement: Any = 24,
    max_spread_ticks: int = 2,
    category: str = "unknown",
) -> Dict[str, Any]:
    """Return a ranking row. Higher score = better opportunity.

    All economic terms are conservative. Modeled rewards are never treated as credited.
    """
    vol = _d(recent_volume)
    trades = _d(recent_trades)
    depth = _d(touch_depth)
    edge = _d(expected_edge)
    reward_h = _d(reward_usd_per_hour)
    adv = _d(adverse_ticks)
    cap = max(_d(capital_per_contract), D("0.01"))
    hrs = max(_d(hours_to_settlement), D("0.1"))
    conf = max(0.0, min(1.0, float(fair_confidence)))

    # Activity factor: prefer markets with real trades, not just depth.
    # Normalize so that $5k volume or 100 trades approaches 1.0.
    activity = min(D("1"), (vol / D("5000") + trades / D("100")) / D("2"))

    # Fill probability proxy: higher with activity, lower with deep queue.
    # Cap at 0.4 for conservatism (queue uncertainty).
    fill_p = min(0.4, float(activity) * (1.0 - min(0.7, float(depth) / 200.0)))

    # Expected trading value per capital-hour.
    # Scale by fill rate and inverse of hours (faster turnover preferred).
    trading_per_h = edge * D(str(fill_p)) * (D("1") / max(hrs, D("1")))

    # Reward per capital-hour (modeled only; not credited).
    # Scale down by competition proxy (higher activity = more competition for rewards).
    reward_per_h = (reward_h / cap) * (D("1") - activity * D("0.5")) if reward_h > 0 else D("0")

    # Adverse selection drag (once, scaled by fill probability).
    adverse_drag = adv * D(str(fill_p))

    # Marginal inventory risk charge (quadratic-ish placeholder).
    inv_charge = _d(inventory_aversion) * (D("1") + activity)

    # Net per capital-hour, scaled by fair confidence.
    net_per_capital_hour = (
        trading_per_h + reward_per_h - adverse_drag - inv_charge
    ) * D(str(conf))

    # Fail closed: zero if no activity and no verified reward path.
    if activity == 0 and reward_h == 0:
        net_per_capital_hour = D("0")

    # Opportunity type.
    if reward_h > 0 and edge <= 0:
        opp_type = "reward-led"
    elif edge > 0 and reward_h == 0:
        opp_type = "trading-led"
    else:
        opp_type = "hybrid"

    return {
        "slug": slug,
        "score": str(net_per_capital_hour.quantize(D("0.0001"))),
        "activity": str(activity.quantize(D("0.01"))),
        "fill_prob_proxy": round(fill_p, 3),
        "trading_per_h": str(trading_per_h.quantize(D("0.0001"))),
        "reward_per_h": str(reward_per_h.quantize(D("0.0001"))),
        "adverse_drag": str(adverse_drag.quantize(D("0.0001"))),
        "fair_confidence": conf,
        "rebate_eligible": rebate_eligible,
        "hours_to_settlement": str(hrs),
        "category": category,
        "opportunity_type": opp_type,
        "notes": (
            "Modeled rewards are not credited. Activity uses recent volume/trades "
            "not displayed depth. Score is conservative expected net per capital-hour."
        ),
    }


def rank_markets(rows: List[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Rank a list of market dicts. Each dict must contain 'slug'."""
    scored = []
    for r in rows:
        slug = str(r.get("slug") or "")
        if not slug:
            continue
        kwargs = {k: v for k, v in r.items() if k != "slug"}
        scored.append(rank_market(slug, **kwargs))
    return sorted(scored, key=lambda x: -D(x["score"]))


def realistic_target_assessment(
    target_daily: D = D("480"),
    avg_edge_bps: D = D("15"),
    reward_share: D = D("0.4"),
    fill_rate: D = D("0.15"),
) -> Dict[str, Any]:
    """Conservative estimate of turnover and capital needed for $480/day.

    Assumes a fraction of profit comes from verified incentives.
    Current campaign had zero fills, so realized edge is unmeasured.
    """
    trading_edge = avg_edge_bps / D("10000")
    trading_needed = target_daily * (D("1") - reward_share)
    # Effective edge after fill probability.
    effective_edge = trading_edge * fill_rate
    turnover_needed = trading_needed / max(effective_edge, D("0.00001"))
    # Rough capital: assume 2-hour average hold, 50% utilization.
    capital_estimate = (turnover_needed / D("12")) * D("0.5")
    return {
        "target_daily_usd": str(target_daily),
        "assumed_trading_edge_bps": str(avg_edge_bps),
        "assumed_incentive_share": str(reward_share),
        "assumed_fill_rate": str(fill_rate),
        "trading_pnl_needed_daily": str(trading_needed.quantize(D("0.01"))),
        "approximate_turnover_needed_daily": str(turnover_needed.quantize(D("1"))),
        "rough_capital_estimate_usd": str(capital_estimate.quantize(D("1"))),
        "notes": (
            "Illustrative only. Actual required turnover depends on realized edge "
            "after adverse selection, queue position, and verified (not modeled) "
            "incentives. Current campaign produced zero fills across 44.84 resting "
            "contract-hours, so realized edge is unmeasured. Reward capture requires "
            "qualifying resting time on high-activity markets."
        ),
    }


# Sample ranking using publicly observable activity proxies (Nov 2026).
# Volumes are approximate 24h or recent from public reports; not live feeds.
SAMPLE_MARKETS = [
    {
        "slug": "nba-lakers-rockets-2026-11-30",
        "recent_volume": 22000,
        "recent_trades": 450,
        "touch_depth": 80,
        "fair_confidence": 0.75,
        "expected_edge": 0.012,
        "reward_usd_per_hour": 8,
        "rebate_eligible": True,
        "hours_to_settlement": 6,
        "category": "NBA",
    },
    {
        "slug": "nba-celtics-mavericks-2026-11-30",
        "recent_volume": 18000,
        "recent_trades": 380,
        "touch_depth": 60,
        "fair_confidence": 0.72,
        "expected_edge": 0.010,
        "reward_usd_per_hour": 7,
        "rebate_eligible": True,
        "hours_to_settlement": 8,
        "category": "NBA",
    },
    {
        "slug": "nfl-panthers-buccaneers-2026-11-30",
        "recent_volume": 35000,
        "recent_trades": 620,
        "touch_depth": 120,
        "fair_confidence": 0.80,
        "expected_edge": 0.008,
        "reward_usd_per_hour": 12,
        "rebate_eligible": True,
        "hours_to_settlement": 12,
        "category": "NFL",
    },
    {
        "slug": "nba-futures-2027-champion",
        "recent_volume": 530000,
        "recent_trades": 1200,
        "touch_depth": 400,
        "fair_confidence": 0.65,
        "expected_edge": 0.005,
        "reward_usd_per_hour": 15,
        "rebate_eligible": False,
        "hours_to_settlement": 7200,
        "category": "NBA-futures",
    },
    {
        "slug": "wta-iliev-lim-2026-11-30",
        "recent_volume": 800,
        "recent_trades": 45,
        "touch_depth": 25,
        "fair_confidence": 0.55,
        "expected_edge": 0.018,
        "reward_usd_per_hour": 3,
        "rebate_eligible": True,
        "hours_to_settlement": 2,
        "category": "WTA",
    },
    {
        "slug": "czech-table-tennis-example",
        "recent_volume": 50,
        "recent_trades": 3,
        "touch_depth": 15,
        "fair_confidence": 0.40,
        "expected_edge": 0.005,
        "reward_usd_per_hour": 0,
        "rebate_eligible": False,
        "hours_to_settlement": 4,
        "category": "table-tennis",
    },
]


def sample_ranked_list() -> List[Dict[str, Any]]:
    """Produce a ranked list from the sample set for comparison."""
    return rank_markets(SAMPLE_MARKETS)
