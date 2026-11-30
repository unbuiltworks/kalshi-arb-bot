"""Market opportunity ranker for L5 using real venue observations.

All economics in dollars. Rewards computed from actual program parameters
(conservative incremental share). Rebate defaults to zero. Inventory risk
from supplied portfolio exposure. No unsupported hourly assumptions.
"""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional

from .pmus_market_discovery import VenueObservation


def _d(v: Any, default: D = D("0")) -> D:
    try:
        return D(str(v)) if v is not None else default
    except Exception:
        return default


def estimate_fill_probability(
    shares_traded: D,
    touch_depth: D,
    proposed_size: D,
    resting_hours: D = D("1"),
) -> float:
    """Calibrated proxy from activity and queue.

    Higher recent traded volume and smaller queue ahead raise fill probability.
    Capped conservatively. Not a fitted model; uses observed volume as proxy
    for flow intensity.
    """
    if shares_traded <= 0 or proposed_size <= 0:
        return 0.0
    # Rough intensity: trades per hour proxy (assume recent is ~24h window)
    intensity = float(shares_traded / D("24"))
    queue_factor = float(min(D("1"), proposed_size / max(touch_depth, D("1"))))
    # Base fill chance scales with intensity relative to typical NBA game volume
    base = min(0.35, intensity / 5000.0)
    p = base * (0.3 + 0.7 * (1.0 - queue_factor)) * float(min(resting_hours, D("4")))
    return max(0.0, min(0.45, p))


def incremental_reward_usd(
    reward_pool: D,
    target_size: D,
    discount_factor: D,
    our_size: D,
    ticks_from_best: int = 0,
    competing_size_estimate: Optional[D] = None,
    qualification_fraction: float = 0.5,
) -> D:
    """Conservative expected reward for our resting size over the period.

    Score = DF^ticks * size. Share of pool ≈ our_score / total_score.
    Total score approximated by target_size (or competing if larger).
    qualification_fraction accounts for time the book qualifies.
    Pool is treated as the period pool for this market; may be shared — hence conservative.
    """
    if reward_pool <= 0 or our_size <= 0 or target_size <= 0:
        return D("0")
    our_score = (discount_factor ** ticks_from_best) * our_size
    total_score = max(target_size, competing_size_estimate or target_size)
    share = our_score / total_score
    # Cap share at 20% to avoid over-optimism when we are large relative to target
    share = min(share, D("0.20"))
    expected = reward_pool * share * D(str(qualification_fraction))
    # Minimum payout $1; if below, zero
    return expected if expected >= D("1") else D("0")


def marginal_inventory_risk(
    proposed_size: D,
    price: D,
    current_yes_exposure: D = D("0"),
    current_no_exposure: D = D("0"),
    aversion: D = D("0.001"),
) -> D:
    """Quadratic-style marginal risk from actual portfolio exposure.

    Risk increases with net residual already held on the side being added.
    """
    side_exposure = max(current_yes_exposure, current_no_exposure)
    marginal = aversion * (side_exposure + proposed_size) * proposed_size * price
    return marginal


