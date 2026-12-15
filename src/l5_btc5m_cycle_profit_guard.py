"""Late-cycle profit guard for the BTC5m maker-hybrid CYCLE controller.
OFF unless L5_BTC5M_CYCLE_PROFIT_GUARD is the exact value "ON".

WHY. Once matched profit is locked (the window's worst-case settlement
payoff, every outstanding order included, is > 0), the CYCLE controller
starts a fresh two-sided initiating pair (MH_INIT). If only one leg of that
pair fills before the window ends, the locked profit is erased:

  * live, campaign c99: 1425z worst case +0.04 -> -0.07; 1430z +0.0375 ->
    -0.2575;
  * SIMULATED, e2e harness scenario (a), release arm ON: three pairs
    completed with the floor at +0.05, then a 4th cycle at t=200..255 s
    ended -0.21 if UP (analysis/l5/btc5m/e2e_acceptance/TRACES.md).

L5_BTC5M_EXTEND_PROFIT_GUARD (src/l5_btc5m_completion_priority.py) refuses
only same-side extends; an initiating pair from balanced inventory is not
an extend, so it is not covered there.

THE SWITCHES (all read only when the main switch is ON)

  L5_BTC5M_CYCLE_PROFIT_GUARD=ON          the guard; anything else: OFF.
  L5_BTC5M_CYCLE_PROFIT_GUARD_MODE        SINGLE_LEG | LATE | BOTH |
                                          ADAPTIVE (unset -> BOTH).
  L5_BTC5M_CYCLE_PROFIT_GUARD_RETAIN      decimal in [0, 1], unset -> 0.
  L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S      decimal seconds in [0, 300],
                                          unset -> 90.
  L5_BTC5M_CYCLE_PROFIT_GUARD_PCOMPLETE   ADAPTIVE only: JSON list of
                                          [min_remaining_s, p] (see below);
                                          unset -> DEFAULT_PCOMPLETE.

While LOCKED = min over outcomes of the worst-case payoff (fills, fees and
every outstanding order that stays regardless of the initiation, each
assumed filled where that hurts) is > 0, a NEW cycle-initiation set is
refused when
  (a) SINGLE_LEG: for any one of its legs, filling that leg ALONE (its
      sibling not filling) leaves a worst case < RETAIN x LOCKED; or
  (b) LATE: remaining window time < LATE_S.
  (c) ADAPTIVE: P x EDGE < (1 - P) x LOSS, where
        P    = P(the pair completes before the window ends | at least one
               of its legs fills), read from the PCOMPLETE table at the
               remaining window time (the p of the largest min_remaining_s
               <= remaining; 0 below the first row);
        EDGE = the pair's locked edge if both legs fill: sum(q) / 2 -
               sum(q x price + fee) (for equal legs q x (1 - pU - pD) -
               fees);
        LOSS = LOCKED - min over legs of the worst case if that leg fills
               ALONE (the floor the worse one-legged outcome gives up,
               current inventory and every staying order included).
      EDGE <= 0 refuses. The book enters through the leg prices (EDGE and
      LOSS); P depends on remaining time only. MODELED, not a fill.
MODE picks which test refuses; every test is always evaluated and
reported separately so the owner can compare them.

WHAT IT NEVER DOES. It only removes MH_INIT legs (both or none, as the
planner itself sends them) from the wanted set. Completions, completion
rungs, light-side orders, ladder-down adds (the extend guard's business)
and the opening are never touched. It cannot raise any cap, size or limit.
Any unreadable state or invalid setting refuses the initiation (fails
closed). Off, nothing is called: the planner's output is unchanged.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, Mapping, Optional, Sequence

D = Decimal
ZERO = D("0")
ONE = D("1")
SIDES = ("UP", "DOWN")

GUARD_ENV = "L5_BTC5M_CYCLE_PROFIT_GUARD"
MODE_ENV = "L5_BTC5M_CYCLE_PROFIT_GUARD_MODE"
RETAIN_ENV = "L5_BTC5M_CYCLE_PROFIT_GUARD_RETAIN"
LATE_ENV = "L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S"
PCOMPLETE_ENV = "L5_BTC5M_CYCLE_PROFIT_GUARD_PCOMPLETE"
ALL_ENVS = (GUARD_ENV, MODE_ENV, RETAIN_ENV, LATE_ENV, PCOMPLETE_ENV)
ON = "ON"

SINGLE_LEG, LATE, BOTH, ADAPTIVE = "SINGLE_LEG", "LATE", "BOTH", "ADAPTIVE"
MODES = (SINGLE_LEG, LATE, BOTH, ADAPTIVE)
DEFAULT_MODE = BOTH
DEFAULT_RETAIN = ZERO
DEFAULT_LATE_S = D("90")
MAX_LATE_S = D("300")

REFUSE_SINGLE = "CYCLE_PROFIT_GUARD:SINGLE_LEG_BELOW_LOCKED_FLOOR"
REFUSE_LATE = "CYCLE_PROFIT_GUARD:LATE_WINDOW"
REFUSE_ADAPTIVE = "CYCLE_PROFIT_GUARD:ADAPTIVE_EV_BELOW_ONE_LEG_LOSS"

#: ADAPTIVE default P(complete | >= 1 leg fills) by remaining window time:
#: [min_remaining_s, p]. SIMULATED estimate from recorded BTC5m book paths
#: (analysis/l5/btc5m/late_cycle_guard/pcomplete.py; REPORT.md section 7):
#: per bucket the LOWER of the two fill models, then made non-decreasing in
#: remaining time from below (p_b = min over buckets >= b). Two c99 windows
#: only; no fill-model parity with live: a starting point, not a measurement.
DEFAULT_PCOMPLETE = ((D("0"), D("0.33")), (D("60"), D("0.33")),
                     (D("90"), D("0.33")), (D("120"), D("0.67")),
                     (D("150"), D("0.91")))
REFUSE_CONFIG = "CYCLE_PROFIT_GUARD:CONFIG_UNREADABLE"
REFUSE_STATE = "CYCLE_PROFIT_GUARD:STATE_UNREADABLE"


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    return (os.environ if env is None else env).get(GUARD_ENV) == ON


def mode(env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Unset -> BOTH; one of MODES exactly; anything else None."""
    raw = (os.environ if env is None else env).get(MODE_ENV)
    if raw is None:
        return DEFAULT_MODE
    return raw if raw in MODES else None


