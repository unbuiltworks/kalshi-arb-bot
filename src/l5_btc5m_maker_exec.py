"""BTC5m maker quote IMPROVE (owner #251, 2026-12-11). DEFAULT OFF.

`L5_BTC5M_MAKER_IMPROVE=ON` enables it; unset/empty is OFF (flag-off parity);
any other value is invalid and the dynamic-accumulation step fails closed
(`DACC_MAKER_IMPROVE_CONFIG_INVALID`).

Rule (maker-only, post-only, never crossing): for an OPEN/EXTEND/COMPLETE
quote that would sit AT the own-side touch (bid), quote one tick better
(bid + 1 tick) only when
  * the own-side spread is at least 2 ticks (so bid + tick < own ask), and
  * the valuation at the improved price still clears the fee:
    value(bid + tick) - (bid + tick) - fee >= 0, and
  * bid + tick <= the configured price ceiling (px_hi).
Otherwise the price is unchanged. It never changes quantity, never adds or
drops an order, and every downstream cap (side, unmatched, window loss,
exposure, Win-Win, 0.96 pair target) is re-applied to the improved price
unchanged. A quote one tick BEHIND the touch (passive / negative touch EV)
is never improved.

Labels: MODELLED. Offline evidence (analysis/l5/btc5m/maker_exec/RESULT.md):
the condition is rarely met on the fcvab24 and 14:00Z tapes.
"""
from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Mapping, Optional

FLAG_ENV = "L5_BTC5M_MAKER_IMPROVE"
D = Decimal


def improve_from_env(env: Optional[Mapping[str, str]] = None) -> bool:
    """Raises ValueError on a present-but-invalid value (fail closed)."""
    e = os.environ if env is None else env
    raw = e.get(FLAG_ENV)
    if raw is None or raw.strip() == "":
        return False
    if raw != "ON":
        raise ValueError(FLAG_ENV)
    return True


def improved_price(*, side: str, own_bid: Decimal, own_ask: Decimal,
                   touch: Decimal, tick: Decimal, fee: Decimal,
                   px_hi: Decimal, valuation: Any, vctx: Any
                   ) -> Optional[Decimal]:
    """bid + tick when every condition holds, else None. Never raises."""
    try:
        if own_bid != touch:
            return None
        px = own_bid + tick
        if own_ask - own_bid < 2 * tick or px >= own_ask or px > px_hi:
            return None
        v = valuation.value(side, px, vctx)
        if v is None or v - px - fee < 0:
            return None
        return px
    except Exception:                                          # noqa: BLE001
        return None
