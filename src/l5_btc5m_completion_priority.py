"""Completion priority, profit-lock extend guard and claim-saving reservation
pre-check for the BTC5m lane. EVERY PART IS OFF unless its switch is the
exact value "ON".

WHY (live window cpc-btc-updown-5m-2026-12-15-1425z, release e652c6f5).
At t=144 s the window held UP 1.5 / DOWN 2.0 for $1.57 (payoff +0.43 if
DOWN, -0.07 if UP) with nothing resting. Every completion the planner asked
for -- UP 0.50 at 0.23..0.74, each of which would have raised the worst case
from -0.07 to between +0.13 and +0.33 -- was refused
SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP. The shared hold was exactly
the window's own $1.57 (the previous window had settled and released at
t=40 s). The binding number was the CAP: under the standing envelope the
reservation cap is min(aggregate 2.00, daily room, campaign room, campaign
room - unsettled worst case), and after the previous window settled at
-0.3815 the campaign room was $1.6185. Room left: $0.0485.

The rooms are LOSS budgets; the reservation charges GROSS outlay. That is a
sound upper bound for an order that adds risk. For an order that can only
RAISE the worst-case settlement payoff it is the wrong charge: the order is
refused precisely when it is the one thing that reduces the loss the room
protects.

THE THREE SWITCHES

  L5_BTC5M_COMPLETION_BUDGET_PRIORITY=ON
      * an order that COMPLETES unmatched inventory (light side, within the
        unmatched gap counting our own working orders on that side, and that
        strictly raises the worst-case payoff of the whole market -- fills,
        fees and EVERY outstanding order) may use the envelope's GROSS
        aggregate cap (never above it, never above the shared ceiling)
        instead of the loss-derived cap, provided that, after it, this
        market's worst-case LOSS plus every other hold on the shared
        reservation (at gross) still fits the loss-derived cap;
      * every other order (open, extend, ladder) gets a LOWER cap: the gross
        cap less the headroom needed to complete existing unmatched
        inventory at the pair ceiling. It can only lower the cap.
  L5_BTC5M_EXTEND_PROFIT_GUARD=ON
      while profitable matched pairs are locked (matched qty x (1 - avg UP
      - avg DOWN, fees incl.) > 0), a SAME-SIDE EXTEND (an order on the side
      whose filled quantity is already strictly larger) that would LOWER the worst-case payoff below RETAIN x locked profit is
      refused (L5_BTC5M_EXTEND_PROFIT_GUARD_RETAIN, decimal in [0, 1],
      default 0; anything unreadable refuses every non-completion order).
  L5_BTC5M_RESV_PRECHECK_BEFORE_CLAIM=ON
      the shared-reservation room is checked (read-only, under the lock)
      BEFORE the single-use authorization claim, so a cap refusal no longer
      spends a claim. Without it the next step's identical intent hashes to
      the same client order id and is refused AUTHORIZATION_ALREADY_USED.
      `reserve` still re-checks under its own lock; this only refuses more.

WHAT IS NOT CHANGED. The reservation file, `reserve`'s cap check under the
lock, the gross ceiling, the envelope, the daily and campaign loss limits,
per-window loss and unmatched caps, holds released only by venue-confirmed
terminal state or settlement, exact-id cancel, freshness, single-use claims
and every fail-closed path. Settled-window holds release only through the
existing settlement path. Any unreadable state: no lift (priority) or
refusal (guard).
"""
from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

D = Decimal
ZERO = D("0")
ONE = D("1")
SIDES = ("UP", "DOWN")

PRIORITY_ENV = "L5_BTC5M_COMPLETION_BUDGET_PRIORITY"
GUARD_ENV = "L5_BTC5M_EXTEND_PROFIT_GUARD"
GUARD_RETAIN_ENV = "L5_BTC5M_EXTEND_PROFIT_GUARD_RETAIN"
PRECHECK_ENV = "L5_BTC5M_RESV_PRECHECK_BEFORE_CLAIM"
ON = "ON"
ALL_ENVS = (PRIORITY_ENV, GUARD_ENV, GUARD_RETAIN_ENV, PRECHECK_ENV)

#: the spring-discipline pair ceiling used to size completion headroom
PAIR_CEILING = D("0.96")

COMPLETION = "COMPLETION"
ADD = "ADD"

