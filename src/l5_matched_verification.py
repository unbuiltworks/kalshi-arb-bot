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
  * every order our ledger holds for the market has a venue order id no
    other row of ours names, and the venue's own record for it was read,
    STATES that same id and this market, is in a terminal state (FILLED,
    CANCELED, REJECTED, EXPIRED), and filled exactly what our row says;
  * every fill's record also states what was bought (outcome, side and intent
    agreeing with each other and our row), our quantity and our limit;
  * those venue filled quantities, summed per VENUE-stated side, equal our
    legs exactly;
  * the venue's complete open-order list has none in the market -- ours or
    anyone's -- and its complete position list has no row for it: one fill
    booked on both our sides would have left a row.
(Until 2026-12-22 a missing id or market passed, two rows could name one
venue order, and the side was our own: owner review on #251.)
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
  * the record must name the same id and the same market.
A record whose fields cannot be tied to the id asked for refuses. Callers
must not pass an unauthenticated or cached reader.

Pure functions; the caller does the reads. Never raises.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional

ID_KEYS = ("id", "orderId", "order_id")
MARKET_KEYS = ("marketSlug", "market_slug", "market", "slug")
#: (outcomeSide, side, intent) exactly as this venue states a BUY of each
#: outcome (`l5_live_execution.VENUE_SIDE_WORDS`): buying DOWN is a SELL of
#: YES. Any other combination, a sale included, proves nothing.
_BUY_WORDS = {
    ("OUTCOME_SIDE_YES", "ORDER_SIDE_BUY", "ORDER_INTENT_BUY_LONG"): "UP",
    ("OUTCOME_SIDE_NO", "ORDER_SIDE_SELL", "ORDER_INTENT_BUY_SHORT"): "DOWN"}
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


def stated(row: Mapping[str, Any], keys: Any) -> Optional[str]:
    """The one non-empty value `row` states under `keys`; None when it states
    none, or two different ones."""
    got = {str(row[k]).strip() for k in keys if row.get(k) is not None}
    return got.pop() or None if len(got) == 1 else None


def complete_rows(body: Any, keys: Any, *, need_eof: bool) -> Optional[list]:
    """The rows of a venue list response, or None unless the response is whole:
    exactly one of `keys` is a list or an object keyed by market, every entry
    is a row naming one market, and nothing says more pages follow.
    `need_eof`: the venue's end-of-list flag must be there and true."""
    if not isinstance(body, Mapping):
        return None
    if body.get("nextCursor") or body.get("eof", not need_eof) is not True:
        return None
    named = [body[k] for k in keys if k in body]
    if len(named) != 1:
        return None
    if isinstance(named[0], Mapping):
        rows = []
        for k, v in named[0].items():
            if not isinstance(v, Mapping):
                return None
            rows.append(dict(v, slug=k) if v.get("slug") is None else dict(v))
            if stated(dict(v, _k=k), MARKET_KEYS + ("_k",)) is None:
                return None
    elif isinstance(named[0], (list, tuple)):
        rows = list(named[0])
    else:
        return None
    if any(not isinstance(r, Mapping) or stated(r, MARKET_KEYS) is None
           for r in rows):
        return None
    return rows


def bought_side(got: Mapping[str, Any]) -> Optional[str]:
    """The outcome this venue record says was BOUGHT; None when any of its
    three statements is missing, unknown or contradicts the others."""
    if got.get("action") not in (None, "ORDER_ACTION_BUY"):
        return None
    return _BUY_WORDS.get(tuple(got.get(k) for k in
                                ("outcomeSide", "side", "intent")))


def own_price(side: str, wire: Any) -> Optional[Decimal]:
    """A venue price (always the YES side's) in the bought outcome's terms."""
    p = _dec(wire)
    if p is None or not (0 < p < 1):
        return None
    return p if side == "UP" else 1 - p


def checked_orders(*, market: str, rows: Mapping[Any, Mapping[str, Any]],
                   read_order: Callable[[str], Any],
                   open_states: Iterable[Any] = ()) -> Dict[str, Any]:
    """Every order of ours in `market`, each proved by the venue's own record.

    `rows`: our ledger rows. {"ok": True, "orders": [{key, venue_order_id,
    side, filled, record}], "sums"} or {"ok": False, "reason", ...}. One
    venue order backs one row only, and counts once at its CUMULATIVE filled
    quantity however many executions made it. `side` and `sums` of a filled
    order are the VENUE's statement, never our row's. The record must state
    the id asked for and this market, be terminal, and fill exactly what our
    row says; a fill must also state its side three ways, our quantity and our
    limit. May raise only what `read_order` raises."""
    def no(reason: str, **kw: Any) -> Dict[str, Any]:
        return dict(kw, ok=False, reason=reason)

    sums = {"UP": Decimal(0), "DOWN": Decimal(0)}
    out: List[Dict[str, Any]] = []
    seen = set()
    for key, r in rows.items():
        if not isinstance(r, Mapping):
            return no("ORDER_RECORDS_UNREADABLE")
        if str(r.get("market")) != market:
            return no("FOREIGN_ROW")
        if r.get("state") in tuple(open_states):
            return no("ORDER_STILL_OPEN_IN_LEDGER")
        side, filled = str(r.get("side") or ""), _dec(r.get("filled_qty"))
        if side not in sums:
            return no("ORDER_SIDE_UNREADABLE")
        if filled is None or filled < 0:
            return no("ORDER_ROW_UNREADABLE")
        vid = str(r.get("venue_order_id") or "").strip()
        if not vid:
            #: a submission the venue definitively refused never got an
            #: id: ended locally, nothing filled. Anything else without
            #: an id (sent, uncertain) cannot be checked and refuses.
            if str(r.get("state")) == "CANCELLED" and filled == 0:
                continue
            return no("ORDER_ID_UNKNOWN")
        if vid.upper() in seen:
            return no("ORDER_ID_REPEATED", venue_order_id=vid)
        seen.add(vid.upper())
        got = read_order(vid)
        if not isinstance(got, Mapping) or not got:
            return no("ORDER_RECORD_UNREADABLE", venue_order_id=vid)
        rid, rm = stated(got, ID_KEYS), stated(got, MARKET_KEYS)
        if rid is None or rm is None:
            return no("ORDER_IDENTITY_UNSTATED", venue_order_id=vid)
        if rid != vid or rm != market:
            return no("ORDER_RECORD_FOREIGN", venue_order_id=vid)
        leaves = got.get("leavesQuantity")
        if not venue_state_terminal(got.get("state")) or (
                leaves is not None and _dec(leaves) != 0):
            return no("ORDER_NOT_TERMINAL", venue_order_id=vid,
                      venue_state=str(got.get("state")))
        cum = _dec(_first(got, ("cumQuantity", "cum_quantity",
                                "filledQuantity")))
        if cum is None or cum < 0:
            return no("ORDER_FILL_UNREADABLE", venue_order_id=vid)
        if cum != filled:
            return no("ORDER_FILL_DISAGREES", venue_order_id=vid)
        if cum > 0:
            said = bought_side(got)
            if said is None:
                return no("ORDER_SIDE_UNPROVEN", venue_order_id=vid)
            if said != side:
                return no("ORDER_SIDE_DISAGREES", venue_order_id=vid)
            if leaves is None:
                return no("ORDER_NOT_TERMINAL", venue_order_id=vid)
            limit, qty = own_price(said, got.get("price")), _dec(r.get("qty"))
            if (qty is None or cum > qty or _dec(got.get("quantity")) != qty
                    or limit is None or limit != _dec(r.get("price"))):
                return no("ORDER_TERMS_DISAGREE", venue_order_id=vid)
            sums[said] += cum
        out.append({"key": key, "venue_order_id": vid, "side": side,
                    "filled": cum, "record": got})
    return {"ok": True, "reason": None, "orders": out, "sums": sums}


def matched_no_row_evidence(*, market: str, up_qty: Any, down_qty: Any,
                            our_orders: Iterable[Mapping[str, Any]],
                            read_order: Callable[[str], Any],
                            open_orders_body: Any, positions_body: Any,
                            open_states: Iterable[Any] = ()
                            ) -> Dict[str, Any]:
    """The verdict on a matched position with no venue row.

    `our_orders`: this lane's ledger records for `market`. `read_order(vid)`:
    the venue's own record for one order id. The two bodies: the venue's raw
    open-order and position responses for the account, so an incomplete one
    cannot pass for an empty list.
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
        working = complete_rows(open_orders_body, ("orders", "openOrders"),
                                need_eof=False)
        if working is None:
            return no("OPEN_ORDERS_INCOMPLETE")
        for row in working:
            if stated(row, MARKET_KEYS) == market:
                return no("OPEN_ORDER_IN_MARKET",
                          venue_order_id=str(_first(row, ID_KEYS)))
        positions = complete_rows(positions_body, ("positions",),
                                  need_eof=True)
        if positions is None:
            return no("POSITIONS_INCOMPLETE")
        if any(stated(r, MARKET_KEYS) == market for r in positions):
            return no("POSITION_ROW_PRESENT")
        mine = list(our_orders)
        if not mine:
            return no("NO_ORDER_RECORDS")
        got = checked_orders(market=market, rows=dict(enumerate(mine)),
                             read_order=read_order, open_states=open_states)
        if not got["ok"]:
            return got
        sums = got["sums"]
        recs: List[Dict[str, str]] = [
            {"venue_order_id": o["venue_order_id"], "side": o["side"],
             #: 0, 0.0 and "0" are one quantity
             "filled": format(o["filled"].normalize(), "f")}
            for o in got["orders"]]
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
