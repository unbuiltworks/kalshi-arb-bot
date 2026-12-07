"""L5 HYBRID ACT: a flag-gated, narrowly scoped ACT path for the hybrid
engine (src/l5_hybrid_shadow.evaluate). Default OFF.

PMUS_L5_HYBRID_ACT = comma list of scopes (empty / unset = pure shadow,
nothing here is consulted and the pair engine behaves byte-identically):

  hold            when the hybrid chooses HOLD and the pair engine is about
                  to place a completion / recovery order that the hybrid
                  scores strictly worse than HOLD, that ONE order is
                  suppressed (logged kind=suppress). Cancels never pass
                  through here; nothing is suppressed while a halt, latch,
                  shutdown or lock is in force (those paths own the order).
  maker_complete  for an existing lone leg, ONE post-only order on the
                  deficit side at price <= the maker max completion price
                  and qty <= gap, sent through Engine.place stage
                  two_sided_complete (every existing gate applies). It can
                  only shrink the inventory gap (asserted).
  taker_complete  ONE marketable order on the deficit side at limit =
                  max_completion_price (taker), qty <= gap, <= the exit
                  taker caps and per-order notional <= PMUS_L5_HYBRID_
                  TAKER_MAX_USD (default 0.10); only when the settlement
                  floor after the GROSS taker fee (full fill of THIS qty at
                  the limit) is >= 0. Sent through the recovery taker stage
                  (two_sided_exit, post_only=False): the recovery taker
                  permission (PMUS_TWO_SIDED_RECOVERY_TAKER=1) must also be
                  on, otherwise it refuses and logs.

GROW_* and SELL never act: `plan` raises if asked to act on them and the
only order kinds it can return are the three above.

This module is PURE (no venue / order imports). The engine hook
(Engine._hybrid_act / Engine._hybrid_act_hold) does the I/O.
"""
from __future__ import annotations

import os
from decimal import Decimal as D, ROUND_FLOOR
from typing import Any, Dict, FrozenSet, Mapping, Optional

from src import pmus_l5_payoff as PO

KIND = "L5_HYBRID_ACT"
ENV = "PMUS_L5_HYBRID_ACT"
SCOPES = frozenset({"hold", "maker_complete", "taker_complete"})
#: alternatives that may NEVER act, whatever the flag says
NEVER_ACT = frozenset({"GROW_LOCKED", "GROW_ASYMMETRIC", "SELL",
                       "OPEN_PAIR", "ENTER_YES", "ENTER_NO"})
ZERO = D(0)


def scopes(env: Mapping[str, str] = os.environ) -> FrozenSet[str]:
    """Valid scopes named in PMUS_L5_HYBRID_ACT (unknown names ignored)."""
    raw = str(env.get(ENV, "") or "")
    return frozenset(s.strip().lower() for s in raw.split(",")
                     if s.strip().lower() in SCOPES)


def unknown_scopes(env: Mapping[str, str] = os.environ) -> list:
    raw = str(env.get(ENV, "") or "")
    return sorted(s.strip() for s in raw.split(",")
                  if s.strip() and s.strip().lower() not in SCOPES)


def config(env: Mapping[str, str] = os.environ) -> Dict[str, D]:
    def g(k, dflt):
        try:
            return D(str(env.get(k) or dflt))
        except Exception:                                 # noqa: BLE001
            return D(dflt)
    return {"taker_max_usd": g("PMUS_L5_HYBRID_TAKER_MAX_USD", "0.10"),
            "min_interval_s": g("PMUS_L5_HYBRID_ACT_MIN_INTERVAL_S", "10")}


class RateLimit:
    """At most one act decision per market per `gap_s`."""

    def __init__(self, gap_s: Any = 10):
        self.gap = float(gap_s)
        self._t: Dict[str, float] = {}
        self.limited = 0

    def allow(self, key: str, now: float) -> bool:
        t = self._t.get(key)
        if t is not None and now - t < self.gap:
            self.limited += 1
            return False
        self._t[key] = now
        return True


def _alt(rec: Mapping[str, Any], name: str) -> Optional[Mapping[str, Any]]:
    return next((a for a in rec.get("alternatives") or ()
                 if a.get("alternative") == name), None)


def _score(a: Optional[Mapping[str, Any]]) -> Optional[D]:
    if a is None:
        return None
    return a["score"] if a.get("score") is not None else a.get("floor_full")


def floor_after_buy(pos: Mapping[str, Any], cost: Mapping[str, Any],
                    side: str, px: D, qty: D, taker: bool,
                    theta: Any = "0.0695", fees: Any = 0) -> D:
    """Settlement floor if THIS buy fills in full (gross taker fee)."""
    fee = PO._gross_taker_fee([(D(str(px)), D(str(qty)))], theta) \
        if taker else ZERO
    p2, c2 = PO.after_buy(pos, cost, side, px, qty, fee)
    return PO.state(p2, c2, fees)["worst"]


