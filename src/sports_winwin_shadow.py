"""LOG-ONLY shadow of the Sports Win-Win maker configs (B..F) inside the
PMUS sports engine. DEFAULT OFF: acts only when SPORTS_WINWIN_SHADOW=1.

It reads the market's BBO, inventory and open orders, asks
src/sports_winwin_maker.decide() what each config WOULD quote, and logs one
WINWIN_SHADOW line. It returns None, never raises into the engine, never
writes to the market dict, and no order path reads anything it produces.
Labels: shadow intent only; never fills, never P&L.
"""
from __future__ import annotations

import os
from decimal import Decimal as D
from typing import Any, Callable, Mapping, Optional

from src import sports_winwin_maker as W

ENV = "SPORTS_WINWIN_SHADOW"
CONFIGS = (W.CONFIG_B, W.CONFIG_C, W.CONFIG_D, W.CONFIG_E, W.CONFIG_F)


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    return (os.environ if env is None else env).get(ENV, "") == "1"


def accum_on(env: Optional[Mapping[str, str]] = None) -> bool:
    """Both flags exactly on: SPORTS_WINWIN_SHADOW=1 and
    SPORTS_WINWIN_ACCUMULATION=1 (default OFF)."""
    return on(env) and W.accumulation_on(env)


def aggregate_resting(mk: Mapping[str, Any]) -> dict:
    """Every open BUY order per side, aggregated: total remaining qty at
    the qty-weighted price (same notional). Exact for the worst-case floor:
    orders on one side move the payoff vector in the same direction, so
    the extremes are none or all of them. (The legacy B..F path above keeps
    its last-order-wins map unchanged for flag-off parity.)"""
    agg = {s: [D(0), D(0)] for s in W.SIDES}
    for o in (mk.get("orders") or {}).values():
        if o.get("open") and o.get("side") in agg and \
                str(o.get("action") or "BUY") == "BUY":
            left = D(str(o["qty"])) - D(str(o.get("filled") or "0"))
            if left > 0:
                agg[o["side"]][0] += left
                agg[o["side"]][1] += left * D(str(o["px"]))
    return {s: None if q <= 0 else (n / q, q) for s, (q, n) in agg.items()}


def _inv(mk: Mapping[str, Any]) -> W.Inventory:
    inv = W.Inventory()
    for s in W.SIDES:
        inv.qty[s] = D(str((mk.get("pos") or {}).get(s) or "0"))
        inv.cost[s] = D(str((mk.get("cost") or {}).get(s) or "0"))
    return inv


def _s(x: Any) -> Any:
    """JSON-safe: Decimals and floats as strings, recursively."""
    if isinstance(x, dict):
        return {k: _s(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_s(v) for v in x]
    return x if x is None or isinstance(x, (str, bool)) else str(x)


def shadow_pass(slug: str, mk: Mapping[str, Any], bbo: Mapping[str, Any],
                log: Callable[..., None],
                env: Optional[Mapping[str, str]] = None,
                accum_inputs: Optional[Mapping[str, Any]] = None) -> None:
    if not on(env):
        return None
    try:
        book = W.Book(D(str(bbo["bid"])), D(str(bbo["ask"])))
        if book.yes_ask <= book.yes_bid:
            return None
        inv = _inv(mk)
        resting = {s: None for s in W.SIDES}
        for o in (mk.get("orders") or {}).values():
            if o.get("open") and o.get("side") in resting:
                left = D(str(o["qty"])) - D(str(o.get("filled") or "0"))
                resting[o["side"]] = (D(str(o["px"])), left)
        out = {}
        for cfg in CONFIGS:
            d = W.decide(cfg, W.PMUS, book, inv.copy(), resting)
            out[cfg.name] = {
                "quotes": {s: None if q is None else [str(q[0]), str(q[1])]
                           for s, q in d.quotes.items()},
                "taker": None if d.taker is None else [str(x) for x in d.taker],
                "why": d.why}
        extra = {}
        if W.accumulation_on(env):
            # P1 accumulation (SPORTS_WINWIN_ACCUMULATION=1, default OFF).
            # Missing inputs fail closed (stale / unknown loss state).
            a = dict(accum_inputs or {})
            extra["accumulation"] = _s(W.accumulate(
                W.ACCUM_DEFAULT, W.PMUS, book, inv.copy(),
                aggregate_resting(mk),
                fair=a.get("fair"), book_age_s=a.get("book_age_s"),
                fair_age_s=a.get("fair_age_s"), tte_s=a.get("tte_s"),
                loss_stopped=a.get("loss_stopped"),
                credited_reward_usd=a.get("credited_reward_usd"),
                progress=a.get("progress"),
                block_reason=a.get("block_reason")))
        log("WINWIN_SHADOW", slug=slug, bid=str(book.yes_bid),
            ask=str(book.yes_ask), floor=str(inv.floor()), configs=out,
            label="shadow intent only; no order path reads this", **extra)
    except Exception:                                  # noqa: BLE001
        return None
    return None