def _bounded(raw: Optional[str], default: Decimal, lo: Decimal,
             hi: Decimal) -> Optional[Decimal]:
    if raw is None:
        return default
    try:
        v = D(raw)
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not v.is_finite() or v < lo or v > hi:
        return None
    return v


def retain(env: Optional[Mapping[str, str]] = None) -> Optional[Decimal]:
    return _bounded((os.environ if env is None else env).get(RETAIN_ENV),
                    DEFAULT_RETAIN, ZERO, ONE)


def late_s(env: Optional[Mapping[str, str]] = None) -> Optional[Decimal]:
    return _bounded((os.environ if env is None else env).get(LATE_ENV),
                    DEFAULT_LATE_S, ZERO, MAX_LATE_S)


def pcomplete(env: Optional[Mapping[str, str]] = None) -> Optional[tuple]:
    """The ADAPTIVE table: unset -> DEFAULT_PCOMPLETE; else a JSON list of
    1..20 [min_remaining_s, p] rows, min_remaining_s in [0, 300] strictly
    increasing, p in [0, 1]. Anything else None (fails closed)."""
    raw = (os.environ if env is None else env).get(PCOMPLETE_ENV)
    if raw is None:
        return DEFAULT_PCOMPLETE
    try:
        rows = json.loads(raw)
        if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
            return None
        out = []
        for r in rows:
            if not isinstance(r, list) or len(r) != 2 or any(
                    isinstance(x, bool) for x in r):
                return None
            lo = _bounded(str(r[0]), ZERO, ZERO, MAX_LATE_S)
            p = _bounded(str(r[1]), ZERO, ZERO, ONE)
            if lo is None or p is None or (out and lo <= out[-1][0]):
                return None
            out.append((lo, p))
        return tuple(out)
    except (ValueError, TypeError):
        return None


def p_complete(table: Sequence[Any], remaining_s: Decimal) -> Decimal:
    """The p of the largest min_remaining_s <= remaining_s; 0 below."""
    p = ZERO
    for lo, v in table:
        if remaining_s >= lo:
            p = v
    return p


