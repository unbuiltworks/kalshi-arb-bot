"""Inventory management and queue preservation for the PMUS sports
trading-first controller (29 Nov 2026; analysis/l5/sports/
INVENTORY_QUEUE_20261129.md).

PURE helpers and their flags. The controller (pmus_sports_two_sided) owns
every side effect and calls these from narrow, marked hooks ("INVENTORY/
QUEUE HOOK"). EVERY FLAG IS OFF BY DEFAULT and with all of them off the
controller is byte-identical to the tree before this module (flag-off
equivalence harness). No flag raises a limit, relaxes the 2c entry edge
against the conservative independent fair, or sends anything but a
post-only maker bid: each one either KEEPS an order that still passes every
test, WITHHOLDS an order, makes an order SMALLER, or changes the ORDER in
which this market's own orders are sent.

Ideas, re-implemented here (nothing is imported or copied):
  * Hummingbot pure market making, Apache-2.0: `order_refresh_tolerance_pct`
    (do not cancel/replace when the proposal moved less than a tolerance),
    hanging orders (keep the far side resting), `inventory_skew` (size and
    price the two sides by inventory), `filled_order_delay`.
  * hftbacktest, MIT: queue position is worth keeping (ProbQueueModel).

  PMUS_RN1_REFRESH_TOL_TICKS=n   QUOTE REFRESH TOLERANCE. A resting
      opening/extension bid whose target is still wanted and has moved by
      at most n ticks is kept instead of cancelled and re-placed. Deeper
      than its target: every price test the target passed holds a fortiori.
      Dearer than its target: kept only if AT ITS OWN PRICE it still has
      the full required edge against the current conservative fair, is not
      shallower than a bid may rest now (the pause depth included), passes
      the international guard, the pair cap and the per-market / campaign
      caps. A bid whose target is gone (no fair, weakening fair, a pause
      that withholds the side, any block) is cancelled exactly as today.
      Completions are untouched (PMUS_RN1_COMPLETE_KEEP_TICKS is theirs).
  PMUS_RN1_INV_EXT_PREMIUM_USD=x  INVENTORY SKEW, PRICE. An exposure-adding
      bid needs x more edge for every unpaired contract ALREADY in front of
      it on its side (held, plus the ladder levels ahead of it). The first
      clip of a flat or balanced book carries no premium -- unlike
      PMUS_RN1_TF_CONC_USD, which also counts the bid's own contracts and
      therefore taxes every opening (that is why it halved fills).
  PMUS_RN1_INV_LADDER=1          INVENTORY SKEW, OPPOSITE-SIDE LADDER. An
      OPENING ladder level behind a completion bid is more than the
      imbalance needs. It is kept only as a fresh opening in its own right:
      at a price the opening ladder of a flat book would use now, with the
      full edge counted as if the completion ahead of it had filled, and
      inside the campaign loss stop valued at the level's full cost.
  PMUS_RN1_INV_PAUSE_HEAVY=1     INVENTORY SKEW, PAUSE. While a jump or
      volatility pause is in force a market holding an unpaired leg does
      not add to that leg (pause-depth otherwise re-places a deeper
      same-side extension on every pass). The completion is untouched.
  PMUS_RN1_COMPLETION_FIRST=1    BUDGET PRIORITY. This market's completion
      is sent before its openings, and while a completion still has to be
      placed its openings/extensions wait for the next pass.
  PMUS_RN1_ADAPT_SIZE_EDGE_USD=x ADAPTIVE SIZE. An opening/extension is
      sent at the full clip only when its edge exceeds the required edge by
      x (and, with PMUS_RN1_ADAPT_SIZE_BEHIND_TICKS=n, rests no more than n
      ticks behind its touch); otherwise at one contract. Never above the
      clip.
  PMUS_RN1_COMPLETE_EXACT=1      A completion is sized to the imbalance
      (up to the phase clip), whatever a pause or a volatility shrink did
      to the opening size.
"""
from __future__ import annotations

import os
from decimal import Decimal as D
from typing import Any, Mapping, Optional

ZERO, ONE = D(0), D(1)


def _d(name: str, default: str = "0") -> D:
    try:
        v = D(str(os.getenv(name, default)).strip() or default)
        return v if v.is_finite() and v >= 0 else D(default)
    except Exception:                                     # noqa: BLE001
        return D(default)


def _i(name: str, default: str = "0") -> int:
    try:
        return max(0, int(str(os.getenv(name, default)).strip() or default))
    except Exception:                                     # noqa: BLE001
        return int(default)


def _b(name: str) -> bool:
    return os.getenv(name, "0").strip() == "1"


REFRESH_TOL_TICKS = _i("PMUS_RN1_REFRESH_TOL_TICKS")
INV_EXT_PREMIUM_USD = _d("PMUS_RN1_INV_EXT_PREMIUM_USD")
INV_LADDER = _b("PMUS_RN1_INV_LADDER")
INV_PAUSE_HEAVY = _b("PMUS_RN1_INV_PAUSE_HEAVY")
COMPLETION_FIRST = _b("PMUS_RN1_COMPLETION_FIRST")
ADAPT_SIZE_EDGE_USD = _d("PMUS_RN1_ADAPT_SIZE_EDGE_USD")
ADAPT_SIZE_BEHIND_TICKS = _i("PMUS_RN1_ADAPT_SIZE_BEHIND_TICKS")
COMPLETE_EXACT = _b("PMUS_RN1_COMPLETE_EXACT")


