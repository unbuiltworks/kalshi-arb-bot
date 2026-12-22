"""FINISHED-WINDOW WORST CASE (L5_BTC5M_FINISHED_WINDOW_WORST_CASE, default OFF).

THE DEFECT (campaign 2026-12-22 04:15Z). After a window closes, its fills stay
in the shared reservation at gross cost until the venue settles it, 100-190 s
into the next window. The campaign loss check adds those holds at GROSS to the
next opening's worst-case loss, so a finished matched pair that cannot lose
anything used about $0.50-0.95 of the $0.70 loss room, and every opening was
refused (CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM) until settlement.

THE RULE. With the switch exactly "ON", a finished window's holds are charged
in the LOSS checks at the window's fee-inclusive worst-case settlement loss,
never below zero, and ONLY while a complete, independent venue proof stands:
  * the window has closed and our ledger holds no working or uncertain order;
  * the venue's own record of EVERY order was read by id: same id and market,
    terminal, nothing left working, filled quantity equal to our row, average
    price equal to our booked cost, commission stated and not negative;
  * those quantities, summed per side, equal our holdings;
  * the venue lists no open order in the market;
  * the venue's position row equals both legs, or was verified at close, or
    there is no row because the legs are equal (the venue nets them away).
Anything missing, unreadable, stale or changed: no proof, and the window is
charged at gross exactly as before.

WHAT IT DOES NOT CHANGE. The $0.70 halt, the gross caps, the exposure, side,
account and daily limits, and what the reservation HOLDS (gross, until the
venue settles). A locked gain is never credited. `pending_worst_case_usd` still
comes off the room as well, so a residual loss is charged twice: conservative.

Pure functions; the caller does the reads. `prove` never raises.
"""
from __future__ import annotations

import os
from decimal import Decimal
from typing import Any, Callable, Dict, Mapping, Optional

from src.l5_matched_verification import _dec, _first, venue_state_terminal

ENV = "L5_BTC5M_FINISHED_WINDOW_WORST_CASE"
#: how long one proof stands. Terminal orders in a closed market cannot change,
#: so this only bounds how long a reading is relied on without another one.
MAX_AGE_S = 300.0
ZERO = Decimal(0)
#: per share, as the executor's own fill-price tolerance
PX_TOL = Decimal("0.0001")
_ROW_KEYS = ("market", "venue_order_id", "side", "state", "qty", "price",
             "filled_qty", "filled_cost", "venue_fees", "post_only")


def on(env: Optional[Mapping[str, str]] = None) -> bool:
    return (os.environ if env is None else env).get(ENV) == "ON"


def fingerprint(rows: Mapping[str, Mapping[str, Any]]) -> tuple:
    """Every ledger fact the proof rests on; any change voids it."""
    return tuple(sorted((str(k),) + tuple(str(r.get(f)) for f in _ROW_KEYS)
                        for k, r in rows.items()))