def rank_observation(
    obs: VenueObservation,
    *,
    proposed_size: D = D("10"),
    ticks_from_best: int = 0,
    current_yes_exposure: D = D("0"),
    current_no_exposure: D = D("0"),
    rebate_eligible: bool = False,
    max_capital_usd: D = D("12"),
    resting_hours: D = D("1"),
) -> Dict[str, Any]:
    """Produce a ranking row from a real observation.

    All components in dollars. Score is expected net per capital-hour
    within existing limits.
    """
    if obs.best_bid is None or obs.best_ask is None:
        return {"slug": obs.slug, "score": "0", "viable": False, "reason": "no book"}

    # Propose competitive maker: join best bid (or improve by 1 tick if room)
    proposed_px = obs.best_bid
    capital_req = proposed_px * proposed_size
    if capital_req > max_capital_usd:
        # Scale size down to fit capital limit
        proposed_size = (max_capital_usd / proposed_px).quantize(D("0.01"))
        capital_req = proposed_px * proposed_size

    fill_p = estimate_fill_probability(
        obs.shares_traded, obs.bid_shares_at_touch, proposed_size, resting_hours
    )

    # Trading economics: fair-relative edge (proxy)
    fair = obs.fair_proxy or obs.mid or proposed_px
    edge_per_contract = fair - proposed_px  # positive if bidding below fair
    trading_value = edge_per_contract * proposed_size * D(str(fill_p))
    # Adverse selection drag (conservative 1.5c per fill)
    adverse_drag = D("0.015") * proposed_size * D(str(fill_p))

    # Reward (incremental, conservative)
    reward = incremental_reward_usd(
        obs.reward_pool,
        obs.target_size,
        obs.discount_factor,
        proposed_size,
        ticks_from_best,
        competing_size_estimate=obs.bid_shares_at_touch,
        qualification_fraction=0.4,
    )

    # Rebate only if verified
    rebate = D("0")
    if rebate_eligible:
        # Would apply maker rebate formula; default off
        rebate = D("0")

    inv_risk = marginal_inventory_risk(
        proposed_size, proposed_px, current_yes_exposure, current_no_exposure
    )

    # Net expected over the resting window
    net_expected = trading_value + reward + rebate - adverse_drag - inv_risk
    # Per capital-hour
    capital_hours = capital_req * resting_hours
    score = net_expected / max(capital_hours, D("0.01")) if capital_hours > 0 else D("0")

    # Scale by fair confidence
    score = score * D(str(obs.fair_confidence))

    viable = net_expected > D("0.5") and capital_req <= max_capital_usd and fill_p > 0.01

    return {
        "slug": obs.slug,
        "score": f"{score:.4f}",
        "viable": viable,
        "category": obs.category,
        "period": obs.period,
        "best_bid": str(obs.best_bid),
        "best_ask": str(obs.best_ask),
        "last_trade": str(obs.last_trade) if obs.last_trade else None,
        "fair_proxy": str(fair),
        "fair_confidence": obs.fair_confidence,
        "observation_ts": obs.observation_ts,
        "shares_traded": str(obs.shares_traded),
        "open_interest": str(obs.open_interest),
        "proposed_px": str(proposed_px),
        "proposed_size": str(proposed_size),
        "fill_prob": round(fill_p, 4),
        "trading_value_usd": f"{trading_value:.2f}",
        "adverse_drag_usd": f"{adverse_drag:.2f}",
        "incremental_reward_usd": f"{reward:.2f}",
        "rebate_usd": str(rebate),
        "inventory_risk_usd": f"{inv_risk:.2f}",
        "net_expected_usd": f"{net_expected:.2f}",
        "capital_req_usd": f"{capital_req:.2f}",
        "worst_case_exposure_usd": f"{capital_req:.2f}",  # full loss of capital if wrong
        "reward_pool": str(obs.reward_pool),
        "target_size": str(obs.target_size),
        "discount_factor": str(obs.discount_factor),
        "notes": obs.notes + " Rebate defaulted to 0 (eligibility unverified). Fair is last/mid proxy.",
    }


def rank_observations(
    observations: List[VenueObservation],
    **kwargs: Any,
) -> List[Dict[str, Any]]:
    rows = [rank_observation(o, **kwargs) for o in observations]
    return sorted(rows, key=lambda r: -D(r.get("score") or "0"))


def corrected_turnover_assessment(
    target_daily: D = D("480"),
    incentive_share: D = D("0.4"),
    realized_edge_bps: D = D("15"),
) -> Dict[str, Any]:
    """Correct turnover math.

    At 15 bps realized trading edge, trading PnL of $288 requires
    $192,000 of executed turnover (not proposed notional).
    """
    trading_needed = target_daily * (D("1") - incentive_share)
    edge = realized_edge_bps / D("10000")
    executed_turnover = trading_needed / edge
    return {
        "target_daily_usd": str(target_daily),
        "incentive_share_assumed": str(incentive_share),
        "trading_pnl_needed_daily": str(trading_needed),
        "realized_edge_bps": str(realized_edge_bps),
        "executed_turnover_required_daily": str(executed_turnover),
        "note": (
            "Executed turnover is the volume that must actually fill at the "
            "realized edge. Proposed order notional is larger by 1/fill_rate. "
            "Current campaign had zero fills, so realized edge is unmeasured. "
            "Prioritize within existing ~$12 resting capital limits."
        ),
    }