def gap_after_buy(pos: Mapping[str, Any], side: str, qty: D) -> D:
    p2 = {s: D(str(pos.get(s) or 0)) for s in PO.SIDES}
    p2[side] += qty
    return abs(p2["YES"] - p2["NO"])


def hold_verdict(rec: Mapping[str, Any], post_only: bool) -> Dict[str, Any]:
    """Would the hybrid suppress an engine completion of this kind? The
    engine's order is scored as the hybrid's matching alternative
    (post-only -> MAKER_COMPLETE, marketable -> TAKER_COMPLETE). Suppress
    only when the hybrid CHOSE HOLD and HOLD scores strictly better. A
    missing alternative (not computable / not admissible) never suppresses."""
    alt_name = "MAKER_COMPLETE" if post_only else "TAKER_COMPLETE"
    h, e = _alt(rec, "HOLD"), _alt(rec, alt_name)
    hs, es = _score(h), _score(e)
    # a HOLD caused by a missing input is not an economic verdict: it
    # never suppresses the engine (missing data fails toward the engine)
    sup = (rec.get("chosen") == "HOLD" and hs is not None and
           es is not None and hs > es and
           rec.get("hold_kind") != "missing_input" and
           not rec.get("missing_inputs_market"))
    return {"suppress": bool(sup), "engine_alternative": alt_name,
            "hold_score": hs, "engine_alt_score": es,
            "chosen": rec.get("chosen")}


def plan(rec: Mapping[str, Any], pos: Mapping[str, Any],
         cost: Mapping[str, Any], active: FrozenSet[str], *,
         taker_permitted: bool, taker_caps: Mapping[str, Any] = (),
         taker_max_usd: Any = "0.10", maker_max_px: Any = None,
         min_qty: Any = "1", theta: Any = "0.0695",
         fees: Any = 0) -> Dict[str, Any]:
    """The ONE order the hybrid would send for a lone leg, or a refusal.
    Returns {"act": None|"maker_complete"|"taker_complete", "why",
    "side", "px", "qty", "post_only", ...}. Pure."""
    chosen = rec.get("chosen")
    out: Dict[str, Any] = {"act": None, "chosen": chosen, "why": None}
    if chosen in NEVER_ACT:
        out["why"] = "never_acts:%s" % chosen
        return out
    side, gap = rec.get("deficit_side"), D(str(rec.get("gap") or 0))
    if side is None or gap <= 0:
        out["why"] = "no_deficit"
        return out
    mq = D(str(min_qty))
    a = _alt(rec, chosen)
    if chosen == "MAKER_COMPLETE":
        if "maker_complete" not in active:
            out["why"] = "scope_off:maker_complete"
            return out
        px = D(str(a["price"]))
        if maker_max_px is None or px > D(str(maker_max_px)) or px <= 0:
            out["why"] = "maker_px_above_max:%s>%s" % (px, maker_max_px)
            return out
        qty = min(gap, D(str(a["qty"])))
        qty = qty.to_integral_value(rounding=ROUND_FLOOR)
        if qty < mq:
            out["why"] = "qty_below_min"
            return out
        out.update(act="maker_complete", side=side, px=px, qty=qty,
                   post_only=True, stage="two_sided_complete")
    elif chosen == "TAKER_COMPLETE":
        if "taker_complete" not in active:
            out["why"] = "scope_off:taker_complete"
            return out
        if not taker_permitted:
            out["why"] = "taker_not_permitted:recovery_taker_off"
            return out
        lim = rec.get("max_completion_price_taker")
        if lim is None:
            out["why"] = "no_max_completion_price"
            return out
        lim = D(str(lim))
        qty = gap
        for k, v in dict(taker_caps or {}).items():
            if v is not None and D(str(v)) > 0:
                qty = min(qty, D(str(v)))
        cap_usd = D(str(taker_max_usd))
        if cap_usd <= 0:
            out["why"] = "taker_max_usd_zero"
            return out
        qty = min(qty, (cap_usd / lim))
        qty = qty.to_integral_value(rounding=ROUND_FLOOR)
        if qty < mq:
            out["why"] = "qty_below_min_after_caps"
            out["qty_capped"] = qty
            return out
        fl = floor_after_buy(pos, cost, side, lim, qty, True, theta, fees)
        out["floor_after_gross_fee"] = fl
        if fl < 0:
            out["why"] = "floor_after_taker_fee_negative:%s" % fl
            return out
        out.update(act="taker_complete", side=side, px=lim, qty=qty,
                   post_only=False, stage="two_sided_exit",
                   notional_usd=lim * qty)
    else:
        out["why"] = "chosen_not_actable:%s" % chosen
        return out
    # invariant: a completion only ever shrinks (or keeps) the gap
    ga = gap_after_buy(pos, out["side"], out["qty"])
    assert out["qty"] <= gap and ga <= gap, (out, gap, ga)
    assert out["act"] in ("maker_complete", "taker_complete")
    out["gap_before"], out["gap_after_full_fill"] = gap, ga
    return out
