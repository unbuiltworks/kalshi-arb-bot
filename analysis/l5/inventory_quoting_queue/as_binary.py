"""AS-binary: Avellaneda-Stoikov quoting adapted to a 0/1 contract held to
settlement (see PREREGISTRATION.md). RESEARCH ONLY, not wired anywhere.

Duck-types src.sports_winwin_maker.decide(cfg, venue, book, inv, live) so the
existing replay engine (replay_abcd.sim) runs it unchanged.
"""
import math
from dataclasses import dataclass
from decimal import Decimal as D
from src import sports_winwin_maker as W

ONE = D(1)


@dataclass(frozen=True)
class ASConfig:
    name: str
    gamma: float            # risk aversion, 1/contract
    h0: int                 # half spread, ticks
    eta: float = 0.1        # size decay (hummingbot eta)
    base_qty: int = 5
    max_qty: int = 15
    per_market_usd: D = D(12)
    max_loss_usd: D = D(5)
    max_imbalance: int = 15
    px_min: D = D("0.05")
    px_max: D = D("0.95")


def quotes(cfg, p, q, tick):
    """Pure AS-binary: returns {side: (px_float, qty_int)} before limits."""
    V = p * (1 - p)
    r = p - cfg.gamma * q * V
    h = cfg.h0 * tick
    raw = {"YES": r - h, "NO": (1 - r) - h}
    out = {}
    for s, b in raw.items():
        qs = q if s == "YES" else -q
        n = cfg.base_qty * math.exp(-cfg.eta * qs)
        if qs < 0:
            n = max(n, min(-qs, cfg.max_qty))
        n = int(round(min(n, cfg.max_qty)))
        if abs(q + (n if s == "YES" else -n)) > cfg.max_imbalance:
            n = max(0, cfg.max_imbalance - (qs if qs > 0 else 0))
            n = min(n, cfg.max_imbalance + (-qs if qs < 0 else 0))
        ps = p if s == "YES" else 1 - p
        q2 = q + (n if s == "YES" else -n)
        dU = n * (ps - b) - 0.5 * cfg.gamma * V * (q2 * q2 - q * q)
        out[s] = (b, n, dU)
    return out


def decide(cfg, venue, book, inv, live):
    tick = float(venue.tick)
    yb, ya = float(book.yes_bid), float(book.yes_ask)
    p = (yb + ya) / 2
    q = float(inv.qty["YES"] - inv.qty["NO"])
    want = {s: None for s in W.SIDES}
    ask = {"YES": book.yes_ask, "NO": ONE - book.yes_bid}
    for s, (b, n, dU) in quotes(cfg, p, q, tick).items():
        if n <= 0 or dU <= 0:
            continue
        px = W._floor_tick(D(str(round(b, 6))), venue)
        px = min(px, ask[s] - venue.tick)
        if px < cfg.px_min or px > cfg.px_max:
            continue
        want[s] = (px, D(n))
    # authorized limits as constraints (not the objective)
    for s in W.SIDES:
        if want[s] is None:
            continue
        px, n = want[s]
        if inv.total_cost() + px * n > cfg.per_market_usd:
            # a quote that reduces |q| is allowed if it does not lower the floor
            x = inv.copy(); x.add(s, px, n)
            if not (x.floor() >= inv.floor()):
                want[s] = None
                continue
        others = [(o, want[o][0], want[o][1]) for o in W.SIDES
                  if want[o] is not None]
        if W.worst_floor(inv, others, venue) < -cfg.max_loss_usd:
            x = inv.copy(); x.add(s, px, n)
            if x.floor() < max(inv.floor(), -cfg.max_loss_usd):
                want[s] = None
    return W.Decision(quotes=want)
