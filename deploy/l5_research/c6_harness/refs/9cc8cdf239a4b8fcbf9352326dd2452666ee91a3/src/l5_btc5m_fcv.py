"""Fill-conditioned valuation (FCV) for the BTC5m Win-Win ACCUMULATION admission (pure; stdlib only; no I/O).

DEFAULT OFF. Only `L5_BTC5M_WINWIN_FCV=ON` (together with L5_BTC5M_WINWIN_DECIDE=ON) makes the controller use it,
and only for the dynamic-accumulation PLACE that Win-Win narrows. Unset / any other value: the controller never
calls this module and every decision is byte-identical to before.

WHAT IT REPLACES. Without it Win-Win values a directional/open add on side s at the conservative band edge
`p_s - band` (band 0.02): p_up alone, ignoring the market mid, and ignoring that a passive bid only fills when the
market comes to it. Offline evidence (analysis/l5/btc5m/fcv/, MODELED, replay has not matched live): the market mid
is better calibrated than p_up (Brier ~0.104 vs ~0.140), but unconditional mid value overstates what a *filled*
passive add is worth (mid edge +~0.10/ct unconditional vs ~-0.02/ct over proposals that a later book touch filled).

VALUATION (per side s, per candidate maker price px; all prices are side prices in [0, 1]):

    base   = w * mid_s + (1 - w) * p_s                     shrunk blend (w = 0 is today's p_up)
    res    = r0 + k * max(0, mid_s - px) + kt * late        fill-conditioned adverse-selection reservation
    fair_s = clamp(base - res, 0.01, 0.99)

  * r0 defaults to today's band (0.02), so w = k = kt = 0 reproduces today's fair exactly (shrinkage prior).
  * k: the fraction of the quote's distance below mid that a fill gives back (a deep passive bid fills mostly when
    the market has moved down to it). It makes a lower reprice worth less than its full price drop.
  * kt * late, late = max(0, 1 - t_left / late_s): optional extra reservation as the window ends (default 0).
  * COMPLETIONS get NO markout reservation and are never valued here: their locked complementary payout is
    deterministic, and Win-Win passes them through exactly as before (selective completion unchanged).
  * Inputs unreadable (no p_up, no two-sided book, crossed book) -> None -> Win-Win drops the add (no new
    exposure), exactly as it does today without p_up. Size, caps, maker-only, pairing: untouched (Win-Win can only
    drop, shrink or lower a price).

PARAMETERS. `L5_BTC5M_WINWIN_FCV_PARAMS` = "w=0.35,k=0.4,r0=0.02,kt=0,late_s=120" (any subset). An unparsable or
out-of-range value fails CLOSED: `config()` returns INVALID and every add is dropped.

No accumulation rule here is established by settled evidence; this is a valuation input, not a validated rule.
"""
import os
from decimal import Decimal as D, InvalidOperation

ENV = "L5_BTC5M_WINWIN_FCV"
PARAMS_ENV = "L5_BTC5M_WINWIN_FCV_PARAMS"
ZERO, ONE, LO, HI = D("0"), D("1"), D("0.01"), D("0.99")
#: defaults: the shrunk offline fit (see analysis/l5/btc5m/fcv/README); r0 = today's band.
DEFAULTS = {"w": D("0.35"), "k": D("0.4"), "r0": D("0.02"), "kt": D("0"), "late_s": D("120")}
#: (lo, hi) inclusive bounds; outside -> INVALID (fail closed)
BOUNDS = {"w": (ZERO, ONE), "k": (ZERO, ONE), "r0": (ZERO, D("0.2")), "kt": (ZERO, D("0.2")),
          "late_s": (ZERO, D("300"))}
INVALID = "INVALID"


def on(env=None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV) == "ON"


def arm(market_index, env=None):
    """Pre-registered per-window A/B for FCV. `L5_BTC5M_WINWIN_FCV=ALTERNATE`:
    odd 5-minute index since 00:00Z (from the slug) -> arm B (FCV on), even or
    unparseable -> arm A (existing valuation). ON -> B every window. Anything
    else -> OFF (no report, byte-identical)."""
    env = os.environ if env is None else env
    mode = (env.get(ENV) or "").strip()
    if mode == "ON":
        return {"mode": "ON", "arm": "B", "on": True}
    if mode != "ALTERNATE":
        return {"mode": "OFF", "arm": None, "on": False}
    if market_index is None:
        return {"mode": "ALTERNATE", "arm": "A", "on": False,
                "why": "SLUG_UNPARSEABLE"}
    on = market_index % 2 == 1
    return {"mode": "ALTERNATE", "arm": "B" if on else "A", "on": on,
            "window_index": market_index}


def config(env=None):
    """dict of Decimals, or INVALID (fail closed)."""
    env = os.environ if env is None else env
    cfg = dict(DEFAULTS)
    raw = (env.get(PARAMS_ENV) or "").strip()
    if not raw:
        return cfg
    try:
        for part in raw.split(","):
            if not part.strip():
                continue
            k, v = part.split("=", 1)
            k = k.strip()
            if k not in cfg:
                return INVALID
            x = D(v.strip())
            lo, hi = BOUNDS[k]
            if not x.is_finite() or x < lo or x > hi:
                return INVALID
            cfg[k] = x
    except (ValueError, InvalidOperation):
        return INVALID
    return cfg


def _d(x):
    if x is None:
        return None
    try:
        v = x if isinstance(x, D) else D(str(x))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return v if v.is_finite() else None


def side_fair(*, side, px, p_up, bid, ask, t_left_s, cfg):
    """Fill-conditioned fair value of ONE contract of `side` ('UP'/'DOWN') bought passively at `px`.
    Returns dict(fair, base, mid, p, res, ...) (Decimals) or None when anything is unreadable."""
    if cfg is INVALID or not isinstance(cfg, dict):
        return None
    p, b, a, x = _d(p_up), _d(bid), _d(ask), _d(px)
    if None in (p, b, a, x) or not (ZERO <= p <= ONE) or not (ZERO <= b < a <= ONE) or side not in ("UP", "DOWN"):
        return None
    mid_up = (b + a) / 2
    mid = mid_up if side == "UP" else ONE - mid_up
    ps = p if side == "UP" else ONE - p
    t = _d(t_left_s)
    late = ZERO
    if t is not None and cfg["late_s"] > 0:
        late = max(ZERO, ONE - max(ZERO, t) / cfg["late_s"])
    base = cfg["w"] * mid + (ONE - cfg["w"]) * ps
    dist = max(ZERO, mid - x)
    res = cfg["r0"] + cfg["k"] * dist + cfg["kt"] * late
    fair = min(HI, max(LO, base - res))
    return {"fair": fair, "base": base, "mid": mid, "p": ps, "res": res, "dist": dist, "late": late}


def fair_fn(*, p_up, bid, ask, t_left_s, cfg):
    """Callable for l5_winwin_decide.decide(fair_fn=...): (ww_side 'YES'/'NO', px) -> (P(YES) or None, info)."""
    def f(ww_side, px):
        side = {"YES": "UP", "NO": "DOWN"}.get(ww_side)
        r = side_fair(side=side, px=px, p_up=p_up, bid=bid, ask=ask, t_left_s=t_left_s, cfg=cfg)
        if r is None:
            return None, {"why": "fcv_unreadable" if cfg is not INVALID else "fcv_params_invalid"}
        p_yes = r["fair"] if side == "UP" else ONE - r["fair"]
        return p_yes, r
    return f
