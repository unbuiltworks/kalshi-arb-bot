"""Simpler, economically coherent alternative to pmus_sports_two_sided.

Single decision function for every proposed order. Reuses existing
execution gateway (Transport), fees, fair-value feeds, settlement
accounting, reconciliation and watchdog interfaces where possible.

Does not force pair completion. Permits asymmetric accumulation.
Hard safety constraints are separate from the economic score.

See comparison harness in tests/test_grok_controller.py.
"""
from __future__ import annotations

from decimal import Decimal as D, ROUND_DOWN
from typing import Any, Dict, Mapping, Optional, Tuple

from src import pmus_fees as fees
from src.pmus_rn1_replica import edge as rn1_edge  # reuse fair-relative edge

ONE = D("1")
TICK = D("0.01")


def _floor(px: D) -> D:
    return (px / TICK).to_integral_value(rounding=ROUND_DOWN) * TICK


class EconomicScore:
    """Single coherent score for a candidate quote.

    score = trading_value
          + expected_incremental_reward
          + expected_maker_rebate
          - adverse_selection_cost
          - marginal_inventory_risk
          - opportunity_cost
    scaled by fill_probability.
    """

    def __init__(self,
                 trading_value: D,
                 reward: D,
                 rebate: D,
                 adverse: D,
                 inventory_risk: D,
                 fill_prob: float,
                 opportunity_cost: D = D("0")) -> None:
        self.trading_value = trading_value
        self.reward = reward
        self.rebate = rebate
        self.adverse = adverse
        self.inventory_risk = inventory_risk
        self.fill_prob = max(0.0, min(1.0, fill_prob))
        self.opportunity_cost = opportunity_cost
        self.net = (trading_value + reward + rebate
                    - adverse - inventory_risk - opportunity_cost)
        self.score = self.net * D(str(self.fill_prob))

    def as_dict(self) -> Dict[str, Any]:
        return {
            "trading_value": str(self.trading_value),
            "reward": str(self.reward),
            "rebate": str(self.rebate),
            "adverse": str(self.adverse),
            "inventory_risk": str(self.inventory_risk),
            "fill_prob": self.fill_prob,
            "opportunity_cost": str(self.opportunity_cost),
            "net": str(self.net),
            "score": str(self.score),
        }


def evaluate_quote(
    *,
    side: str,          # "YES" or "NO"
    px: D,
    qty: D,
    fair_yes: D,
    residual_yes: D,    # current net YES residual (positive = long YES)
    tick: D = TICK,
    reward_usd_per_hour: D = D("0"),
    horizon_h: float = 1.0,
    fill_prob: float = 0.3,
    adverse_ticks: D = D("0.02"),
    inventory_aversion: D = D("0.005"),
    maker_rebate_theta: Optional[D] = None,
    capital_opportunity: D = D("0"),
) -> EconomicScore:
    """Core decision function. Returns score for this (side, px, qty)."""
    if side not in ("YES", "NO") or px <= 0 or px >= ONE or qty <= 0:
        return EconomicScore(D("0"), D("0"), D("0"), D("0"), D("0"), 0.0)

    # 1. Expected trading value (fair-relative edge, reuse existing helper)
    #    For a bid, edge is positive when px < fair.
    e = rn1_edge(side=side, px=px, tick=tick, fair_yes=fair_yes,
                 adds_exposure=True)
    trading = D(str(e.get("net_edge") or 0)) * qty

    # 2. Expected incremental liquidity reward (haircut already applied upstream)
    reward = reward_usd_per_hour * D(str(horizon_h)) * (qty / max(qty, D("1")))

    # 3. Expected maker rebate (actual account tier; default published theta)
    theta = maker_rebate_theta if maker_rebate_theta is not None else fees.maker_theta()
    rebate = fees.maker_rebate(px if side == "YES" else (ONE - px),
                               qty, when=None)  # uses current theta

    # 4. Adverse-selection cost (simple: expected adverse move * fill_prob)
    adverse = adverse_ticks * qty * D(str(fill_prob))

    # 5. Marginal portfolio inventory risk
    #    Penalty grows with absolute residual after this fill.
    new_residual = residual_yes + (qty if side == "YES" else -qty)
    inventory_risk = inventory_aversion * abs(new_residual) * qty

    # 6. Fill probability (caller supplies; conservative default)
    # 7. Capital utilization / opportunity cost (caller supplies)

    return EconomicScore(
        trading_value=trading,
        reward=reward,
        rebate=rebate,
        adverse=adverse,
        inventory_risk=inventory_risk,
        fill_prob=fill_prob,
        opportunity_cost=capital_opportunity,
    )


