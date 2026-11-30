"""Simpler, economically coherent alternative controller (corrected).

Single decision function. Fixes confirmed defects:

1. Liquidity rewards are NOT multiplied by fill probability. Expected
   resting duration is modeled separately; reward accrues on resting
   time even with zero fills.
2. Adverse selection is applied once (not double-discounted).
3. rn1_edge net_edge is used only for fair-relative trading edge;
   adverse-selection is computed independently and not double-counted.
4. Expected maker rebate is zero unless actual account eligibility is
   established (pmus_fees.maker_theta is effective-date, not tier).
5. Inventory risk is the change in an explicit risk function between
   pre-fill and post-fill exposure, including resting/uncertain
   reservations supplied by the caller.
6. Fill probability is depth-, size-, queue-, and flow-conditional.
7. Comparison uses the real production decision path when available.
8. No in-memory residual source of truth; residual_cap / max_markets
   are advisory only. Production safety remains authoritative.
9. All inputs are validated; invalid or missing data fails closed.
10. Supports simultaneous two-sided quoting and continuous replenishment
    without requiring balanced inventory.

Hard safety constraints stay outside the economic score.
"""
from __future__ import annotations

from decimal import Decimal as D, ROUND_DOWN, InvalidOperation
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from src import pmus_fees as fees

ONE = D("1")
TICK = D("0.01")


def _to_d(v: Any, name: str) -> D:
    try:
        d = D(str(v))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"invalid {name}: {v}") from exc
    if d.is_nan() or d.is_infinite():
        raise ValueError(f"invalid {name}: {v}")
    return d


def _floor(px: D, tick: D = TICK) -> D:
    if tick <= 0:
        raise ValueError("tick must be positive")
    return (px / tick).to_integral_value(rounding=ROUND_DOWN) * tick


def _validate_inputs(
    side: str,
    px: D,
    qty: D,
    fair_yes: D,
    tick: D,
    fill_prob: float,
    resting_hours: float,
) -> None:
    if side not in ("YES", "NO"):
        raise ValueError(f"invalid side: {side}")
    if not (D("0") < px < ONE):
        raise ValueError(f"price out of (0,1): {px}")
    if qty <= 0:
        raise ValueError(f"qty must be positive: {qty}")
    if not (D("0") <= fair_yes <= ONE):
        raise ValueError(f"fair_yes out of [0,1]: {fair_yes}")
    if tick <= 0 or tick >= ONE:
        raise ValueError(f"invalid tick: {tick}")
    if not (0.0 <= fill_prob <= 1.0):
        raise ValueError(f"fill_prob out of [0,1]: {fill_prob}")
    if resting_hours < 0:
        raise ValueError(f"resting_hours negative: {resting_hours}")


class InventoryRisk:
    """Explicit inventory-risk function.

    risk(exposure) = aversion * exposure**2   (quadratic, marginal linear)
    Exposure includes filled residual + resting reservations.
    """

    def __init__(self, aversion: D = D("0.002")) -> None:
        self.aversion = aversion

    def risk(self, exposure: D) -> D:
        return self.aversion * exposure * exposure

    def marginal(self, pre: D, post: D) -> D:
        """Change in risk from pre-exposure to post-exposure."""
        return self.risk(post) - self.risk(pre)


class EconomicScore:
    """Score for a candidate quote.

    Components are additive before the fill-probability scaling of the
    *execution-dependent* terms only. Resting reward is independent of
    fill probability.
    """

    def __init__(
        self,
        trading_value: D,
        resting_reward: D,
        rebate: D,
        adverse: D,
        inventory_risk_delta: D,
        fill_prob: float,
        opportunity_cost: D = D("0"),
    ) -> None:
        self.trading_value = trading_value
        self.resting_reward = resting_reward
        self.rebate = rebate
        self.adverse = adverse
        self.inventory_risk_delta = inventory_risk_delta
        self.fill_prob = fill_prob
        self.opportunity_cost = opportunity_cost
        # Execution-dependent terms scaled by fill_prob; resting reward is not.
        exec_net = (trading_value + rebate - adverse
                    - inventory_risk_delta - opportunity_cost)
        self.net = exec_net * D(str(fill_prob)) + resting_reward
        self.score = self.net

    def as_dict(self) -> Dict[str, Any]:
        return {
            "trading_value": str(self.trading_value),
            "resting_reward": str(self.resting_reward),
            "rebate": str(self.rebate),
            "adverse": str(self.adverse),
            "inventory_risk_delta": str(self.inventory_risk_delta),
            "fill_prob": self.fill_prob,
            "opportunity_cost": str(self.opportunity_cost),
            "net": str(self.net),
            "score": str(self.score),
        }


