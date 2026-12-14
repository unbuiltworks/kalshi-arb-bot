"""BTC5m DYNAMIC COMPLETION PRICING. DEFAULT OFF.

`L5_BTC5M_DYN_COMPLETION` != "ON": nothing here changes any price. When it is ON, adaptive completion (arm B) uses it
to price the light-side maker completion. It is not a new controller.

Evidence: in 03:40Z on 2026-12-14 the UP completion sat at 0.78 through 29 HOLD_BETTER decisions while UP traded at or
below 0.86 (break-even 0.87, maker fee 0) for 16 s, and the window lost -0.065 (analysis/l5/btc5m/completion_eval).

For a stranded gap of U light-side shares, completing at px instead of holding changes expected settlement value by

    U * (q_light - px)        q_light = P(light side wins), from p_up (else the light mid)

because holding pays U only if the heavy side wins. Each candidate maker price px is scored as

    EV(px) = P_fill(px) * U * (q_light - px - adverse)

where:
* candidate prices run from the existing completion price (the discount) up to min(cap, light_ask - 1 tick), in ticks;
* cap = whole-inventory break-even, the highest px at which completing U keeps the settlement floor >= -budget;
* P_fill(px) = first-passage probability that the light side trades down to px within H = min(time remaining -
  cutoff, 30 s), for a random walk with the recent volatility sigma and drift (velocity; moving away lowers it);
* adverse = post-fill adverse selection (the existing JOIN/PASSIVE constants).

With q_light near the light mid, every maker price below the mid is +EV, so the choice is mostly between a cheaper
price that fills less often and the touch, which fills sooner. As time runs out or the light side moves away, the
touch wins. A TAKER completion at the light ask plus the verified fee (0.11 * p * (1 - p) per share, banker's rounding
to the cent, docs.polymarket.us/fees, app/web Tier 1, logged as fee_coefficient 0.11 on every lane submit since
2026-12-09) is scored in the trace as a COUNTERFACTUAL only. This module never places a taker order.

Pure function. No hidden state. No reward or rebate counted.
"""
from __future__ import annotations

import math
import os
from decimal import Decimal as D, InvalidOperation, ROUND_FLOOR, ROUND_HALF_EVEN

ENV = "L5_BTC5M_DYN_COMPLETION"
ZERO, ONE, TICK = D("0"), D("1"), D("0.01")
TAKER_FEE_THETA = D("0.11")          # verified 2026-12-14 (see module doc)
HORIZON_S = 30.0
CUTOFF_S = 15.0
ADVERSE_JOIN, ADVERSE_PASSIVE = D("0.025"), D("0.020")
SIGMA_DEFAULT = 0.004                # $/sqrt(s), light-mid volatility when the caller supplies none


def on(env=None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV) == "ON"


def _d(x):
    try:
        v = D(str(x))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return v if v.is_finite() else None


def _floor_cent(x):
    return (x / TICK).to_integral_value(rounding=ROUND_FLOOR) * TICK


def taker_fee(px, qty, theta=TAKER_FEE_THETA):
    """Venue taker fee in $ for qty at px: theta * qty * p * (1 - p), banker's rounding to the cent."""
    raw = D(str(theta)) * D(str(qty)) * D(str(px)) * (ONE - D(str(px)))
    return raw.quantize(TICK, rounding=ROUND_HALF_EVEN)


def be_cap(inv, light, U, budget=ZERO):
    """Highest px (cents, floor) at which buying U of `light` keeps min settlement payoff >= -budget."""
    heavy = "UP" if light == "DOWN" else "DOWN"
    tot = inv["UP"][1] + inv["DOWN"][1]
    q_after = min(inv[heavy][0], inv[light][0] + U)
    if U <= 0:
        return None
    return _floor_cent((q_after - tot + budget) / U)


def _phi(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def fill_prob(px, sbid, *, sigma=None, velocity=0.0, time_left_s=None):
    """P(the light side trades down to a maker BUY at px within H): first passage of a drifted random walk to a
    level delta = (light bid - px) + half a tick below the touch. sigma is the light mid's volatility in $/sqrt(s)
    (from the recorder book/tape over the last ~30 s; SIGMA_DEFAULT when not supplied); velocity is its drift in
    $/s (positive = moving away from our bid)."""
    sig = float(sigma) if sigma is not None and float(sigma) > 0 else SIGMA_DEFAULT
    H = HORIZON_S if time_left_s is None else max(0.0, min(HORIZON_S, float(time_left_s) - CUTOFF_S))
    if H <= 0:
        return 0.0
    delta = max(0.0, float(sbid - px)) + float(TICK) / 2
    mu = -float(velocity)                 # drift of the price toward (negative) or away from our level
    s = sig * math.sqrt(H)
    a = _phi((-delta - mu * H) / s)
    ex = -2.0 * mu * delta / (sig * sig)
    b = math.exp(min(50.0, ex)) * _phi((-delta + mu * H) / s)
    return max(0.0, min(1.0, a + b))


def price(*, inv, light, U, book, p_up=None, base_px=None, budget=ZERO, sigma=None, velocity=0.0,
          time_left_s=None):
    """(px or None, trace). inv = {"UP": (qty, cost), "DOWN": (qty, cost)}; book = UP {bid, ask}.
    px is a post-only maker BID strictly below the light ask; None means HOLD (no candidate has EV > 0)."""
    tr = {"on": True}
    b, a = _d((book or {}).get("bid")), _d((book or {}).get("ask"))
    U = _d(U)
    if b is None or a is None or not ZERO < b < a < ONE or U is None or U <= 0:
        tr["why"] = "STATE_UNREADABLE"
        return None, tr
    sbid, sask = (b, a) if light == "UP" else (ONE - a, ONE - b)
    p = _d(p_up)
    q_lt = (p if light == "UP" else ONE - p) if p is not None and ZERO < p < ONE else (sbid + sask) / 2
    cap = be_cap(inv, light, U, _d(budget) or ZERO)
    top = min(cap, _floor_cent(sask - TICK)) if cap is not None else None
    lo = _d(base_px)
    lo = top if lo is None or top is None else min(lo, top)
    tr.update(q_light=str(q_lt), be_cap=None if cap is None else str(cap), light_bid=str(sbid),
              light_ask=str(sask), velocity=round(float(velocity), 5), time_left_s=time_left_s)
    if top is None or top < TICK:
        tr["why"] = "NO_ADMISSIBLE"
        return None, tr
    cands = []
    px = lo
    while px <= top:
        pf = fill_prob(px, sbid, sigma=sigma, velocity=velocity, time_left_s=time_left_s)
        adv = ADVERSE_JOIN if px >= sbid else ADVERSE_PASSIVE
        ev = D(str(round(pf, 6))) * U * (q_lt - px - adv)
        cands.append((ev, px, pf))
        px += TICK
    best = max(cands, key=lambda c: (c[0], c[1]))
    tr["candidates"] = [{"price": str(c[1]), "p_fill": round(c[2], 4), "ev": str(c[0].quantize(D("0.0001")))}
                        for c in cands]
    fee = taker_fee(sask, U)
    tr["taker_counterfactual"] = {"price": str(sask), "fee": str(fee),
                                  "ev": str((U * (q_lt - sask) - fee).quantize(D("0.0001"))),
                                  "be_safe": bool(cap is not None and sask + fee / U <= cap),
                                  "placed": False}
    if best[0] <= 0:
        tr["why"] = "HOLD_EV"
        return None, tr
    tr.update(why="OK", price=str(best[1]), p_fill=round(best[2], 4), ev=str(best[0].quantize(D("0.0001"))))
    return best[1], tr