GUARD_REFUSAL = "PROFIT_GUARD:EXTEND_BELOW_LOCKED_FLOOR"
GUARD_UNREADABLE = "PROFIT_GUARD:STATE_UNREADABLE"
GUARD_RETAIN_UNREADABLE = "PROFIT_GUARD:RETAIN_UNREADABLE"

#: (side, qty, price, fee) -- the tuple `_profit_lock_state` uses
Leg = Tuple[str, Decimal, Decimal, Decimal]


def _flag(env: str) -> bool:
    return os.environ.get(env) == ON


def priority_on() -> bool:
    return _flag(PRIORITY_ENV)


def guard_on() -> bool:
    return _flag(GUARD_ENV)


def precheck_on() -> bool:
    return _flag(PRECHECK_ENV)


def any_on() -> bool:
    return priority_on() or guard_on() or precheck_on()


def guard_retain() -> Optional[Decimal]:
    """RETAIN fraction of locked matched profit the guard protects.
    Unset -> 0. Anything else must be a decimal in [0, 1]; otherwise None
    (the guard then refuses every non-completion order)."""
    raw = os.environ.get(GUARD_RETAIN_ENV)
    if raw is None:
        return ZERO
    try:
        v = D(raw)
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not v.is_finite() or v < ZERO or v > ONE:
        return None
    return v


def _legs(rows: Iterable[Any]) -> List[Leg]:
    out: List[Leg] = []
    for r in rows:
        side, q, px, fee = r[0], D(str(r[1])), D(str(r[2])), D(str(r[3]))
        if side not in SIDES:
            raise ValueError("SIDE")
        out.append((side, q, px, fee))
    return out


def worst_vector(qty: Mapping[str, Any], cost: Mapping[str, Any],
                 pending: Iterable[Any] = (),
                 extra: Iterable[Any] = ()) -> Dict[str, Decimal]:
    """Worst-case settlement payoff per outcome of the WHOLE market.

    Filled contracts pay 1 on their outcome; every fill's cost (fees
    included) is paid. Each outstanding order (and each candidate in
    `extra`) is assumed FILLED where that hurts -- an order on the losing
    side costs its notional and fee and pays nothing -- and unfilled where
    filling would help. MODELED, not a fill."""
    total = sum((D(str(cost[s])) for s in SIDES), ZERO)
    legs = _legs(pending) + _legs(extra)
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


def locked_matched_profit(qty: Mapping[str, Any],
                          cost: Mapping[str, Any]) -> Decimal:
    """Matched pairs x (1 - average all-in UP cost - average all-in DOWN
    cost). Zero when nothing is matched."""
    qu, qd = D(str(qty["UP"])), D(str(qty["DOWN"]))
    m = min(qu, qd)
    if m <= ZERO:
        return ZERO
    au, ad = D(str(cost["UP"])) / qu, D(str(cost["DOWN"])) / qd
    return m * (ONE - au - ad)


def classify(qty: Mapping[str, Any], cost: Mapping[str, Any],
             pending: Sequence[Any], cand: Sequence[Any]) -> Dict[str, Any]:
    """COMPLETION or ADD for a candidate set of legs, with the payoff
    vectors before and after (all outstanding orders included).

    COMPLETION needs ALL of: every leg on the one light side; the legs plus
    our own working orders on that side within the filled unmatched gap;
    and a strictly higher worst-case payoff when it fills than before
    (`worst_after`, the per-outcome worse of filled / unfilled, is then
    exactly `worst_before`: a completion can never lower the floor)."""
    cand_l = _legs(cand)
    pend_l = _legs(pending)
    before = worst_vector(qty, cost, pend_l)
    #: per outcome, the worse of "candidate fills" and "it does not"
    after = worst_vector(qty, cost, pend_l, cand_l)
    #: the candidate FULLY filled (outstanding orders still worst-cased).
    #: A payoff is linear in the filled fraction, so a completion whose
    #: full fill raises the floor never lowers it at any partial fill.
    filled = dict(before)
    for side, q, px, fee in cand_l:
        for o in SIDES:
            filled[o] += (q if o == side else ZERO) - q * px - fee
    wb, wa = min(before.values()), min(after.values())
    wf = min(filled.values())
    qu, qd = D(str(qty["UP"])), D(str(qty["DOWN"]))
    kind = ADD
    sides = {c[0] for c in cand_l}
    if cand_l and len(sides) == 1:
        s = next(iter(sides))
        gap = (qd - qu) if s == "UP" else (qu - qd)
        working = sum((p[1] for p in pend_l if p[0] == s), ZERO)
        add = sum((c[1] for c in cand_l), ZERO)
        if gap > ZERO and working + add <= gap and wf > wb:
            kind = COMPLETION
    return {"kind": kind, "worst_before": wb, "worst_after": wa,
            "worst_if_filled": wf, "payoff_if_filled": filled,
            "payoff_before": before, "payoff_after": after,
            "locked_profit": locked_matched_profit(qty, cost)}


