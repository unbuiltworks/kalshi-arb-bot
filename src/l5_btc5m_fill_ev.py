"""FILL-CONDITIONED ACQUISITION VALUE (owner #251, 2026-12-10). DEFAULT OFF.

Pure helpers used by two default-off flags of the dynamic accumulation step
(src/l5_btc5m_dynamic_accum.py):

  L5_BTC5M_DACC_MARGINAL_SIZING=ON   OPEN/EXTEND size = argmax of the
      marginal expected value of the whole-inventory settlement payoff
      vector, fill-conditioned, subject to the existing caps and a
      worst-case-floor constraint. It can only SHRINK or REFUSE the order
      the step would otherwise place (q_new <= q_baseline). Completion is
      never refused by it.
  L5_BTC5M_SELECTIVE_EXEC_EVAL=ON    logs, per side, PASSIVE maker (one
      tick behind the touch), COMPETITIVE maker (at the touch) and a TAKER
      counterfactual (never executed) with fill-conditioned EV. Logging
      only: orders are identical with the flag on and off.

Value model (analysis/l5/btc5m/econ2/ECON2.md, section 1-2):

    E[settle | fill]   = clip(p_side - DELTA[class], 0, 1)
    E[pnl | resting]   = P(fill) * (E[settle | fill] - price - fee)

p_side is a probability estimate (the settlement filter or the mid);
DELTA is the measured adverse-selection shortfall of OUR fills of that class
(mid at insert minus realised settlement, conditioned on being filled).
P(fill) comes from src/l5_btc5m_fill_prob.py. Every expected value here is
MODELED, never realised; nothing here places or cancels an order.

Because the per-contract fill-conditioned EV does not depend on size (maker
fee 0, no price impact for a resting join), the marginal-EV argmax is
bang-bang: the full baseline size when EV > 0, else 0, then cut by the
worst-case floor. That is the honest consequence of a linear payoff, not a
simplification.
"""
from __future__ import annotations

import math
import os
from decimal import Decimal
from typing import Any, Dict, Mapping, Optional

from src import l5_btc5m_fill_prob as FP

MARGINAL_ENV = "L5_BTC5M_DACC_MARGINAL_SIZING"
SELECTIVE_ENV = "L5_BTC5M_SELECTIVE_EXEC_EVAL"

#: fill-conditioned adverse-selection shortfall, E[mid_side(insert) - win |
#: fill], from ECON2.md section 2 (202 maker fills, 2 campaigns, 31
#: windows). COMPETITIVE +0.021 [-0.019, +0.075]; PASSIVE -0.007 [-0.140,
#: +0.102] shrunk to the pooled +0.016 with prior weight 20 fills -> +0.001.
#: Neither is distinguishable from 0: a weak prior, not a validated model.
#: TAKER is our own decision to cross: no queue-side selection is assumed
#: (0), which flatters the counterfactual.
DELTA: Dict[str, float] = {"COMPETITIVE": 0.021, "PASSIVE": 0.001,
                           "UNKNOWN": 0.021, "TAKER": 0.0}
TAKER_THETA = 0.095
TAKER_THETA_EXEC_FLOOR = 0.11
TICK = 0.01


def flag(name: str, env: Optional[Mapping[str, str]] = None) -> str:
    """OFF (unset/empty), ON (exactly "ON"), else INVALID (fail closed)."""
    e = os.environ if env is None else env
    raw = e.get(name)
    if raw is None or raw.strip() == "":
        return "OFF"
    return "ON" if raw == "ON" else "INVALID"


def _f(x: Any) -> Optional[float]:
    try:
        if x is None or isinstance(x, bool):
            return None
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def taker_fee(price: float, theta: float = TAKER_THETA) -> float:
    """Per-contract taker fee theta * p * (1 - p) at the execution price."""
    return theta * price * (1.0 - price)


def fill_value(*, p_side: Any, cls: str) -> Optional[float]:
    """E[settlement payout per contract | filled]."""
    p = _f(p_side)
    if p is None or not (0.0 <= p <= 1.0):
        return None
    return min(1.0, max(0.0, p - DELTA.get(cls, DELTA["UNKNOWN"])))


def order_ev(*, p_side: Any, price: Any, p_fill: Any, cls: str,
             fee: float = 0.0) -> Optional[Dict[str, float]]:
    """Fill-conditioned EV of one resting BUY, per contract."""
    v, px, pf = fill_value(p_side=p_side, cls=cls), _f(price), _f(p_fill)
    if v is None or px is None or pf is None or not (0 <= pf <= 1):
        return None
    cond = v - px - fee
    return {"p_fill": pf, "value_if_filled": v, "ev_if_filled_per_ct": cond,
            "ev_usd_per_ct": pf * cond}