def settings(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    out = {"mode": mode(env), "retain": retain(env), "late_s": late_s(env)}
    if out["mode"] == ADAPTIVE:
        out["pcomplete"] = pcomplete(env)
    return out


def _leg(r: Sequence[Any]):
    side, q, px, fee = r[0], D(str(r[1])), D(str(r[2])), D(str(r[3]))
    if side not in SIDES:
        raise ValueError("SIDE")
    for v in (q, px, fee):
        if not v.is_finite():
            raise ValueError("NUMBER")
    return side, q, px, fee


def worst_vector(qty: Mapping[str, Any], cost: Mapping[str, Any],
                 pending: Iterable[Any]) -> Dict[str, Decimal]:
    """Per outcome: filled inventory pays 1 on its outcome, all filled cost
    (fees included) is paid, and each outstanding order counts FILLED where
    that hurts and unfilled where it would help. MODELED, not a fill."""
    total = sum((D(str(cost[s])) for s in SIDES), ZERO)
    legs = [_leg(p) for p in pending]
    out: Dict[str, Decimal] = {}
    for o in SIDES:
        v = D(str(qty[o])) - total
        for side, q, px, fee in legs:
            if side != o:
                v -= q * px + fee
            else:
                gain = q - q * px - fee
                if gain < ZERO:
                    v += gain
        out[o] = v
    return out


def verdict(*, qty: Mapping[str, Any], cost: Mapping[str, Any],
            pending: Sequence[Any], legs: Sequence[Any],
            remaining_s: Any, cfg: Mapping[str, Any]) -> Dict[str, Any]:
    """The guard on one cycle-initiation set `legs` [(side, qty, price, fee)].

    `pending` is every outstanding order that stays whatever is decided
    about the initiation (fee included per order). Returns
    {"ok", "reason", "detail"}; detail carries both tests separately
    (`single_leg`, `late`, each with `would_refuse`)."""
    det: Dict[str, Any] = {"mode": cfg.get("mode"),
                           "retain": None if cfg.get("retain") is None
                           else str(cfg["retain"]),
                           "late_s": None if cfg.get("late_s") is None
                           else str(cfg["late_s"])}
    m, rt, ls = cfg.get("mode"), cfg.get("retain"), cfg.get("late_s")
    if m not in MODES or rt is None or ls is None or (
            m == ADAPTIVE and not cfg.get("pcomplete")):
        return {"ok": False, "reason": REFUSE_CONFIG, "detail": det}
    try:
        before = worst_vector(qty, cost, pending)
        locked = min(before.values())
        cand = [_leg(x) for x in legs]
        rem = None if remaining_s is None else D(str(remaining_s))
        if rem is not None and not rem.is_finite():
            raise ValueError("REMAINING")
    except Exception as exc:                                   # noqa: BLE001
        det["error"] = type(exc).__name__
        return {"ok": False, "reason": REFUSE_STATE, "detail": det}
    det["locked_worst"] = str(locked)
    det["payoff_before"] = {s: str(v) for s, v in before.items()}
    if not cand or locked <= ZERO:
        det["locked"] = False
        return {"ok": True, "reason": None, "detail": det}
    det["locked"] = True
    floor = rt * locked
    per_leg = []
    single_bad = False
    for side, q, px, fee in cand:
        filled = {o: before[o] + (q if o == side else ZERO) - q * px - fee
                  for o in SIDES}
        w = min(filled.values())
        bad = w < floor
        single_bad = single_bad or bad
        per_leg.append({"side": side, "qty": str(q), "price": str(px),
                        "worst_if_alone": str(w), "below_floor": bad})
    det["single_leg"] = {"floor": str(floor), "legs": per_leg,
                         "would_refuse": single_bad}
    late_bad = rem is None or rem < ls
    det["late"] = {"remaining_s": None if rem is None else str(rem),
                   "would_refuse": late_bad}
    if m == ADAPTIVE:
        #: (c) P x EDGE vs (1 - P) x LOSS of the worse one-legged outcome
        if rem is None:
            return {"ok": False, "reason": REFUSE_STATE, "detail": det}
        p = p_complete(cfg["pcomplete"], rem)
        edge = (sum((q for _s, q, _p, _f in cand), ZERO) / 2
                - sum((q * px + fee for _s, q, px, fee in cand), ZERO))
        loss = locked - min(D(x["worst_if_alone"]) for x in per_leg)
        bad = edge <= ZERO or p * edge < (ONE - p) * loss
        det["adaptive"] = {"p_complete": str(p), "edge": str(edge),
                           "one_leg_loss": str(loss),
                           "ev_complete": str(p * edge),
                           "ev_one_leg": str((ONE - p) * loss),
                           "would_refuse": bad}
        if bad:
            return {"ok": False, "reason": REFUSE_ADAPTIVE, "detail": det}
        return {"ok": True, "reason": None, "detail": det}
    if m in (SINGLE_LEG, BOTH) and single_bad:
        return {"ok": False, "reason": REFUSE_SINGLE, "detail": det}
    if m in (LATE, BOTH) and late_bad:
        return {"ok": False, "reason": (REFUSE_LATE if rem is not None
                                        else REFUSE_STATE), "detail": det}
    return {"ok": True, "reason": None, "detail": det}