def any_on() -> bool:
    return bool(REFRESH_TOL_TICKS > 0 or INV_EXT_PREMIUM_USD > 0 or
                INV_LADDER or INV_PAUSE_HEAVY or COMPLETION_FIRST or
                ADAPT_SIZE_EDGE_USD > 0 or ADAPT_SIZE_BEHIND_TICKS > 0 or
                COMPLETE_EXACT)


def status() -> dict:
    """Heartbeat block (only when something is on)."""
    return {"refresh_tol_ticks": REFRESH_TOL_TICKS,
            "ext_premium_usd": str(INV_EXT_PREMIUM_USD),
            "inv_ladder": INV_LADDER, "inv_pause_heavy": INV_PAUSE_HEAVY,
            "completion_first": COMPLETION_FIRST,
            "adapt_size_edge_usd": str(ADAPT_SIZE_EDGE_USD),
            "adapt_size_behind_ticks": ADAPT_SIZE_BEHIND_TICKS,
            "complete_exact": COMPLETE_EXACT}


def refresh_direction(order_px: Any, target_px: Any, tick: Any,
                      tol_ticks: Optional[int] = None) -> Optional[str]:
    """How a resting bid sits against its target, if within the refresh
    tolerance: "same", "deeper" (resting below the target) or "dearer"
    (resting above it). None = outside the tolerance, or no tolerance."""
    n = REFRESH_TOL_TICKS if tol_ticks is None else int(tol_ticks)
    if n <= 0:
        return None
    try:
        o, t, k = D(str(order_px)), D(str(target_px)), D(str(tick))
    except Exception:                                     # noqa: BLE001
        return None
    if not (o.is_finite() and t.is_finite() and k.is_finite()) or k <= 0:
        return None
    gap = t - o
    if abs(gap) > n * k:
        return None
    return "same" if gap == 0 else "deeper" if gap > 0 else "dearer"


def ext_premium(pos_side: Any, pos_other: Any, qty_through: Any = 0,
                own_qty: Any = None, premium: Any = None) -> D:
    """Extra required edge for a bid that adds to unpaired inventory:
    premium x unpaired contracts ALREADY IN FRONT of it on its side =
    max(0, held on its side + contracts of the levels ahead of it - held
    on the other side). `qty_through` is the cumulative size up to and
    including this bid (what the trading-first test is given); `own_qty`
    this bid's own size (None = all of qty_through, i.e. a level-0 bid)."""
    p = INV_EXT_PREMIUM_USD if premium is None else D(str(premium))
    if p <= 0:
        return ZERO
    q = D(str(qty_through or 0))
    own = q if own_qty is None else D(str(own_qty))
    ahead = max(ZERO, q - own)
    held = D(str(pos_side or 0)) + ahead - D(str(pos_other or 0))
    return p * max(ZERO, held)


def fresh_ladder_floor(touch: Any, depth_ticks: int, levels: int,
                       step_ticks: int, tick: Any) -> D:
    """Lowest price the opening ladder of a FLAT book would use on a side
    now: its level 0 at touch - depth, then (levels - 1) steps below."""
    k = D(str(tick))
    return D(str(touch)) - k * (max(0, int(depth_ticks)) +
                                max(0, int(levels) - 1) *
                                max(1, int(step_ticks)))


def adapt_qty(qty: Any, edge: Any, required: Any, min_qty: Any = 1,
              ticks_behind: Any = None, edge_usd: Any = None,
              behind_ticks: Optional[int] = None) -> D:
    """Size of an opening/extension: `qty` (the clip the controller
    already chose) when edge - required >= ADAPT_SIZE_EDGE_USD and the bid
    is no more than ADAPT_SIZE_BEHIND_TICKS behind its touch (0 = not
    tested); otherwise one contract (never below the venue minimum, never
    above `qty`). Unreadable inputs return the SMALL size."""
    q = D(str(qty))
    small = min(q, max(ONE, D(str(min_qty))))
    e_min = ADAPT_SIZE_EDGE_USD if edge_usd is None else D(str(edge_usd))
    b_max = ADAPT_SIZE_BEHIND_TICKS if behind_ticks is None \
        else int(behind_ticks)
    if e_min <= 0 and b_max <= 0:
        return q
    try:
        extra = D(str(edge)) - D(str(required))
        if not extra.is_finite():
            return small
    except Exception:                                     # noqa: BLE001
        return small
    if e_min > 0 and extra < e_min:
        return small
    if b_max > 0:
        try:
            if ticks_behind is None or D(str(ticks_behind)) > b_max:
                return small
        except Exception:                                 # noqa: BLE001
            return small
    return q


def placement_order(targets: Any, matched: Any) -> tuple:
    """(indices in sending order, completion_unplaced). COMPLETION_FIRST:
    completions first (stable), and whether a completion target still has
    no resting order (then openings wait for the next pass)."""
    idx = list(range(len(targets)))
    if not COMPLETION_FIRST:
        return idx, False
    idx.sort(key=lambda i: 0 if targets[i][1].get("role") == "complete"
             else 1)
    unplaced = any(targets[i][1].get("role") == "complete" and
                   i not in matched for i in idx)
    return idx, unplaced


def heavy_side(pos: Mapping[str, Any]) -> Optional[str]:
    y, n = D(str(pos.get("YES") or 0)), D(str(pos.get("NO") or 0))
    return "YES" if y > n else "NO" if n > y else None
