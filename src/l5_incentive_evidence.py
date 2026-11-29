"""Offline incentive attribution. Not an execution authorization or payout forecast."""
from dataclasses import dataclass
from decimal import Decimal

KINDS = frozenset(("liquidity", "volume", "fill", "maker_rebate", "taker_refund"))
ZERO = Decimal("0")

@dataclass(frozen=True)
class Credit:
    payment_id: str
    kind: str
    amount: Decimal
    venue_confirmed: bool
    already_in_trading_pnl: bool = False

def realized_net(trading_pnl: Decimal, credits: list[Credit]) -> Decimal:
    """Trading P&L must already include execution fees, before separate credits."""
    if not trading_pnl.is_finite():
        raise ValueError("invalid trading P&L")
    seen = {}
    total = trading_pnl
    for c in credits:
        if not c.payment_id or c.kind not in KINDS or not c.amount.is_finite() or c.amount < ZERO:
            raise ValueError("invalid credit")
        if c.payment_id in seen:
            if seen[c.payment_id] != c:
                raise ValueError("conflicting payment evidence")
            continue
        seen[c.payment_id] = c
        if c.venue_confirmed and not c.already_in_trading_pnl:
            total += c.amount
    return total

def required_maker_notional(other_notional: Decimal, share: Decimal) -> Decimal:
    """Own notional needed for share of total including own; scenario only."""
    if not other_notional.is_finite() or not share.is_finite() or other_notional < ZERO or not ZERO < share < 1:
        raise ValueError("invalid share scenario")
    return other_notional * share / (1 - share)
