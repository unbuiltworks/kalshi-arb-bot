"""Account-scoped ownership of another strategy's orders, from OUR
`/v1/portfolio/activities` feed. Read-only; see the notes below."""
from __future__ import annotations

import datetime as dt
import os
from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional, Tuple

from src import l5_cost_basis_audit as CBA
from src.l5_venue_cost_attestation import _row_id, row_time, slug_time  # noqa: F401
# ======================================================================
# ACCOUNT-SCOPED OWNERSHIP OF ANOTHER STRATEGY'S ORDERS (2026-12-04)
# ======================================================================
#: THE GAP. The netted-position cost attestation
#: (`InventoryStore.attest_other_strategy_cost`) confirms each order id the
#: BTC5m feed names by a signed per-order read. Nothing proves that
#: endpoint is account-scoped: a readable row says the order EXISTS, not
#: that it is OURS. `/v1/portfolio/activities` IS account-scoped (it is the
#: feed this module and `l5_cost_basis_audit` reconstruct cost from), and
#: each trade row there names which of its two executions is ours. So a
#: netted attestation is accepted only when every filled feed order appears
#: as OUR execution there, in the quantity the venue order row states.
#:
#: Bounded: the walk stops at the window's start (feed newest first) and
#: never reads more than OWNERSHIP_MAX_PAGES pages; a walk that cannot prove
#: it reached the window start refuses.
OWNERSHIP_MAX_PAGES = int(str(os.getenv(
    "L5_ATTEST_OWNERSHIP_MAX_PAGES", "8")).strip() or 8)


def read_activity_since(transport: Any, floor: Optional[dt.datetime], *,
                        max_pages: Optional[int] = None) -> Dict[str, Any]:
    """Our activity rows back to `floor`, or `ok: False` with a reason.

    READ-ONLY. `ok` only when the walk is PROVEN to cover the window: the
    feed ended, or it passed a dated row older than `floor` while the dated
    rows stayed newest-first. An error, an unknown floor, a broken order, a
    missing continuation or the page bound all refuse."""
    cap = OWNERSHIP_MAX_PAGES if max_pages is None else int(max_pages)
    if floor is None:
        return {"ok": False, "reason": "NO_TIME_FLOOR", "pages": 0}
    rows: List[Dict[str, Any]] = []
    cursor: Optional[str] = None
    pages = 0
    last_t: Optional[dt.datetime] = None
    while True:
        if pages >= cap:
            return {"ok": False, "reason": "PAGE_BOUND", "pages": pages}
        got = CBA.walk_activities(transport, max_pages=pages + 1,
                                  cursor=cursor, rows=[], pages_done=pages)
        ended = str(got.get("ended") or "")
        if ended.startswith("error"):
            return {"ok": False, "reason": "ACTIVITY_READ_FAILED:%s" % ended,
                    "pages": pages}
        pages = int(got.get("pages") or pages + 1)
        for r in got.get("rows") or ():
            if not isinstance(r, Mapping):
                continue
            t = row_time(r)
            if t is not None:
                if last_t is not None and t > last_t:
                    return {"ok": False, "reason": "ACTIVITY_NOT_MONOTONIC",
                            "pages": pages}
                last_t = t
            rows.append(dict(r))
        if ended in ("eof", "no_cursor"):
            return {"ok": True, "rows": rows, "pages": pages,
                    "by": "END_OF_FEED"}
        if last_t is not None and last_t < floor:
            return {"ok": True, "rows": rows, "pages": pages,
                    "by": "TIME_FLOOR", "floor": floor.isoformat()}
        nxt = got.get("next_cursor")
        if not nxt:
            return {"ok": False, "reason": "NO_CONTINUATION", "pages": pages}
        cursor = str(nxt)


def activity_ownership(rows: Any, market: str,
                       orders: Mapping[str, Tuple[str, D]]
                       ) -> Tuple[Optional[str], Dict[str, D]]:
    """(refusal or None, our activity quantity per side) for `orders`
    ({venue_order_id: (side, venue cumQuantity)}) in `market`.

    OUR side of each trade row is selected exactly as
    `l5_cost_basis_audit._row_venue_order_candidates` selects it
    (`isAggressor` -> aggressorExecution / passiveExecution, or the
    unambiguous one-execution / flat-id shapes). An order id that appears
    only as the COUNTERPARTY counts nothing; a row naming one of `orders`
    without saying which party we were is AMBIGUOUS and refuses. Per order,
    our executed quantity must equal its cumQuantity -- an order with a
    fill that is absent from our activity refuses."""
    per_order: Dict[str, D] = {vid: D(0) for vid in orders}
    per_side: Dict[str, D] = {"UP": D(0), "DOWN": D(0)}
    if not isinstance(rows, (list, tuple)):
        return "ACTIVITY_UNREADABLE", per_side
    seen: set = set()
    for r in rows:
        if not isinstance(r, Mapping) or CBA._row_market(r) != market:
            continue
        if str(r.get("kind") or r.get("type") or "").strip().lower() \
                not in CBA.FILL_KINDS:
            continue
        body = CBA._payload(r)
        ours, every, _src = CBA._row_venue_order_candidates(body)
        if not (set(every) | ({ours} if ours else set())) & set(orders):
            continue
        if ours is None:
            return "ACTIVITY_OWNERSHIP_AMBIGUOUS", per_side
        if ours not in orders:
            continue                 # a feed id only as the counterparty
        rid = _row_id(r)
        if rid is not None:
            if rid in seen:
                continue
            seen.add(rid)
        objs = CBA._exec_objects(body)
        q = CBA._d(CBA._first_present(objs, CBA.EXEC_QTY_KEYS)) \
            if objs else None
        if q is None or q <= 0:
            return "ACTIVITY_QTY_UNREADABLE:%s" % ours, per_side
        side = orders[ours][0]
        rs = CBA._row_side(r)
        if rs is not None and rs != side:
            return "ACTIVITY_SIDE_DISAGREES:%s" % ours, per_side
        per_order[ours] += q
        per_side[side] = per_side.get(side, D(0)) + q
    for vid, (_side, cum) in orders.items():
        if cum > 0 and per_order[vid] == 0:
            return "ORDER_NOT_IN_OUR_ACTIVITY:%s" % vid, per_side
        if per_order[vid] != cum:
            return "ACTIVITY_QTY_NE_VENUE_CUM:%s" % vid, per_side
    return None, per_side