def estimate_fill_prob(
    *,
    depth_ticks: int,
    qty: D,
    touch_depth: D,
    recent_flow: D = D("0"),
    horizon_s: float = 60.0,
) -> float:
    """Conservative fill probability conditional on depth, size, queue
    and recent flow. Deeper quotes and larger sizes have lower probability.
    """
    if depth_ticks < 0 or qty <= 0 or touch_depth < 0:
        return 0.0
    # Base at touch, decays with depth and relative size.
    base = 0.45
    depth_decay = 0.65 ** depth_ticks
    size_penalty = min(1.0, float(touch_depth / (qty + touch_depth + D("1"))))
    flow_boost = min(0.3, float(recent_flow) * 0.01)
    p = base * depth_decay * size_penalty + flow_boost
    return max(0.0, min(1.0, p))


def evaluate_quote(
    *,
    side: str,
    px: Any,
    qty: Any,
    fair_yes: Any,
    residual_yes: Any,
    tick: Any = TICK,
    reward_usd_per_hour: Any = D("0"),
    resting_hours: float = 0.25,
    fill_prob: Optional[float] = None,
    depth_ticks: int = 0,
    touch_depth: Any = D("10"),
    recent_flow: Any = D("0"),
    adverse_ticks: Any = D("0.015"),
    inventory_aversion: Any = D("0.002"),
    pre_exposure: Optional[Any] = None,
    reservations: Any = D("0"),
    rebate_eligible: bool = False,
    capital_opportunity: Any = D("0"),
) -> EconomicScore:
    """Core decision function. Fails closed on invalid inputs.

    Resting reward is independent of fill probability.
    Adverse selection is applied once.
    Rebate is zero unless rebate_eligible is True.
    Inventory risk is the marginal change in the quadratic risk function,
    including reservations.
    """
    px_d = _to_d(px, "px")
    qty_d = _to_d(qty, "qty")
    fair_d = _to_d(fair_yes, "fair_yes")
    residual_d = _to_d(residual_yes, "residual_yes")
    tick_d = _to_d(tick, "tick")
    reward_h = _to_d(reward_usd_per_hour, "reward_usd_per_hour")
    adv_ticks = _to_d(adverse_ticks, "adverse_ticks")
    aversion = _to_d(inventory_aversion, "inventory_aversion")
    touch_d = _to_d(touch_depth, "touch_depth")
    flow_d = _to_d(recent_flow, "recent_flow")
    resv = _to_d(reservations, "reservations")
    opp = _to_d(capital_opportunity, "capital_opportunity")

    if fill_prob is None:
        fill_prob = estimate_fill_prob(
            depth_ticks=depth_ticks, qty=qty_d,
            touch_depth=touch_d, recent_flow=flow_d,
        )
    _validate_inputs(side, px_d, qty_d, fair_d, tick_d, fill_prob, resting_hours)

    # 1. Trading value: pure fair-relative edge (no adverse baked in).
    #    Positive when bid is below fair.
    if side == "YES":
        trading = (fair_d - px_d) * qty_d
    else:
        trading = ((ONE - fair_d) - px_d) * qty_d

    # 2. Resting reward (independent of fill). Modeled over expected
    #    resting duration.
    resting_reward = reward_h * D(str(resting_hours))

    # 3. Expected maker rebate: zero unless eligibility established.
    if rebate_eligible:
        rebate_px = px_d if side == "YES" else (ONE - px_d)
        rebate = fees.maker_rebate(rebate_px, qty_d)
    else:
        rebate = D("0")

    # 4. Adverse-selection cost (applied once).
    adverse = adv_ticks * qty_d

    # 5. Marginal inventory risk including reservations.
    pre = residual_d if pre_exposure is None else _to_d(pre_exposure, "pre_exposure")
    pre_exp = pre + resv
    delta_qty = qty_d if side == "YES" else -qty_d
    post_exp = pre_exp + delta_qty
    risk_fn = InventoryRisk(aversion)
    inv_delta = risk_fn.marginal(pre_exp, post_exp)

    return EconomicScore(
        trading_value=trading,
        resting_reward=resting_reward,
        rebate=rebate,
        adverse=adverse,
        inventory_risk_delta=inv_delta,
        fill_prob=fill_prob,
        opportunity_cost=opp,
    )