def selective_alternatives(*, p_side: Any, own_bid: Any, own_ask: Any,
                           time_left_s: Any = None, queue_ahead: Any = None,
                           tick: float = TICK) -> Optional[Dict[str, Any]]:
    """PASSIVE (own bid - 1 tick), COMPETITIVE (own bid) and TAKER (own ask,
    counterfactual) with fill-conditioned EV per contract. `chosen` is the
    highest positive EV, the taker judged at the executor's 0.11 floor;
    NONE when none is positive. MODELED; never executed here."""
    p, b, a = _f(p_side), _f(own_bid), _f(own_ask)
    if p is None or b is None or a is None or not (0 < b < a < 1):
        return None
    spread = round((a - b) / tick)
    alts = []
    for name, px, tb in (("MAKER_PASSIVE", round(b - tick, 4), 1),
                         ("MAKER_COMPETITIVE", b, 0)):
        if px <= 0:
            continue
        cls = FP.classify(tb)
        pf = FP.p_fill(ticks_behind=tb, queue_ahead=queue_ahead,
                       spread_ticks=spread, time_left_s=time_left_s)
        e = order_ev(p_side=p, price=px, p_fill=pf, cls=cls)
        alts.append({"action": name, "price": px, "class": cls,
                     "p_fill": round(pf, 4),
                     "ev_if_filled_per_ct": round(e["ev_if_filled_per_ct"], 5),
                     "ev_per_ct": round(e["ev_usd_per_ct"], 5)})
    f95, f11 = taker_fee(a), taker_fee(a, TAKER_THETA_EXEC_FLOOR)
    alts.append({"action": "TAKER", "price": a, "class": "TAKER",
                 "p_fill": 1.0, "fee_per_ct": round(f95, 5),
                 "fee_per_ct_exec_floor_0_11": round(f11, 5),
                 "ev_per_ct_theta_0_095": round(p - a - f95, 5),
                 "ev_per_ct": round(p - a - f11, 5), "executable": False})
    best = max(alts, key=lambda r: r["ev_per_ct"])
    chosen = best["action"] if best["ev_per_ct"] > 0 else "NONE"
    return {"label": "MODELED fill-conditioned alternatives; TAKER is a "
                     "counterfactual only", "p_side": p, "alternatives": alts,
            "chosen": chosen, "ev_chosen": best["ev_per_ct"] if chosen != "NONE"
            else 0.0}


def marginal_size(*, held: Mapping[str, Any], spend: Any, side: str,
                  price: Any, q_base: Any, p_side: Any, p_fill: Any, cls: str,
                  fee: Any, loss_cap: Any, min_qty: Any,
                  p_side_mid: Any = None) -> Dict[str, Any]:
    """Size an OPEN/EXTEND add from the change in the whole-inventory
    settlement payoff vector. `held` = filled qty per side, `spend` = filled
    cost + every outstanding commitment + fees (resting orders are cost and
    never payout, as in the step's worst case). Returns {"q": Decimal (0 =
    refuse), "why": ..., trace}. q <= q_base always."""
    D = Decimal
    try:
        qb, px, fe = D(str(q_base)), D(str(price)), D(str(fee))
        sp, cap, mq = D(str(spend)), D(str(loss_cap)), D(str(min_qty))
        hu, hd = D(str(held["UP"])), D(str(held["DOWN"]))
    except Exception:                                         # noqa: BLE001
        return {"q": D("0"), "why": "DACC_MARGINAL_INPUT_INVALID"}
    other = "DOWN" if side == "UP" else "UP"
    h = {"UP": hu, "DOWN": hd}
    v = fill_value(p_side=p_side, cls=cls)
    pf = _f(p_fill)
    tr: Dict[str, Any] = {"q_base": qb, "p_side": _f(p_side), "class": cls,
                          "p_fill": pf, "delta": DELTA.get(cls)}
    if v is None or pf is None:
        return dict(tr, q=D("0"), why="DACC_MARGINAL_P_UNAVAILABLE")
    vd = D(repr(v))
    per_ct = vd - px - fe                    # fill-conditioned, per contract
    tr["ev_if_filled_per_ct"] = per_ct
    tr["ev_per_ct_resting"] = D(repr(pf)) * per_ct
    vm = fill_value(p_side=p_side_mid, cls=cls)
    if vm is not None:
        tr["ev_if_filled_per_ct_under_mid"] = D(repr(vm)) - px - fe

    def vec(q):
        return {s: h[s] + (q if s == side else D("0")) - sp - (px + fe) * q
                for s in ("UP", "DOWN")}

    def ev(q):
        pv = vec(q)
        return vd * pv[side] + (1 - vd) * pv[other]
    tr["payoff_before"] = vec(D("0"))
    if per_ct <= 0:
        return dict(tr, q=D("0"), why="DACC_MARGINAL_EV_NOT_POSITIVE")
    # bang-bang argmax (linear EV), then the worst-case floor: the largest
    # q <= q_base on the min_qty grid whose post-fill worst case >= -cap
    q = qb
    if mq > 0:
        q = (q / mq).to_integral_value(rounding="ROUND_FLOOR") * mq
    while q >= mq and q > 0 and -min(vec(q).values()) > cap:
        q -= mq
    if q < mq or q <= 0:
        return dict(tr, q=D("0"), why="DACC_MARGINAL_FLOOR")
    tr.update(payoff_if_fill=vec(q), ev_marginal_usd=ev(q) - ev(D("0")))
    return dict(tr, q=q, why=None)


def payoff_ledger(*, held: Mapping[str, Any], filled_cost: Any,
                  committed: Any, fees: Any) -> Dict[str, Any]:
    """Shared settlement payoff vector (HYBRID_CYCLE trace). Payout counts
    FILLED inventory only; resting/queued orders and their fees are cost.
    Strings out (trace-safe)."""
    up, dn = Decimal(str(held.get("UP", 0))), Decimal(str(held.get("DOWN", 0)))
    cost = Decimal(str(filled_cost)) + Decimal(str(committed)) \
        + Decimal(str(fees))
    vec = {"UP": up - cost, "DOWN": dn - cost}
    return {"held": {"UP": str(up), "DOWN": str(dn)},
            "matched": str(min(up, dn)), "filled_cost_usd": str(filled_cost),
            "resting_cost_usd": str(committed), "fees_usd": str(fees),
            "payoff": {k: str(v) for k, v in vec.items()},
            "worst_usd": str(min(vec.values())),
            "label": "payoff vector of FILLED inventory; resting = cost"}
