"""Integration adapter for the Grok controller.

Uses the existing PMUS controller's Transport, durable inventory ledger,
fair-value feeds and watchdog. Does not replace production safety.

Usage (behind a flag, never armed by default):

    from src.pmus_grok_adapter import GrokAdapter
    adapter = GrokAdapter(transport, ledger, watchdog)
    quotes = adapter.propose_for_market(slug, bbo, fair, residual, reservations)
"""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Mapping, Optional

from src.pmus_grok_controller import GrokController


class GrokAdapter:
    """Thin integration layer. Production remains the source of truth
    for inventory, residual caps, max_markets, loss stops and deadman.
    """

    def __init__(
        self,
        transport: Any = None,
        ledger: Any = None,
        watchdog: Any = None,
    ) -> None:
        self.transport = transport
        self.ledger = ledger
        self.watchdog = watchdog
        self.ctrl = GrokController()

    def propose_for_market(
        self,
        slug: str,
        bbo: Mapping[str, Any],
        fair_yes: Optional[Any],
        residual_yes: Any = D("0"),
        reservations: Any = D("0"),
        reward_usd_per_hour: Any = D("0"),
        **kwargs: Any,
    ) -> list[dict]:
        """Propose quotes. Caller is responsible for safety checks
        before any submission via the existing gateway.
        """
        if self.watchdog is not None:
            try:
                if getattr(self.watchdog, "halted", lambda: False)():
                    return []
            except Exception:
                return []
        return self.ctrl.propose(
            slug=slug,
            bbo=bbo,
            fair_yes=fair_yes,
            residual_yes=residual_yes,
            reservations=reservations,
            reward_h=reward_usd_per_hour,
            **kwargs,
        )

    def residual_from_ledger(self, slug: str) -> D:
        """Read residual from the durable ledger if available.
        Falls back to zero (fail closed for new exposure).
        """
        if self.ledger is None:
            return D("0")
        try:
            inv = self.ledger.inventory(slug)
            return D(str(inv.get("yes", 0))) - D(str(inv.get("no", 0)))
        except Exception:
            return D("0")
