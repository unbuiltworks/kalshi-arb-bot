"""BTC5m STOP: what the VENUE says once a stop has cancelled everything.

Owner decision 2026-12-16: "stopped-clean should include venue-position
reconciliation". `venue_reconciliation` is the venue's half of the evidence
for STOPPED_CLEAN (src/l5_btc5m_stop_request.py holds the states).

READS ONLY. Two GETs on the lane's own venue client -- the open-order list
and the position rows -- plus whatever the campaign's existing per-market
verification reads. It cancels nothing, sends nothing, arms nothing and
writes nothing; the caller decides what the answer means. No tolerance is
defined here: agreement is the existing verification's exact equality.

Stdlib only.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, List, Mapping, Optional, Tuple


def _reraise(exc: BaseException) -> None:
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


def _first(row: Mapping[str, Any], names: Tuple[str, ...]) -> Any:
    for n in names:
        if row.get(n) is not None:
            return row.get(n)
    return None


def venue_reconciliation(ex: Any, session_cls: Any, *, now: dt.datetime,
                         market_prefix: Optional[str] = None
                         ) -> Dict[str, Any]:
    """What the VENUE says once a stop has cancelled everything. Reads
    only; never raises.

    `unclean`: an order of ours is still in the venue's open list (the
        cancellation is NOT venue-confirmed) -- the caller's halt path.
    `unreconciled`: the venue could not be read, or a market we still hold
        is not verified against its position row. Each market is judged by
        `session_cls._verify_unsettled` -- the campaign's own per-market
        verification, with its exact-equality rule and its own
        settled / verified-at-close / matched-pair cases -- on a fresh
        object, so nothing cached from the window stands in for a read.
    A venue row in this series that the ledger holds nothing for is
    unreconciled too."""
    out: Dict[str, Any] = {
        "read": False, "own_open_at_venue": None,
        "foreign_open_at_venue": None, "markets_checked": [],
        "markets": {}, "unclean": [], "unreconciled": []}
    unrec: List[str] = out["unreconciled"]
    t = getattr(ex, "transport", None)
    if t is None:
        unrec.append("VENUE_NOT_READ:TRANSPORT_MISSING")
        return out
    # 1. the venue's open-order list holds none of OUR orders
    try:
        rows = t.open_orders()
        if not isinstance(rows, (list, tuple)):
            raise TypeError("rows")
        own = foreign = 0
        for row in rows:
            if not isinstance(row, Mapping):
                raise TypeError("row")
            cid = _first(row, ("clientOrderId", "client_order_id"))
            vid = _first(row, ("id", "order_id", "orderId"))
            if ex.owns(cid) or (vid is not None
                                and ex.owns_venue_order_id(str(vid))):
                own += 1
            else:
                foreign += 1
        out["own_open_at_venue"], out["foreign_open_at_venue"] = own, foreign
        if own:
            out["unclean"].append("OWN_ORDER_OPEN_AT_VENUE:%d" % own)
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        unrec.append("VENUE_OPEN_ORDERS_UNREADABLE:%s" % type(exc).__name__)
    # 2. every market still held, against the venue's position rows
    try:
        held = sorted(ex.pending_settlement())
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        unrec.append("PENDING_SETTLEMENT_UNREADABLE:%s" % type(exc).__name__)
        return out

    class _Recon:
        pass
    shim = _Recon()
    shim.ex, shim.t = ex, t
    shim.clock = lambda: now.timestamp()
    shim._matched_evidence = (
        lambda m, legs, body=None:
        session_cls._matched_evidence(shim, m, legs, body))
    shim._matched_no_row = (
        lambda m, legs, body=None:
        session_cls._matched_no_row(shim, m, legs, body))
    for m in held:
        try:
            v = session_cls._verify_unsettled(shim, m)
        except BaseException as exc:                           # noqa: BLE001
            _reraise(exc)
            v = {"reason": "VERIFY_ERROR:%s" % type(exc).__name__}
        out["markets_checked"].append(m)
        if v is None:
            out["markets"][m] = {"agrees": True}
        else:
            out["markets"][m] = dict(v, agrees=False)
            unrec.append("POSITION:%s:%s" % (m, v.get("reason")))
    # 3. nothing in this series at the venue that the ledger does not hold
    try:
        prows = t.positions()
        if not isinstance(prows, (list, tuple)):
            raise TypeError("rows")
        for r in prows:
            if not isinstance(r, Mapping):
                raise TypeError("row")
            m = str(r.get("marketSlug") or r.get("market") or "")
            if m in held or not market_prefix \
                    or not m.startswith(str(market_prefix)):
                continue
            legs = ex.inventory(m)
            if any(leg["qty"] != 0 for leg in legs.values()):
                continue           # held and already settled by the venue
            flat = True
            for k in ("qtyBoughtDecimal", "qtySoldDecimal"):
                try:
                    flat = flat and float(str(r.get(k))) == 0.0
                except (TypeError, ValueError):
                    flat = False
            if not flat:
                out["markets"][m] = {"agrees": False,
                                     "reason": "VENUE_POSITION_NOT_IN_LEDGER"}
                unrec.append("POSITION:%s:VENUE_POSITION_NOT_IN_LEDGER" % m)
        out["read"] = not any(
            x.startswith("VENUE_OPEN_ORDERS_UNREADABLE") for x in unrec)
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        unrec.append("VENUE_POSITIONS_UNREADABLE:%s" % type(exc).__name__)
    return out
