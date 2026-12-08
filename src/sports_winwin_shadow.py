"""LOG-ONLY shadow of the Sports Win-Win maker configs (B..F) inside the
PMUS sports engine. DEFAULT OFF: acts only when SPORTS_WINWIN_SHADOW=1. With
SPORTS_ACC_ENABLED=YES as well it also logs the accumulator-corrections
config "ACC" (SPORTS_ACC_* flags, each default off). The hook passes only
the BBO, so ACC checks that need fair / depth / programme data log their
fail-closed reason (open_no_fair, open_depth, reward_no_programme).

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


def _inv(mk: Mapping[str, Any]) -> W.Inventory:
    inv = W.Inventory()
    for s in W.SIDES:
        inv.qty[s] = D(str((mk.get("pos") or {}).get(s) or "0"))
        inv.cost[s] = D(str((mk.get("cost") or {}).get(s) or "0"))
    return inv


def shadow_pass(slug: str, mk: Mapping[str, Any], bbo: Mapping[str, Any],
                log: Callable[..., None],
                env: Optional[Mapping[str, str]] = None) -> None:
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
        cfgs = CONFIGS
        if W.acc_enabled(env):     # accumulator corrections (default OFF)
            cfgs = CONFIGS + (W.accumulator_config(env),)
        for cfg in cfgs:
            d = W.decide(cfg, W.PMUS, book, inv.copy(), resting)
            out[cfg.name] = {
                "quotes": {s: None if q is None else [str(q[0]), str(q[1])]
                           for s, q in d.quotes.items()},
                "taker": None if d.taker is None else [str(x) for x in d.taker],
                "why": d.why}
        log("WINWIN_SHADOW", slug=slug, bid=str(book.yes_bid),
            ask=str(book.yes_ask), floor=str(inv.floor()), configs=out,
            label="shadow intent only; no order path reads this")
    except Exception:                                  # noqa: BLE001
        return None
    return None
