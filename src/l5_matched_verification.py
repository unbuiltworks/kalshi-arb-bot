"""A matched position the venue shows no row for, proved from order records.

THE DEFECT. The venue nets the two outcome tokens of a market into one
position, so a fully MATCHED pair (UP qty == DOWN qty) has no position row
at all. Close-time verification compared our legs against that row and,
finding none while our legs were non-zero, refused -- so every matched
window was unverifiable and the next window sat out
(CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE; observed 0330z and 0350z on
2026-12-04 after the matched 0325z 0.16/0.16 and 0345z 0.32/0.32).

THE EVIDENCE THAT REPLACES THE ROW. A no-row state is accepted only when
ALL of these hold, and anything else refuses:
  * our ledger legs are equal (net zero) -- a residual must show a row;
  * every order our ledger holds for the market has a venue order id, and
    the venue's own record for it was read, names that same id (and the
    market, where it says), is in a terminal state (FILLED, CANCELED,
    REJECTED, EXPIRED), and states a readable filled quantity;
  * those venue filled quantities, summed per side, equal our legs exactly;
  * the venue lists no open order in the market -- ours or anyone's.
The order ids and fill quantities are stored with the verdict, and a later
use re-reads the venue and must get the same set back.

OWNERSHIP, AND WHAT PROVES IT. The venue's order record carries no
account, sub-account or user field this code can compare against: the
transport documents that the venue serves no identity endpoint
(`PmusTransport.account_identity` binds the account by API-key fingerprint
plus account-scoped balances instead), and the recorded evidence of live
orders (e.g. 0315z E3ZHE5HG15P5: avgPx, createTime, insertTime,
lastTransactTime, makerCommissionsBasisPoints, manualOrderIndicator, state,
tif, type) shows none. Ownership is therefore proved by PROVENANCE, not by
a record field:
  * every id checked comes from this lane's own ledger, which records a
    venue order id only from the venue's ACK to an order this lane
    submitted (`Btc5mExecutor.owns_venue_order_id`);
  * `read_order` must be the AUTHENTICATED account endpoint
    (`PmusTransport.order` -> GET /v1/order/{id}, signed with this
    account's key), so the record is the one the venue serves this account;
  * the record must name the same id and, where it says, the same market.
A record whose fields cannot be tied to the id asked for refuses. Callers
must not pass an unauthenticated or cached reader.

Pure functions; the caller does the reads. Never raises.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

TERMINAL_WORDS = ("FILLED", "CANCELED", "CANCELLED", "REJECTED", "EXPIRED")


def _dec(v: Any) -> Optional[Decimal]:
    if isinstance(v, Mapping):
        v = v.get("value")
    if v is None or isinstance(v, bool):
        return None
    try:
        d = Decimal(str(v))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return d if d.is_finite() else None


def _first(row: Mapping[str, Any], keys: Iterable[str]) -> Any:
    for k in keys:
        if row.get(k) is not None:
            return row.get(k)
    return None


def venue_state_terminal(state: Any) -> bool:
    w = str(state or "").upper()
    if not w or "PENDING" in w or "PARTIAL" in w:
        return False
    return any(t in w for t in TERMINAL_WORDS)


def matched_no_row_evidence(*, market: str, up_qty: Any, down_qty: Any,
                            our_orders: Iterable[Mapping[str, Any]],
                            read_order: Callable[[str], Any],
                            open_order_rows: Any) -> Dict[str, Any]:
    """The verdict on a matched position with no venue row.

    `our_orders`: this lane's ledger records for `market` (each with
    `venue_order_id` and `side` UP/DOWN). `read_order(vid)`: the venue's
    own record for one order id. `open_order_rows`: the venue's open-orders
    list for the account (every market; filtered here).
    """
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    try:
        up, dn = _dec(up_qty), _dec(down_qty)
        if up is None or dn is None or up < 0 or dn < 0:
            return no("LEGS_UNREADABLE")
        if up != dn:
            return no("NOT_MATCHED_RESIDUAL", up=str(up), down=str(dn))
        if up == 0:
            return no("NOTHING_HELD")
        if not isinstance(open_order_rows, (list, tuple)):
            return no("OPEN_ORDERS_UNREADABLE")
        for row in open_order_rows:
            if not isinstance(row, Mapping):
                return no("OPEN_ORDERS_UNREADABLE")
            m = _first(row, ("marketSlug", "market_slug", "market", "slug"))
            if m is None:
                return no("OPEN_ORDER_MARKET_UNREADABLE")
            if str(m) == market:
                return no("OPEN_ORDER_IN_MARKET",
                          venue_order_id=str(_first(
                              row, ("id", "order_id", "orderId"))))
        mine = [r for r in our_orders]
        if any(not isinstance(r, Mapping) for r in mine):
            return no("ORDER_RECORDS_UNREADABLE")
        if not mine:
            return no("NO_ORDER_RECORDS")
        sums = {"UP": Decimal(0), "DOWN": Decimal(0)}
        recs: List[Dict[str, str]] = []
        for r in mine:
            vid, side = r.get("venue_order_id"), str(r.get("side") or "")
            if not vid:
                #: a submission the venue definitively refused never got an
                #: id: ended locally, nothing filled. Anything else without
                #: an id (sent, uncertain) cannot be checked and refuses.
                if (str(r.get("state")) == "CANCELLED"
                        and _dec(r.get("filled_qty")) == 0):
                    continue
                return no("ORDER_ID_UNKNOWN")
            if side not in sums:
                return no("ORDER_SIDE_UNREADABLE", venue_order_id=str(vid))
            got = read_order(str(vid))
            if not isinstance(got, Mapping) or not got:
                return no("ORDER_RECORD_UNREADABLE", venue_order_id=str(vid))
            rid = _first(got, ("id", "orderId", "order_id"))
            if rid is not None and str(rid) != str(vid):
                return no("ORDER_RECORD_FOREIGN", venue_order_id=str(vid))
            rm = _first(got, ("marketSlug", "market_slug", "market"))
            if rm is not None and str(rm) != market:
                return no("ORDER_RECORD_FOREIGN", venue_order_id=str(vid),
                          venue_market=str(rm))
            if not venue_state_terminal(got.get("state")):
                return no("ORDER_NOT_TERMINAL", venue_order_id=str(vid),
                          venue_state=str(got.get("state")))
            cum = _dec(_first(got, ("cumQuantity", "cum_quantity",
                                    "filledQuantity")))
            if cum is None or cum < 0:
                return no("ORDER_FILL_UNREADABLE", venue_order_id=str(vid))
            leaves = _dec(got.get("leavesQuantity"))
            if leaves is not None and leaves != 0:
                return no("ORDER_NOT_TERMINAL", venue_order_id=str(vid),
                          leaves=str(leaves))
            sums[side] += cum
            recs.append({"venue_order_id": str(vid), "side": side,
                         "filled": str(cum)})
        if not recs:
            return no("NO_ORDER_RECORDS")
        if sums["UP"] != up or sums["DOWN"] != dn:
            return no("FILLS_DO_NOT_EQUAL_LEGS",
                      venue={"UP": str(sums["UP"]),
                             "DOWN": str(sums["DOWN"])},
                      ours={"UP": str(up), "DOWN": str(dn)})
        recs.sort(key=lambda x: x["venue_order_id"])
        return {"ok": True, "reason": None, "up": str(up), "down": str(dn),
                "orders": recs}
    except BaseException as exc:                               # noqa: BLE001
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return no("EVIDENCE_READ_FAILED:%s" % type(exc).__name__)


def same_evidence(stored: Any, fresh: Any) -> bool:
    """A stored verdict still holds: the fresh one is ok and names the same
    orders with the same fills and the same legs."""
    return (isinstance(stored, Mapping) and isinstance(fresh, Mapping)
            and stored.get("ok") is True and fresh.get("ok") is True
            and stored.get("orders") == fresh.get("orders")
            and stored.get("up") == fresh.get("up")
            and stored.get("down") == fresh.get("down"))