def best_quote_for_side(
    side: str,
    touch: D,
    fair_yes: D,
    residual: D,
    max_size: D,
    reward_h: D = D("0"),
    **kwargs: Any,
) -> Optional[Tuple[D, D, EconomicScore]]:
    """Search 0-2 ticks behind touch for the highest-score size/price."""
    best: Optional[Tuple[D, D, EconomicScore]] = None
    for offset in (0, 1, 2):
        px = _floor(touch - offset * TICK)
        if px <= 0:
            continue
        for size in (D("1"), D("2"), D("5"), min(max_size, D("10"))):
            if size <= 0 or size > max_size:
                continue
            sc = evaluate_quote(
                side=side, px=px, qty=size, fair_yes=fair_yes,
                residual_yes=residual, reward_usd_per_hour=reward_h,
                **kwargs,
            )
            if sc.score > 0 and (best is None or sc.score > best[2].score):
                best = (px, size, sc)
    return best


class GrokController:
    """Minimal controller that uses the single economic function.

    Designed to be driven by the existing sports collector tape and
    Transport. Hard safety (loss stops, residual dollar caps, deadman,
    post-only, account reconciliation) remains outside this class.
    """

    def __init__(self, residual_cap_usd: D = D("5"),
                 max_markets: int = 3) -> None:
        self.residual_cap_usd = residual_cap_usd
        self.max_markets = max_markets
        self.inventory: Dict[str, Dict[str, D]] = {}  # slug -> {yes, no}

    def residual(self, slug: str) -> D:
        inv = self.inventory.get(slug, {})
        return inv.get("yes", D("0")) - inv.get("no", D("0"))

    def propose(self, slug: str, bbo: Mapping[str, Any],
                fair_yes: Optional[D], reward_h: D = D("0"),
                **kwargs: Any) -> Optional[Dict[str, Any]]:
        """Return the single best quote for this market, or None."""
        if fair_yes is None or not bbo:
            return None
        yes_touch = D(str(bbo.get("bid") or 0))
        no_touch = ONE - D(str(bbo.get("ask") or 1))
        if yes_touch <= 0 or no_touch <= 0:
            return None

        res = self.residual(slug)
        # Prefer the side that reduces residual if residual is large,
        # otherwise the higher-score side.
        candidates = []
        for side, touch in (("YES", yes_touch), ("NO", no_touch)):
            # soft bias toward residual reduction
            bias = D("0")
            if abs(res) > D("2"):
                if (side == "YES" and res < 0) or (side == "NO" and res > 0):
                    bias = D("0.005")
            q = best_quote_for_side(
                side, touch, fair_yes, res, max_size=D("10"),
                reward_h=reward_h + bias, **kwargs,
            )
            if q:
                candidates.append((side, *q))

        if not candidates:
            return None
        side, px, size, score = max(candidates, key=lambda c: c[3].score)
        if score.score <= 0:
            return None
        return {
            "slug": slug,
            "side": side,
            "price": str(px),
            "qty": str(size),
            "score": score.as_dict(),
            "residual_before": str(res),
        }

    def on_fill(self, slug: str, side: str, qty: D, px: D) -> None:
        inv = self.inventory.setdefault(slug, {"yes": D("0"), "no": D("0")})
        key = "yes" if side == "YES" else "no"
        inv[key] += qty