def completion_headroom(qty: Mapping[str, Any], cost: Mapping[str, Any],
                        pending: Sequence[Any]) -> Decimal:
    """Gross dollars needed to complete the filled unmatched quantity not
    already covered by our working orders on the light side, at the pair
    ceiling: need x max(0, PAIR_CEILING - heavy side's average cost)."""
    qu, qd = D(str(qty["UP"])), D(str(qty["DOWN"]))
    if qu == qd:
        return ZERO
    heavy, light = ("UP", "DOWN") if qu > qd else ("DOWN", "UP")
    hq = D(str(qty[heavy]))
    working = sum((p[1] for p in _legs(pending) if p[0] == light), ZERO)
    need = abs(qu - qd) - working
    if need <= ZERO or hq <= ZERO:
        return ZERO
    avg = D(str(cost[heavy])) / hq
    return need * max(ZERO, PAIR_CEILING - avg)


def guard_verdict(qty: Mapping[str, Any], cost: Mapping[str, Any],
                  pending: Sequence[Any], cand: Sequence[Any],
                  retain: Optional[Decimal]) -> Dict[str, Any]:
    """The profit-lock extend guard on one candidate set."""
    c = classify(qty, cost, pending, cand)
    det = {"kind": c["kind"], "worst_before": str(c["worst_before"]),
           "worst_after": str(c["worst_after"]),
           "locked_profit": str(c["locked_profit"])}
    #: ONLY A SAME-SIDE EXTEND is guarded: every leg on the side whose
    #: FILLED quantity is already strictly the larger. A new pair's first
    #: leg from balanced inventory, and any light-side order, are not.
    sides = {x[0] for x in _legs(cand)}
    qu, qd = D(str(qty["UP"])), D(str(qty["DOWN"]))
    heavy = "UP" if qu > qd else ("DOWN" if qd > qu else None)
    det["extend"] = bool(heavy) and sides == {heavy}
    if c["kind"] == COMPLETION or c["locked_profit"] <= ZERO \
            or not det["extend"]:
        return {"ok": True, "reason": None, "detail": det}
    if retain is None:
        return {"ok": False, "reason": GUARD_RETAIN_UNREADABLE, "detail": det}
    floor = retain * c["locked_profit"]
    det["floor"] = str(floor)
    if c["worst_after"] < c["worst_before"] and c["worst_after"] < floor:
        return {"ok": False, "reason": GUARD_REFUSAL, "detail": det}
    return {"ok": True, "reason": None, "detail": det}


def priority_cap(*, kind: str, base_cap: Decimal, gross_cap: Decimal,
                 worst_after: Decimal, others_held: Optional[Decimal],
                 headroom: Decimal) -> Tuple[Decimal, str]:
    """The cap handed to `reserve` under completion priority.

    COMPLETION: the gross cap when the loss test passes, else base.
    ADD: min(base, gross - headroom). Never above gross_cap; an ADD's cap
    is never above base."""
    if kind == COMPLETION:
        if others_held is None:
            return base_cap, "NO_LIFT:RESERVATION_UNREADABLE"
        if gross_cap <= base_cap:
            return base_cap, "NO_LIFT:BASE_IS_GROSS"
        loss_after = max(ZERO, -worst_after)
        if others_held + loss_after <= base_cap:
            return gross_cap, "LIFTED"
        return base_cap, "NO_LIFT:LOSS_ROOM"
    if headroom > ZERO and gross_cap - headroom < base_cap:
        return gross_cap - headroom, "HEADROOM_RESERVED"
    return base_cap, "UNCHANGED"