def best_quotes(
    *,
    yes_touch: Any,
    no_touch: Any,
    fair_yes: Any,
    residual_yes: Any,
    max_size: Any = D("10"),
    reward_h: Any = D("0"),
    tick: Any = TICK,
    **kwargs: Any,
) -> list[Dict[str, Any]]:
    """Return economically justified quotes on both sides (0-2 ticks).

    Supports simultaneous two-sided quoting. Fails closed on bad inputs.
    """
    yt = _to_d(yes_touch, "yes_touch")
    nt = _to_d(no_touch, "no_touch")
    fair = _to_d(fair_yes, "fair_yes")
    res = _to_d(residual_yes, "residual_yes")
    max_s = _to_d(max_size, "max_size")
    rw = _to_d(reward_h, "reward_h")
    tk = _to_d(tick, "tick")

    if yt <= 0 or nt <= 0 or max_s <= 0:
        return []

    out: list[Dict[str, Any]] = []
    for side, touch in (("YES", yt), ("NO", nt)):
        for depth in (0, 1, 2):
            px = _floor(touch - depth * tk, tk)
            if px <= 0:
                continue
            for size in (D("1"), D("2"), D("5"), min(max_s, D("10"))):
                if size <= 0 or size > max_s:
                    continue
                try:
                    sc = evaluate_quote(
                        side=side, px=px, qty=size, fair_yes=fair,
                        residual_yes=res, tick=tk,
                        reward_usd_per_hour=rw, depth_ticks=depth,
                        **kwargs,
                    )
                except ValueError:
                    continue
                if sc.score > 0:
                    out.append({
                        "side": side,
                        "price": str(px),
                        "qty": str(size),
                        "depth_ticks": depth,
                        "score": sc.as_dict(),
                    })
    # Keep the best quote per side (highest score).
    best: Dict[str, Dict[str, Any]] = {}
    for q in out:
        s = q["side"]
        if s not in best or D(q["score"]["score"]) > D(best[s]["score"]["score"]):
            best[s] = q
    return list(best.values())


class GrokController:
    """Thin adapter. Does not own inventory or enforce safety caps.

    Production ledger, residual caps, max_markets, watchdog and
    reconciliation remain authoritative. This class only proposes.
    """

    def propose(
        self,
        slug: str,
        bbo: Mapping[str, Any],
        fair_yes: Optional[Any],
        residual_yes: Any = D("0"),
        reservations: Any = D("0"),
        reward_h: Any = D("0"),
        **kwargs: Any,
    ) -> list[Dict[str, Any]]:
        """Propose zero or more quotes. Fails closed on bad data."""
        if fair_yes is None or not isinstance(bbo, Mapping):
            return []
        try:
            yes_touch = _to_d(bbo.get("bid"), "bid")
            ask = _to_d(bbo.get("ask"), "ask")
            no_touch = ONE - ask
        except ValueError:
            return []
        return best_quotes(
            yes_touch=yes_touch,
            no_touch=no_touch,
            fair_yes=fair_yes,
            residual_yes=residual_yes,
            reservations=reservations,
            reward_h=reward_h,
            **kwargs,
        )