def prove(*, market: str, closed: bool, rows: Mapping[str, Mapping[str, Any]],
          legs: Mapping[str, Mapping[str, Any]], open_states: Any,
          read_order: Callable[[str], Any], open_order_rows: Any,
          position_rows: Any, close_verified: bool,
          own_avg: Callable[[Any, Any], Optional[Decimal]],
          order_fee: Callable[[Mapping[str, Any], Decimal], Decimal],
          at: float) -> Dict[str, Any]:
    """The proof for one finished market, or why there is none.

    `rows`: OUR ledger rows by client id. `order_fee(row, filled)`: the fee the
    reservation books on a filled row (never below the crossing formula)."""
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason, market=market)

    try:
        if closed is not True:
            return no("WINDOW_NOT_CLOSED")
        if not rows:
            return no("NO_ORDER_RECORDS")
        up, dn = _dec(legs["UP"]["qty"]), _dec(legs["DOWN"]["qty"])
        if up is None or dn is None or up < 0 or dn < 0 or up + dn == 0:
            return no("LEGS_UNREADABLE")
        for name, got in (("OPEN_ORDERS", open_order_rows),
                          ("POSITIONS", position_rows)):
            if not isinstance(got, (list, tuple)) or any(
                    not isinstance(r, Mapping) for r in got):
                return no(name + "_UNREADABLE")
        for r in open_order_rows:
            m = _first(r, ("marketSlug", "market_slug", "market", "slug"))
            if m is None:
                return no("OPEN_ORDER_MARKET_UNREADABLE")
            if str(m) == market:
                return no("OPEN_ORDER_IN_MARKET")
        held = []
        for r in position_rows:
            m = _first(r, ("marketSlug", "market_slug", "market", "slug"))
            if m is None:
                return no("POSITION_MARKET_UNREADABLE")
            if str(m) == market:
                held.append(r)
        if len(held) == 1:
            if (_dec(held[0].get("qtyBoughtDecimal")) != up
                    or _dec(held[0].get("qtySoldDecimal")) != dn):
                return no("POSITION_DISAGREES")
            source = "VENUE_POSITION_ROW"
        elif held:
            return no("SEVERAL_POSITION_ROWS")
        elif close_verified is True:
            source = "VENUE_POSITION_ROW_AT_CLOSE"
        elif up == dn:
            source = "MATCHED_NO_ROW"
        else:
            return no("RESIDUAL_WITHOUT_POSITION_ROW")

        sums = {"UP": ZERO, "DOWN": ZERO}
        gross: Dict[str, Decimal] = {}
        for coid, r in rows.items():
            if str(r.get("market")) != market:
                return no("FOREIGN_ROW")
            if r.get("state") in open_states:
                return no("ORDER_STILL_OPEN_IN_LEDGER")
            side, filled = str(r.get("side")), _dec(r.get("filled_qty"))
            if side not in sums or filled is None or filled < 0:
                return no("ORDER_ROW_UNREADABLE")
            vid = r.get("venue_order_id")
            if not vid:
                #: refused by the venue before it had an id: nothing filled
                if str(r.get("state")) == "CANCELLED" and filled == 0:
                    continue
                return no("ORDER_ID_UNKNOWN")
            got = read_order(str(vid))
            if not isinstance(got, Mapping) or not got:
                return no("ORDER_RECORD_UNREADABLE")
            rid = _first(got, ("id", "orderId", "order_id"))
            rm = _first(got, ("marketSlug", "market_slug", "market"))
            if (rid is not None and str(rid) != str(vid)) or (
                    rm is not None and str(rm) != market):
                return no("ORDER_RECORD_FOREIGN")
            leaves = got.get("leavesQuantity")
            if not venue_state_terminal(got.get("state")) or (
                    leaves is not None and _dec(leaves) != 0):
                return no("ORDER_NOT_TERMINAL")
            cum = _dec(_first(got, ("cumQuantity", "cum_quantity",
                                    "filledQuantity")))
            if cum is None or cum != filled:
                return no("ORDER_FILL_DISAGREES")
            if cum == 0:
                continue
            avg = own_avg(side, got.get("avgPx"))
            cost = _dec(r.get("filled_cost"))
            if avg is None or cost is None or cost <= 0:
                return no("ORDER_COST_UNREADABLE")
            if abs(cum * avg - cost) > cum * PX_TOL:
                return no("ORDER_COST_DISAGREES")
            fee = _dec(got.get("commissionNotionalTotalCollected"))
            if fee is None or fee < 0:
                return no("ORDER_FEE_UNREADABLE")
            sums[side] += cum
            gross[str(coid)] = max(cost, cum * avg) + max(
                fee, order_fee(r, cum))
        if sums["UP"] != up or sums["DOWN"] != dn:
            return no("FILLS_DO_NOT_EQUAL_LEGS")
        total = sum(gross.values(), ZERO)
        return {"ok": True, "reason": None, "market": market, "at": float(at),
                "holdings_source": source, "gross_usd": total,
                "worst_loss_usd": max(ZERO, total - min(up, dn)),
                "holds": gross, "fingerprint": fingerprint(rows)}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return no("PROOF_READ_FAILED:%s" % type(exc).__name__)


def stands(rec: Any, rows: Mapping[str, Mapping[str, Any]],
           now: float) -> bool:
    """Is a stored proof still good for the ledger as it is now?"""
    try:
        return (rec["ok"] is True and 0 <= now - rec["at"] <= MAX_AGE_S
                and rec["fingerprint"] == fingerprint(rows))
    except (TypeError, KeyError):
        return False
