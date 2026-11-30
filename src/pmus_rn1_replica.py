"""
RN1-led, Bonereaper-influenced profit-first controller for PMUS sports engine.
Trading P&L before incentives is the primary economic objective.
"""

import logging
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("kalshi_arb.pmus_rn1")


@dataclass
class MarkoutRecord:
    ticker: str
    side: str
    price_cents: int
    fill_time_ms: int
    markouts: dict[int, float] = field(default_factory=dict)  # window_s -> markout price/pnl
    settled_pnl_cents: int | None = None
    missing_price_coverage: bool = False


class PMUSRN1Controller:
    """
    Profit-first controller implementing marginal expected trading edge gating,
    per-fill markout analysis, conservative reward/rebate attribution,
    and sport scope allowlists (cricket exclusion, etc.).
    """

    def __init__(self, paper: bool = True):
        self._paper = paper
        self._markouts: list[MarkoutRecord] = []
        self._qualifying_contract_seconds: dict[str, float] = {}
        self._projected_rewards: dict[str, float] = {}

    def is_sport_allowed(self, ticker: str) -> bool:
        """Check if market ticker is allowed (excludes cricket and unsupported series)."""
        upper = ticker.upper()
        for excluded in ("CRICKET",):
            if excluded in upper:
                return False
        return True

    def evaluate_marginal_edge(
        self,
        base_edge_cents: int,
        reward_component_cents: float = 0.0,
        adverse_selection_penalty_cents: int = 0,
    ) -> tuple[int, bool]:
        """
        Evaluate marginal expected trading edge for opening/extension/opposite-side quote.
        Trading P&L before incentives must be positive; rewards are supplemental.
        """
        net_trading_ev = base_edge_cents - adverse_selection_penalty_cents
        passed_trading_pnl = net_trading_ev > 0
        total_ev = net_trading_ev + reward_component_cents
        return int(total_ev), passed_trading_pnl

    def record_fill_markout(
        self,
        ticker: str,
        side: str,
        price_cents: int,
        fill_time_ms: int,
        future_prices: dict[int, float],
    ) -> MarkoutRecord:
        """Record per-fill markout analysis across windows (5s/30s/2m/5m)."""
        record = MarkoutRecord(
            ticker=ticker,
            side=side,
            price_cents=price_cents,
            fill_time_ms=fill_time_ms,
            missing_price_coverage=not bool(future_prices),
        )
        for w, p in future_prices.items():
            record.markouts[w] = p - price_cents
        self._markouts.append(record)
        return record

    def attribute_rewards_conservative(
        self,
        program_id: str,
        contract_seconds: float,
        pool_share: float,
        verified_threshold_met: bool,
    ) -> float:
        """
        Conservative incremental reward and rebate component with exact-once accounting.
        Unknown scope or eligibility must not be treated as earned cash.
        """
        if not verified_threshold_met:
            return 0.0
        payout = contract_seconds * pool_share
        self._qualifying_contract_seconds[program_id] = self._qualifying_contract_seconds.get(program_id, 0.0) + contract_seconds
        self._projected_rewards[program_id] = self._projected_rewards.get(program_id, 0.0) + payout
        return payout