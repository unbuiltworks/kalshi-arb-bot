"""BTC5m STOP: what the VENUE says once a stop has cancelled everything.

Owner decision 2026-12-16: "stopped-clean should include venue-position
reconciliation". `venue_reconciliation` is the venue's half of the evidence
for STOPPED_CLEAN (src/l5_btc5m_stop_request.py holds the states).

READS ONLY. Two GETs on the lane's own venue client -- the open-order list
and the position rows -- plus whatever the campaign's existing per-market
verification reads. It cancels nothing, sends nothing, arms nothing and
writes nothing; the caller decides what the answer means. No tolerance is
defined here: agreement is the existing verification's exact equality.

Uses the same list parser as the campaign's per-market checks.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Mapping, Optional

from src import l5_matched_verification as MV


def _reraise(exc: BaseException) -> None:
    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
        raise exc


def _complete(body, keys, *, positions):
    if not isinstance(body, Mapping) or body.get("nextCursor") not in (None, ""):
        return None
    rows = MV.complete_rows(body, keys, need_eof=positions)
    if rows is None:
        return None
    for row in rows:
        for k in MV.MARKET_KEYS:
            val = row.get(k)
            if val is not None and (not isinstance(val, str) or not val.strip() or val.strip() != val):
                return None
    return rows


def _open_evidence(ex, body, out):
    # Positive evidence of an owned order survives a partial or corrupt
    # page. Never use a partial page as proof that nothing remains.
    keys = ("orders", "openOrders")
    client_keys = ("clientOrderId", "client_order_id")
    own = foreign = 0
    seen = set()
    complete = True
    groups = [body[k] for k in keys if k in body] if isinstance(body, Mapping) else [body]
    for group in groups:
        if isinstance(group, Mapping):
            group = list(group.values())
        if not isinstance(group, (list, tuple)):
            complete = False
            continue
        for row in group:
            if not isinstance(row, Mapping):
                complete = False
                continue
            vids = [row[k] for k in MV.ID_KEYS if row.get(k) is not None]
            clients = [row[k] for k in client_keys if row.get(k) is not None]
            found = any(ex.owns_venue_order_id(str(v)) for v in vids) or any(
                ex.owns(c) for c in clients if isinstance(c, str))
            if found:
                own += 1
            else:
                foreign += 1
            if (not vids or any(not isinstance(v, str) or not v.strip() or v != v.strip()
                                for v in vids + clients)
                    or len(set(vids)) != 1 or len(set(clients)) > 1 or vids[0] in seen):
                complete = False
            else:
                seen.add(vids[0])
    if own:
        out["unclean"].append("OWN_ORDER_OPEN_AT_VENUE:%d" % own)
    if not complete or _complete(body, keys, positions=False) is None:
        raise ValueError("incomplete open orders")
    out["own_open_at_venue"], out["foreign_open_at_venue"] = own, foreign


def _flat(row):
    # Do not round an unknown residual to zero or accept conflicting data.
    for k in ("qtyBoughtDecimal", "qtySoldDecimal", "netPositionDecimal"):
        if k == "netPositionDecimal" and k not in row:
            continue
        try:
            value = Decimal(str(row.get(k)))
        except (InvalidOperation, TypeError, ValueError):
            return False
        if not value.is_finite() or value != 0:
            return False
    return True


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
        body = t.open_orders_body()
        _open_evidence(ex, body, out)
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
        body = t.positions_body()
        prows = _complete(body, ("positions",), positions=True)
        if prows is None:
            raise ValueError("incomplete positions")
        seen = set()
        for r in prows:
            m = MV.stated(r, MV.MARKET_KEYS)
            if m in seen:
                raise ValueError("duplicate position")
            seen.add(m)
            if m in held or not market_prefix \
                    or not m.startswith(str(market_prefix)):
                continue
            legs = ex.inventory(m)
            if any(leg["qty"] != 0 for leg in legs.values()):
                continue           # held and already settled by the venue
            if not _flat(r):
                out["markets"][m] = {"agrees": False,
                                     "reason": "VENUE_POSITION_NOT_IN_LEDGER"}
                unrec.append("POSITION:%s:VENUE_POSITION_NOT_IN_LEDGER" % m)
        out["read"] = not any(
            x.startswith("VENUE_OPEN_ORDERS_UNREADABLE") for x in unrec)
    except BaseException as exc:                               # noqa: BLE001
        _reraise(exc)
        unrec.append("VENUE_POSITIONS_UNREADABLE:%s" % type(exc).__name__)
    return out
