"""REPORT-ONLY: the ledger's booked results beside the venue's executions.

WHY. The account ledger learns of positions it did not open from the
venue's NET position, read every few seconds. A pair whose legs fill between
two reads is never booked; a pair read in the gap between its legs is booked
as a one-sided loss at $1 a share. See `l5_venue_basis` for the measured
case. This pass reads the venue's activity feed -- the executions themselves
-- and states, market by market, what the fills say next to what the ledger
booked, INCLUDING markets the ledger never saw.

WHAT IT CANNOT DO, which is the design:

  * It calls NO method of the store and never assigns into `store.state`.
    No booked result, position, cost, attempt counter, correction record or
    limit is written. Nothing here is read by any gate.
  * Its only transport call is the activity feed's GET, through
    `l5_cost_basis_audit.walk_activities`, at the attestation's own pace
    (`VCA.PAGES_PER_STEP` pages no more often than `VCA.STEP_INTERVAL_S`),
    and a whole pass is repeated no more often than `REFRESH_S`.
  * It applies no difference. An upward one is reported as pending the
    owner's existing correction path, which it names; a downward one is
    reported as `downward_adjustment_usd`.
  * OFF unless `L5_VENUE_BASIS` is exactly `REPORT`. There is no other
    mode. Its state lives in memory; a restart repeats the pass.

COMPLETENESS IS THE VENUE'S EXPLICIT END OF FEED AND NOTHING LESS, as in
`l5_equity_feed`: the feed is newest-first but not strictly ordered, so no
row's date proves that every fill of a market has been served. A pass that
does not end on `eof` reports every market VENUE_INCOMPLETE with no figure.

WHAT THE FEED DOES AND DOES NOT CARRY (see `l5_cost_basis_audit`):
  * trade rows (`activity_type_trade`): our execution's outcome side,
    shares, YES-quoted price, commission and the trade id. The venue has no
    separate "sell to close": buying DOWN IS selling YES, and it nets the
    position. Every readable fill is therefore an acquisition of its own
    outcome at its own price -- EXCEPT a closing sale stated in the venue's
    own words (`SELL_INTENTS`: intent, outcomeSide and side all agreeing),
    which is read as a SELL of its outcome and checked against the row's
    own net-proceeds `cost`. A row whose direction and outcome contradict
    each other, or any other SELL intent, is left UNREADABLE.
  * resolution rows (`activity_type_position_resolution`): the venue's own
    `afterPosition.realized` for the netted position. That is a REALIZED
    figure, not a cash credit, and its exact convention against a gross
    payout is not established -- so it is reported BESIDE the result as a
    cross-check and never substituted for it.
  * NO settlement-cash credit row. So `settlement_cash` is NOT_CHECKED for
    every market this pass reports, and every figure is labelled settled
    arithmetic on confirmed fills, not realized cash.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from decimal import Decimal as D
from typing import Any, Dict, List, Mapping, Optional, Tuple

import logging

from src import l5_cost_basis_audit as CBA
from src import l5_venue_basis as VB
from src import l5_venue_cost_attestation as VCA

MODE_ENV = "L5_VENUE_BASIS"
MODE_REPORT = "REPORT"
MODE_OFF = "OFF"

#: a finished pass is not repeated sooner than this (seconds)
REFRESH_S = 3600.0
MAX_PAGES = 800
#: feed rows kept in memory for one pass; more makes the pass INCOMPLETE
MAX_ROWS = 20000
#: consecutive transport faults a walk survives before it is discarded. A
#: fault keeps the walk's cursor and rows and retries the SAME page after
#: the backoff, so a throttled feed is resumed, not restarted from page 1.
MAX_WALK_ERRORS = 6
#: DISAGREES markets named in the report (slug and amounts only)
MAX_DISAGREES_LISTED = 25
#: a market the ledger has no row for is reported only once its slug time is
#: this far behind the pass's start, so a window still trading is not
#: reported as a finished result
UNBOOKED_AGE_S = 3600.0
UNBOOKED_AGE_NO_SLUG_S = 86400.0
#: |venue realized - result| at or below this is agreement
RESOLUTION_TOLERANCE = D("0.005")

#: READ-ONLY DETAIL: exact market slugs whose venue execution rows are
#: printed (one `L5_VENUE_BASIS_DETAIL` line each) when a pass completes.
DETAIL_ENV = "L5_VENUE_BASIS_DETAIL_MARKETS"
DETAIL_MAX_MARKETS = 12
DETAIL_MAX_ROWS = 60
DETAIL_CLIP = 80
DETAIL_MAX_IDENTITY_FIELDS = 40
_SLUG = re.compile(r"[a-z0-9-]{12,120}")
#: THE ONLY identity keys ever printed, matched on the whole key name
#: (case-insensitive): venue order id, trade/fill/execution id, client order
#: id and the manual-order indicator. `id` is NOT here: a bare id is printed
#: only through the named readers in `detail_row`.
IDENTITY_KEYS = frozenset((
    "orderid", "order_id", "venueorderid", "venue_order_id",
    "tradeid", "trade_id", "fillid", "fill_id",
    "executionid", "execution_id", "execid", "exec_id",
    "clientorderid", "client_order_id",
    "manualorderindicator", "manual_order_indicator"))
#: a key containing any of these is never printed and never descended into,
#: at any depth -- no credential and no account identifier reaches the log.
FORBIDDEN_KEY_PARTS = ("account", "user", "owner", "wallet", "address",
                       "email", "key", "secret", "token", "signature",
                       "auth", "session", "ip")

#: READ-ONLY ORDER DETAIL for the listed markets: each distinct order id of
#: OURS is read once per process through the transport's existing
#: `order(id)` (GET /v1/order/{id}), one read per step.
ORDERS_MAX_PER_MARKET = 6
ORDERS_MAX_PER_PASS = 40
_ORDER_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
#: the ONLY order-row keys printed (whole key, case-insensitive, top level)
ORDER_KEYS = frozenset((
    "manualorderindicator", "manual_order_indicator",
    "clientorderid", "client_order_id",
    "type", "ordertype", "order_type",
    "tif", "timeinforce", "time_in_force",
    "side", "outcomeside", "outcome_side", "intent",
    "price", "limitprice", "limit_price",
    "quantity", "cumquantity", "cum_quantity", "state",
    "createtime", "create_time", "inserttime", "insert_time",
    "createdat", "created_at"))

RESOLUTION_KINDS = frozenset(("activity_type_position_resolution",
                              "position_resolution"))


def mode(env: Optional[Mapping[str, str]] = None) -> str:
    """REPORT for the exact token, OFF for everything else."""
    e = os.environ if env is None else env
    return MODE_REPORT if str(e.get(MODE_ENV) or "").strip() == MODE_REPORT \
        else MODE_OFF


def detail_markets(env: Optional[Mapping[str, str]] = None) -> List[str]:
    """The EXACT slugs listed, in order, at most DETAIL_MAX_MARKETS. A token
    that is not a plain lowercase slug is dropped: no wildcard, no prefix."""
    e = os.environ if env is None else env
    out: List[str] = []
    for tok in str(e.get(DETAIL_ENV) or "").split(","):
        tok = tok.strip()
        if _SLUG.fullmatch(tok) and tok not in out:
            out.append(tok)
        if len(out) >= DETAIL_MAX_MARKETS:
            break
    return out


def _clip(x: Any) -> Any:
    if x is None or isinstance(x, (bool, int)):
        return x
    return str(x)[:DETAIL_CLIP]


def identity_fields(row: Mapping[str, Any]) -> Dict[str, Any]:
    """The ALLOWLISTED identity scalars on the row and on OUR execution, by
    dotted path, verbatim, clipped. Bounded.

    Never printed: any key that is not in IDENTITY_KEYS; anything under a
    key containing a FORBIDDEN_KEY_PARTS fragment; and anything under the
    COUNTERPARTY's execution -- where `isAggressor` does not say which
    execution is ours, neither is read.
    """
    out: Dict[str, Any] = {}
    body = CBA._payload(row)
    ours = CBA._exec_objects(body) if isinstance(body, Mapping) else []

    def visit(obj: Any, path: str, depth: int) -> None:
        if depth > 5 or not isinstance(obj, Mapping):
            return
        for k, v in obj.items():
            if len(out) >= DETAIL_MAX_IDENTITY_FIELDS:
                return
            low = str(k).lower()
            if any(part in low for part in FORBIDDEN_KEY_PARTS):
                continue
            here = "%s.%s" % (path, k) if path else str(k)
            if isinstance(v, Mapping):
                if k in CBA.EXEC_KEYS and not any(v is o for o in ours):
                    continue            # not ours, or not known to be
                visit(v, here, depth + 1)
            elif low in IDENTITY_KEYS and not isinstance(v, (list, tuple)):
                out[here[:160]] = _clip(v)

    visit(row, "", 0)
    return out


def detail_row(row: Mapping[str, Any]) -> Dict[str, Any]:
    """One venue row as served: time, side, direction words, our
    execution's shares/price/fee, and every identity field. Verbatim
    strings; nothing is derived or attributed."""
    body = CBA._payload(row)
    body = body if isinstance(body, Mapping) else {}
    ours = CBA._exec_objects(body)
    ex = ours[0] if ours else {}
    order = ex.get("order") if isinstance(ex.get("order"), Mapping) else {}
    t = VCA.row_time(row)
    qty = CBA._d(CBA._first_present(ours, CBA.EXEC_QTY_KEYS))
    if qty is None:
        qty = CBA._d(body.get("qty"))
    px = CBA._d(CBA._first_present(ours, CBA.EXEC_PX_KEYS))
    if px is None:
        px = CBA._d(body.get("price"))
    fee = CBA._d(CBA._first_present([body], CBA.FEE_KEYS))
    if fee is None:
        fee = CBA._d(CBA._first_present(ours, CBA.FEE_KEYS, deep=True))
    vid_ours, _vid_all, vid_src = CBA._row_venue_order_candidates(body)
    return {
        "kind": _kind(row)[:DETAIL_CLIP],
        "time": None if t is None else t.isoformat(),
        "side": CBA._row_side(row),
        "action": {"order_side": _clip(order.get("side") or ex.get("side")),
                   "outcome_side": _clip(order.get("outcomeSide")
                                         or ex.get("outcomeSide")),
                   "intent": _clip(order.get("intent") or ex.get("intent")),
                   "read_as": row_action(row)},
        "qty": None if qty is None else str(qty),
        "price_yes_quoted": None if px is None else str(px),
        "fee": None if fee is None else str(fee),
        "trade_id": _clip(VCA._row_id(row)),
        "is_aggressor": (body.get("isAggressor")
                         if isinstance(body.get("isAggressor"), bool)
                         else _clip(body.get("isAggressor"))),
        "venue_order_id_ours": _clip(vid_ours),
        "venue_order_id_ours_source": vid_src,
        "identity_fields": identity_fields(row)}


def detail(market: str, rows: List[Mapping[str, Any]], *,
           feed_complete: bool, as_of: str) -> Dict[str, Any]:
    """The `L5_VENUE_BASIS_DETAIL` record for one listed market."""
    trades = [r for r in rows if _kind(r) in CBA.FILL_KINDS]
    listed = [detail_row(r) for r in trades[:DETAIL_MAX_ROWS]]
    return {
        "market": market, "as_of": as_of, "feed_complete": bool(feed_complete),
        "venue_rows": len(trades), "rows_listed": len(listed),
        "rows_omitted": len(trades) - len(listed),
        "resolution_rows": sum(1 for r in rows
                               if _kind(r) in RESOLUTION_KINDS),
        "note": (None if trades else
                 "NO VENUE EXECUTION ROWS FOUND FOR THIS MARKET"
                 + ("" if feed_complete else
                    " (the feed was NOT read to its end, so this is not "
                    "evidence of absence)")),
        "rows": listed,
        "labels": ("READ-ONLY. The venue's rows as served, newest first; "
                   "price is the YES-quoted wire price. Identity fields are "
                   "an allowlist (order, trade/fill/execution and client "
                   "order ids, manual-order indicator) from the row and OUR "
                   "execution only, verbatim and uninterpreted: this line "
                   "attributes no order to anyone and nothing was written.")}


def order_fields(row: Any) -> Dict[str, Any]:
    """The allowlisted scalars of one venue order row, verbatim, clipped.
    Top level only; a {value, currency} money mapping is read for its
    value. A key with a FORBIDDEN_KEY_PARTS fragment is never printed."""
    out: Dict[str, Any] = {}
    if not isinstance(row, Mapping):
        return out
    for k, v in row.items():
        low = str(k).lower()
        if low not in ORDER_KEYS \
                or any(part in low for part in FORBIDDEN_KEY_PARTS):
            continue
        if isinstance(v, Mapping):
            v = v.get(CBA.MONEY_VALUE_KEY)
        if v is None or isinstance(v, (Mapping, list, tuple)):
            continue
        out[str(k)[:40]] = _clip(v)
    return out


def our_order_ids(rows: List[Mapping[str, Any]]) -> List[str]:
    """Distinct venue order ids of OUR executions on a market's trade rows,
    in feed order. An id that is not a plain token is dropped."""
    out: List[str] = []
    for r in rows:
        if _kind(r) not in CBA.FILL_KINDS:
            continue
        body = CBA._payload(r)
        ours, _all, _src = CBA._row_venue_order_candidates(
            body if isinstance(body, Mapping) else {})
        if ours and _ORDER_ID.fullmatch(ours) and ours not in out:
            out.append(ours)
    return out


def _kind(row: Mapping[str, Any]) -> str:
    return str(row.get("kind") or row.get("type") or "").strip().lower()


#: A CLOSING SALE, as `l5_manual_commitment.SELL_INTENTS` states the venue's
#: vocabulary (`side` is about the YES token: selling YES sells it, selling
#: NO buys it back). LIVE: the seven bookings reserved UNVERIFIED with
#: FILL_ACTION_UNREADABLE are markets whose fills include such a sale -- the
#: round-trip attestation booked four of them from the same rows. A sale is
#: read ONLY when the intent is one of these two exact words AND the row's
#: outcomeSide and side are BOTH present and BOTH agree; anything else stays
#: UNKNOWN.
SELL_INTENTS = {"ORDER_INTENT_SELL_LONG": ("UP", "OUTCOME_SIDE_YES",
                                           "ORDER_SIDE_SELL"),
                "ORDER_INTENT_SELL_SHORT": ("DOWN", "OUTCOME_SIDE_NO",
                                            "ORDER_SIDE_BUY")}


def row_action(row: Mapping[str, Any]) -> str:
    """BUY, SELL, or UNKNOWN when the row's own words are not certain.

    The venue pairs ORDER_SIDE_BUY with OUTCOME_SIDE_YES and ORDER_SIDE_SELL
    with OUTCOME_SIDE_NO on an acquisition (its `side` is about the YES
    token). A SELL is read only as `SELL_INTENTS` states it. Any other
    pairing, or any other intent that says SELL, is something this reader
    has never seen and does not interpret.
    """
    body = CBA._payload(row)
    ours = CBA._exec_objects(body) if isinstance(body, Mapping) else []
    if not ours:
        return "BUY"
    ex = ours[0]
    order = ex.get("order") if isinstance(ex.get("order"), Mapping) else {}

    def word(key: str) -> str:
        return str(order.get(key) or ex.get(key) or "").strip().upper()

    intent = word("intent")
    if intent in SELL_INTENTS:
        _side, outcome, token = SELL_INTENTS[intent]
        if word("outcomeSide") != outcome or word("side") != token:
            return "UNKNOWN"
        act = word("action")
        if act and not act.endswith("_SELL"):
            return "UNKNOWN"
        return "SELL"
    if "SELL" in intent:
        return "UNKNOWN"
    d, o = word("side"), word("outcomeSide")
    dn = "UP" if d.endswith("BUY") else "DOWN" if d.endswith("SELL") else None
    on = "UP" if o.endswith("YES") else "DOWN" if o.endswith("NO") else None
    if dn is not None and on is not None and dn != on:
        return "UNKNOWN"
    return "BUY"


#: |venue round-trip realized - this reader's arithmetic|, per closing
#: trade: the venue states realizedPnl in cents
ROUND_TRIP_TOLERANCE_PER_CLOSE = D("0.01")


def _signed_fills(trades: List[Mapping[str, Any]], market: str
                  ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """A market whose trades include a SALE, row by row: side, BUY/SELL, our
    executed shares, own price, fee and trade id. FAIL-CLOSED: every row
    must be readable, carry the venue's own `cost`, and that cost must agree
    with q x own price + fee (a BUY) or q x own price - fee (a SALE's net
    proceeds) within the attestation's tolerance. The direction is thereby
    checked twice: once by the row's words, once by its money."""
    fills: List[Dict[str, Any]] = []
    for r in trades:
        act = row_action(r)
        if act not in ("BUY", "SELL"):
            return [{"side": None}], "FILL_ACTION_UNREADABLE"
        side = CBA._row_side(r)
        if side not in ("UP", "DOWN"):
            return [{"side": None}], "FILL_SIDE_UNREADABLE"
        got = CBA.classify_fills([r], market=market, side=side,
                                 our_coids=set(),
                                 our_venue_orders=set())["fills"]
        if len(got) != 1:
            return [{"side": None}], "FILL_UNREADABLE"
        f = got[0]
        q, px = CBA._d(f.get("qty")), CBA._d(f.get("price"))
        fee, cost = CBA._d(f.get("fee")), CBA._d(f.get("cost"))
        if q is None or q <= 0 or px is None or not (D(0) < px < D(1)) \
                or fee is None or not f.get("trade_id"):
            return [{"side": None}], "FILL_UNREADABLE"
        if cost is None:
            return [{"side": None}], "SELL_MARKET_FILL_WITHOUT_COST"
        own = CBA.own_price(px, side)
        want = q * own + fee if act == "BUY" else q * own - fee
        if abs(cost - want) > CBA.CROSSCHECK_TOLERANCE:
            return [{"side": None}], "%s:COST_CROSSCHECK_FAILED" % act
        fills.append({"side": side, "action": act, "qty": f.get("qty"),
                      "price": own, "fee": f.get("fee"),
                      "id": f.get("trade_id")})
    #: the venue's own figure, where its round-trip reader can state one,
    #: must agree with the arithmetic; a disagreement is unreadable
    rt = VCA.round_trip_from_rows(trades, market)
    if rt.get("ok"):
        pos = VB.position_from_fills(fills)
        if pos["readable"] and pos["up_qty"] == pos["dn_qty"]:
            mine = pos["up_qty"] - pos["cost"] - pos["fees"]
            closes = sum(1 for x in rt.get("fills") or ()
                         if not x.get("opening"))
            tol = ROUND_TRIP_TOLERANCE_PER_CLOSE * max(1, closes)
            if abs(mine - D(str(rt["realized"]))) > tol:
                return [{"side": None}], "ROUND_TRIP_REALIZED_DISAGREES"
    return fills, None


def normalise(rows: List[Mapping[str, Any]], market: str
              ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """One market's feed rows as `l5_venue_basis` fills, through the
    attestation's own reader (`VCA.legs_from_rows`: side, our execution's
    shares and price, fee, trade id, and the venue's per-fill cost
    cross-check). An unreadable market yields ONE unreadable row and the
    reason, so the result is incomplete rather than partial."""
    trades = [r for r in rows if _kind(r) in CBA.FILL_KINDS]
    acts = [row_action(r) for r in trades]
    if any(a not in ("BUY", "SELL") for a in acts):
        return [{"side": None}], "FILL_ACTION_UNREADABLE"
    if "SELL" in acts:
        return _signed_fills(trades, market)
    got = VCA.legs_from_rows(trades, market)
    if not got.get("ok"):
        why = str(got.get("reason"))
        if why == "NO_VENUE_FILLS_FOUND":
            return [], None
        return [{"side": None}], why
    fills: List[Dict[str, Any]] = []
    for side in ("UP", "DOWN"):
        for f in ((got["legs"].get(side) or {}).get("fills") or ()):
            px = CBA._d(f.get("price"))
            fills.append({
                "side": side, "action": "BUY", "qty": f.get("qty"),
                "price": None if px is None else CBA.own_price(px, side),
                "fee": f.get("fee"), "id": f.get("trade_id")})
    return fills, None


def resolution_check(rows: List[Mapping[str, Any]], result: Mapping[str, Any]
                     ) -> Dict[str, Any]:
    """The venue's own realized figure for the market, beside the result.
    Reported, never used: see the module docstring."""
    res = [r for r in rows if _kind(r) in RESOLUTION_KINDS]
    if not res:
        return {"state": "ABSENT"}
    if len(res) > 1:
        return {"state": "MULTIPLE_ROWS", "rows": len(res)}
    body = CBA._payload(res[0])
    after = body.get("afterPosition") if isinstance(body, Mapping) else None
    realized = CBA._d(after.get("realized")) \
        if isinstance(after, Mapping) else None
    if realized is None:
        return {"state": "UNREADABLE"}
    out = {"venue_realized": str(realized)}
    if result.get("pnl") is None:
        return dict(out, state="RESULT_INCOMPLETE")
    ok = abs(realized - result["pnl"]) <= RESOLUTION_TOLERANCE
    return dict(out, state="AGREES" if ok else "DISAGREES")


#: payload keys that, where the venue states them on a resolution row, name
#: the market's settled YES value directly. Any one present must agree with
#: the value implied by the venue's realized figure, or nothing is used.
_log = logging.getLogger(__name__)

_OUTCOME_KEYS = ("settlementPx", "settlementPrice", "settlement_value",
                 "yesValue", "yes_value")


#: DEFAULT OFF. "REPORT" logs, for every outcome key on a resolution row,
#: its key path and how it was classified (never a value, slug or id).
OUTCOME_DIAG_ENV = "L5_VENUE_OUTCOME_DIAG"


def _outcome_class(v: Any) -> Tuple[str, Optional[D]]:
    """STATED (exactly 0 or 1), NOT_AN_OUTCOME (a readable number outside
    [0, 1], which no binary contract's YES value can be -- e.g. the
    underlying's settlement PRICE on a crypto up/down market), or BAD
    (unreadable, or strictly between 0 and 1: genuinely contradictory)."""
    x = CBA._d(v)
    if x is None:
        return "BAD", None
    if x in (D(0), D(1)):
        return "STATED", x
    if x < D(0) or x > D(1):
        return "NOT_AN_OUTCOME", None
    return "BAD", None


#: nested objects that describe the MARKET (metadata), not the resolution:
#: outcome-shaped keys inside them (e.g. the underlying's settlement PRICE
#: on a crypto up/down market, which for XRP lies strictly between 0 and 1)
#: are never read as a stated YES value.
_MARKET_METADATA_KEYS = ("market", "marketMetadata", "market_metadata")


def _stated_outcome(body: Any, diag_out: Optional[List[str]] = None
                    ) -> Tuple[List[D], bool]:
    """Every 0/1 YES value the resolution payload states, and whether a
    stated value could not be read as 0 or 1.

    A readable number outside [0, 1] under an outcome key is NOT a YES value
    and is ignored (not "bad"): the live 2026-12-12 boot refused the whole
    pinned settlement list SETTLE_VENUE_ROW_UNREADABLE on a BTC up/down
    market, whose resolution row carries a nested `market` object
    (positionResolution.market.* is on the 2026-09-13 live tape). That the
    offending key held the underlying's price is INFERRED, not proven; the
    default-off diagnostic below confirms it. Unreadable values and values
    strictly between 0 and 1 still make the row unreadable, and a 0/1 value
    that disagrees with another source still refuses."""
    found: List[D] = []
    bad = False
    diag: List[str] = []

    def visit(obj: Any, depth: int, path: str, meta: bool) -> None:
        nonlocal bad
        if depth > 4 or not isinstance(obj, Mapping):
            return
        for k, v in obj.items():
            here = "%s.%s" % (path, k) if path else str(k)
            if meta and k in _OUTCOME_KEYS and v is not None:
                diag.append("%s=IGNORED_MARKET_METADATA:%s"
                            % (here, type(v).__name__))
            elif k in _OUTCOME_KEYS and v is not None:
                cls, x = _outcome_class(v)
                diag.append("%s=%s:%s" % (here, cls, type(v).__name__))
                if cls == "BAD":
                    bad = True
                elif cls == "STATED":
                    found.append(x)
            elif isinstance(v, Mapping):
                visit(v, depth + 1, here,
                      meta or k in _MARKET_METADATA_KEYS)
    visit(body, 0, "", False)
    if diag_out is not None:
        diag_out.extend(sorted(diag))
    if diag and str(os.environ.get(OUTCOME_DIAG_ENV) or "").strip() \
            == "REPORT":
        #: stdout + flush, like every other L5_* operator line (the module
        #: logger is not emitted at INFO on the service)
        print("L5_VENUE_OUTCOME_DIAG %s" % ",".join(sorted(diag))[:500],
              flush=True)
    return found, bad


def venue_yes_value(rows: List[Mapping[str, Any]],
                    fills: List[Mapping[str, Any]], *,
                    feed_complete: bool) -> Dict[str, Any]:
    """The market's YES settlement value as the VENUE's own resolution row
    implies it, or None. FAILS CLOSED: any ambiguity returns None, and the
    caller keeps its existing worst case.

    The venue's `afterPosition.realized` is compared against the result the
    fills would give at YES=0 and at YES=1 (with and without the fees, since
    the venue's fee convention on that line is not established). A value is
    returned only when exactly one outcome matches within the tolerance,
    the two outcomes are distinguishable, there is exactly one readable
    resolution row, and no outcome the row states directly contradicts it.
    """
    res = [r for r in rows if _kind(r) in RESOLUTION_KINDS]
    if not res:
        return {"value": None, "state": "ABSENT"}
    if len(res) > 1:
        return {"value": None, "state": "MULTIPLE_ROWS"}
    body = CBA._payload(res[0])
    after = body.get("afterPosition") if isinstance(body, Mapping) else None
    realized = CBA._d(after.get("realized")) \
        if isinstance(after, Mapping) else None
    if realized is None:
        return {"value": None, "state": "UNREADABLE"}
    pos = VB.position_from_fills(fills)
    if not pos["readable"] or pos["sells"] or not fills:
        return {"value": None, "state": "FILLS_UNREADABLE"}
    if abs(pos["up_qty"] - pos["dn_qty"]) <= 2 * RESOLUTION_TOLERANCE:
        return {"value": None, "state": "OUTCOME_INDISTINGUISHABLE"}
    match: List[D] = []
    for v in (D(0), D(1)):
        r = VB.market_result(fills, v, feed_complete=feed_complete)
        if r.get("pnl") is None:
            return {"value": None, "state": "RESULT_INCOMPLETE"}
        cands = (r["pnl"], r["pnl"] + pos["fees"])
        if any(abs(realized - c) <= RESOLUTION_TOLERANCE for c in cands):
            match.append(v)
    if len(match) != 1:
        return {"value": None, "state": "NO_UNIQUE_MATCH" if not match
                else "BOTH_MATCH"}
    stated, bad = _stated_outcome(body)
    if bad or any(x != match[0] for x in stated):
        return {"value": None, "state": "CONFLICTING_SOURCES"}
    return {"value": match[0], "state": "VENUE_RESOLVED"}


def scope(state: Mapping[str, Any]) -> Dict[str, Any]:
    """What a pass covers, read from the ledger. Writes nothing.

    `since` is the last accounting re-anchor, or the attestation's approved
    floor day when there is none: rows settled before it are not in the
    account-wide figure, so neither they nor unbooked markets older than it
    are compared.
    """
    ts = [str(r.get("t")) for r in (state.get("accounting_rebase_log") or [])
          if isinstance(r, Mapping) and r.get("t")]
    since = VCA.parse_time(max(ts)) if ts else None
    if since is None:
        since = VCA.parse_time(VCA.retro_floor_day() + "T00:00:00+00:00")
    retired: Dict[str, Mapping[str, Any]] = {}
    known = set()
    for m, row in (state.get("retired_markets") or {}).items():
        known.add(str(m))
        if not isinstance(row, Mapping):
            continue
        t = VCA.parse_time(row.get("t"))
        if t is not None and since is not None and t >= since:
            retired[str(m)] = row
    for name in ("positions", "leg_cost", "committed"):
        for k in (state.get(name) or {}):
            known.add(str(k).rsplit("|", 1)[0])
    return {"since": since, "retired": retired, "known": known}


def _str(x: Any) -> Any:
    if isinstance(x, D):
        return str(x)
    if isinstance(x, Mapping):
        return {k: _str(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_str(v) for v in x]
    return x


def build(state: Mapping[str, Any], rows_by_market: Mapping[str, List[Any]],
          *, feed_complete: bool, started_at: dt.datetime
          ) -> Dict[str, Any]:
    """Every in-scope market's comparison, and the totals. PURE: reads its
    arguments and returns new objects."""
    sc = scope(state)
    since, retired, known = sc["since"], sc["retired"], sc["known"]
    entries: List[Dict[str, Any]] = []
    skipped = {"RETIRED_AFTER_PASS_STARTED": 0, "UNBOOKED_TOO_RECENT": 0,
               "UNBOOKED_BEFORE_SCOPE": 0}
    for m in sorted(retired):
        row = retired[m]
        rt = VCA.parse_time(row.get("t"))
        if rt is None or rt > started_at:
            #: its fills may be newer than the pass's first page
            skipped["RETIRED_AFTER_PASS_STARTED"] += 1
            continue
        rows = list(rows_by_market.get(m) or ())
        fills, why = normalise(rows, m)
        yv, src = CBA._d(row.get("yes_value")), "LEDGER"
        if row.get("yes_value") is None and why is None:
            vv = venue_yes_value(rows, fills, feed_complete=feed_complete)
            yv, src = vv["value"], vv["state"]
        res = VB.market_result(fills, yv, feed_complete=feed_complete)
        booked = row.get("settlement_pnl")
        cmp_ = VB.compare("unreadable" if booked is None else booked, res)
        at_bound = (row.get("pnl_provenance") == VCA.UPPER_BOUND
                    and not row.get("cost_superseded")
                    and not row.get("venue_cost_attested"))
        entries.append({
            "market": m, "result": res, "comparison": cmp_,
            "ledger": {"up_qty": row.get("up_qty"),
                       "dn_qty": row.get("dn_qty"),
                       "pnl_provenance": row.get("pnl_provenance")},
            "venue_unreadable_reason": why,
            "phantom": VB.phantom(row.get("up_qty"), row.get("dn_qty"), res),
            "path": VB.correction_path(
                cmp_["class"], res, ledger_up=row.get("up_qty"),
                ledger_dn=row.get("dn_qty"), at_bound=at_bound),
            "venue_resolution": resolution_check(rows, res),
            "settlement_value_source": src})
    for m in sorted(rows_by_market):
        if m in known:
            continue
        rows = list(rows_by_market.get(m) or ())
        if not any(_kind(r) in CBA.FILL_KINDS for r in rows):
            continue
        st = VCA.slug_time(m)
        times = [t for t in (VCA.row_time(r) for r in rows) if t is not None]
        ref = st if st is not None else (max(times) if times else None)
        age = UNBOOKED_AGE_S if st is not None else UNBOOKED_AGE_NO_SLUG_S
        if ref is None or (started_at - ref).total_seconds() < age:
            skipped["UNBOOKED_TOO_RECENT"] += 1
            continue
        if since is not None and ref < since:
            skipped["UNBOOKED_BEFORE_SCOPE"] += 1
            continue
        fills, why = normalise(rows, m)
        #: the ledger never saw this market, so it holds no settlement value
        #: for it. A matched pair needs none; anything else is incomplete.
        #: The venue's own resolution row may state it; fail closed.
        vv = (venue_yes_value(rows, fills, feed_complete=feed_complete)
              if why is None else {"value": None, "state": "FILLS_UNREADABLE"})
        res = VB.market_result(fills, vv["value"],
                               feed_complete=feed_complete)
        cmp_ = VB.compare(None, res)
        entries.append({
            "market": m, "result": res, "comparison": cmp_, "ledger": None,
            "venue_unreadable_reason": why, "phantom": None,
            "path": VB.correction_path(cmp_["class"], res),
            "venue_resolution": resolution_check(rows, res),
            "settlement_value_source": vv["state"]})
    summary = VB.summarise(entries)
    resolution: Dict[str, int] = {}
    for e in entries:
        k = e["venue_resolution"]["state"]
        resolution[k] = resolution.get(k, 0) + 1
    summary["venue_resolution_cross_check"] = resolution
    #: WHY a market has no venue figure. Without this a report can say
    #: "41 markets incomplete" and nothing more (the first production pass
    #: did). Counts by reason, and the first few markets of each.
    why_count: Dict[str, int] = {}
    why_first: Dict[str, List[str]] = {}
    for e in entries:
        if (e.get("comparison") or {}).get("class") != "VENUE_INCOMPLETE":
            continue
        rs = list((e.get("result") or {}).get("incomplete_reasons") or ())
        if e.get("venue_unreadable_reason"):
            rs.append(str(e["venue_unreadable_reason"]))
        for r in (sorted(set(str(x)[:60] for x in rs)) or ["NO_REASON_GIVEN"]):
            why_count[r] = why_count.get(r, 0) + 1
            if len(why_first.setdefault(r, [])) < 5:
                why_first[r].append(str(e.get("market")))
    summary["incomplete_by_reason"] = dict(sorted(why_count.items()))
    summary["incomplete_examples"] = {k: why_first[k]
                                      for k in sorted(why_first)[:12]}
    #: the markets whose venue resolution row disagrees with the arithmetic,
    #: by slug and amounts only -- the count alone cannot be acted on.
    dis = []
    for e in entries:
        vr = e.get("venue_resolution") or {}
        if vr.get("state") != "DISAGREES":
            continue
        dis.append({"market": str(e.get("market")),
                    "venue_realized": vr.get("venue_realized"),
                    "venue_pnl": (e.get("result") or {}).get("pnl"),
                    "booked_pnl": (e.get("comparison") or {}
                                   ).get("booked_pnl")})
    summary["resolution_disagrees"] = dis[:MAX_DISAGREES_LISTED]
    summary["resolution_disagrees_omitted"] = max(
        0, len(dis) - MAX_DISAGREES_LISTED)
    summary["skipped"] = skipped
    summary["scope_since"] = None if since is None else since.isoformat()
    return {"summary": summary, "entries": entries}


def small(summary: Mapping[str, Any]) -> Dict[str, Any]:
    """Counts and totals only, for the heartbeat. Never the rows."""
    keys = ("markets", "by_class", "incomplete_by_reason",
            "venue_confirmed_fills",
            "total_cost_usd", "total_fees_usd", "total_payout_usd",
            "venue_pnl_usd", "booked_pnl_usd",
            "upward_difference_pending_usd", "downward_adjustment_usd",
            "settlement_cash", "phantom_positions", "differences_total",
            "as_of", "feed_complete", "pages")
    return {k: summary.get(k) for k in keys if k in summary}


def http_status(exc: Any) -> Optional[int]:
    """The HTTP status a transport exception carries, where it carries one."""
    for obj in (exc, getattr(exc, "response", None)):
        if obj is None:
            continue
        for k in ("status_code", "status", "code"):
            v = getattr(obj, k, None)
            if isinstance(v, int) and 100 <= v <= 599:
                return v
    m = re.search(r"\b([45]\d\d)\b", str(exc)[:200]) if exc else None
    return int(m.group(1)) if m else None


class _Recording:
    """Passes `_get` through unchanged and remembers the last exception, so
    a walk failure can name its HTTP status. Adds no request."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.exc: Optional[BaseException] = None

    def _get(self, path: str) -> Any:
        try:
            return CBA._get(self._inner, path)
        except BaseException as exc:                           # noqa: BLE001
            self.exc = exc
            raise


class Pass:
    """The paced pass. Everything it knows is in memory."""

    def __init__(self) -> None:
        self._walk: Optional[Dict[str, Any]] = None
        self.last: Optional[Dict[str, Any]] = None
        self.last_t: Optional[float] = None
        self.last_step = 0.0
        self.next_allowed = 0.0
        self.last_error: Optional[str] = None
        self.passes = 0
        #: order rows already read in this process: id -> allowlisted fields
        self._order_cache: Dict[str, Dict[str, Any]] = {}
        self._orders: Optional[Dict[str, Any]] = None
        #: wall clock, compared with the ledger's own retirement stamps
        self.wall = lambda: dt.datetime.now(dt.timezone.utc)

    def step(self, store: Any, transport: Any, now: float) -> Dict[str, Any]:
        if mode() != MODE_REPORT:
            return {"idle": MODE_OFF}
        if transport is None:
            return {"idle": "NO_TRANSPORT"}
        if now < self.next_allowed \
                or now - self.last_step < VCA.STEP_INTERVAL_S:
            return {"idle": "PACED"}
        if self._orders is not None:
            self.last_step = now
            return self._read_one_order(transport)
        if self._walk is None:
            if self.last_t is not None and now - self.last_t < REFRESH_S:
                return {"idle": "FRESH"}
            st = getattr(store, "state", None)
            sc = scope(st if isinstance(st, Mapping) else {})
            self._walk = {
                "cursor": None, "pages": 0, "rows": {}, "kept": 0,
                "seen": set(), "overflow": False,
                "started_at": self.wall(),
                "retired": set(sc["retired"]), "known": set(sc["known"]),
                "detail": set(detail_markets())}
        self.last_step = now
        w = self._walk
        rec = _Recording(transport)
        for _ in range(VCA.PAGES_PER_STEP):
            got = CBA.walk_activities(rec, max_pages=w["pages"] + 1,
                                      cursor=w["cursor"], rows=[],
                                      pages_done=w["pages"])
            ended = str(got.get("ended") or "")
            if ended.startswith("error"):
                #: a transport fault says nothing about any market. The walk
                #: keeps its cursor and rows and retries the same page after
                #: the backoff; only repeated faults discard it.
                st_ = http_status(rec.exc)
                self.last_error = ended + (
                    "" if st_ is None else ":HTTP_%d" % st_)
                w["errors"] = int(w.get("errors") or 0) + 1
                w["errors_total"] = int(w.get("errors_total") or 0) + 1
                self.next_allowed = now + VCA.ERROR_BACKOFF_S
                out_ = {"walk_failed": ended, "http_status": st_,
                        "consecutive_errors": w["errors"],
                        "pages_kept": w["pages"]}
                if w["errors"] >= MAX_WALK_ERRORS:
                    self._walk = None
                    out_["walk_discarded"] = True
                else:
                    out_["resumes_at_page"] = w["pages"] + 1
                return out_
            w["errors"] = 0
            w["pages"] = int(got.get("pages") or w["pages"] + 1)
            for r in got.get("rows") or ():
                self._keep(w, r)
            if ended == "eof":
                return self._finish(store, now, True, ended)
            nxt = got.get("next_cursor")
            if ended == "no_cursor" or not nxt or w["pages"] >= MAX_PAGES:
                return self._finish(store, now, False,
                                    ended if ended != "max_pages"
                                    or w["pages"] < MAX_PAGES
                                    else "max_pages_of_pass")
            w["cursor"] = str(nxt)
        return {"walking": {"pages": w["pages"], "rows_kept": w["kept"]}}

    @staticmethod
    def _keep(w: Dict[str, Any], r: Any) -> None:
        if not isinstance(r, Mapping):
            return
        kind = _kind(r)
        if kind not in CBA.FILL_KINDS and kind not in RESOLUTION_KINDS:
            return
        m = CBA._row_market(r)
        if not m:
            return
        if m in w["known"] and m not in w["retired"] \
                and m not in w["detail"]:
            return                      # open, or settled before the scope
        rid = VCA._row_id(r)
        if rid is not None:
            key = (kind, rid)
            if key in w["seen"]:
                return                  # a re-served row is not a new fill
            w["seen"].add(key)
        if w["kept"] >= MAX_ROWS:
            w["overflow"] = True
            return
        w["rows"].setdefault(m, []).append(dict(r))
        w["kept"] += 1

    def _finish(self, store: Any, now: float, eof: bool, ended: str
                ) -> Dict[str, Any]:
        w = self._walk or {}
        self._walk = None
        complete = bool(eof and not w.get("overflow"))
        st = getattr(store, "state", None)
        out = build(st if isinstance(st, Mapping) else {},
                    w.get("rows") or {}, feed_complete=complete,
                    started_at=w["started_at"])
        summary = dict(out["summary"])
        summary.update({"as_of": w["started_at"].isoformat(),
                        "feed_complete": complete,
                        "feed_ended": ended,
                        "rows_overflowed": bool(w.get("overflow")),
                        "walk_errors_survived": int(
                            w.get("errors_total") or 0),
                        "pages": w.get("pages"), "mode": MODE_REPORT})
        self.last = _str(summary)
        self.last_t = now
        self.last_error = None
        self.passes += 1
        details = [detail(m, list((w.get("rows") or {}).get(m) or ()),
                          feed_complete=complete,
                          as_of=w["started_at"].isoformat())
                   for m in sorted(w.get("detail") or ())]
        #: the report's own verdict for each listed market, beside its
        #: rows: class, both figures, the reason when there is no figure.
        by_market = {str(e.get("market")): e for e in out["entries"]}
        for d in details:
            e = by_market.get(str(d.get("market")))
            if e is None:
                d["verdict"] = None
                d["verdict_note"] = ("NOT IN THIS PASS'S COMPARISON (held "
                                     "open by the ledger, outside the "
                                     "scope, or too recent)")
                continue
            c, r = e.get("comparison") or {}, e.get("result") or {}
            d["verdict"] = _str({
                "class": c.get("class"), "booked_pnl": c.get("booked_pnl"),
                "venue_pnl": r.get("pnl"), "difference": c.get("difference"),
                "downward_adjustment": c.get("downward_adjustment"),
                "incomplete_reasons": list(r.get("incomplete_reasons") or ()),
                "venue_unreadable_reason": e.get("venue_unreadable_reason"),
                "ledger": e.get("ledger"), "phantom": e.get("phantom"),
                "path": e.get("path"),
                "venue_resolution": (e.get("venue_resolution") or {}
                                     ).get("state")})
        out = {"report": self.last, "details": details}
        done = self._plan_orders(w)
        if done is not None:
            out["orders"] = done
        return out

    def _plan_orders(self, w: Mapping[str, Any]
                     ) -> Optional[List[Dict[str, Any]]]:
        """Queue the order reads for the listed markets. Returns the
        finished records at once when there is nothing to read."""
        listed = sorted(w.get("detail") or ())
        if not listed:
            return None
        plan: Dict[str, Any] = {"as_of": w["started_at"].isoformat(),
                                "markets": {}, "queue": [], "why": {}}
        budget = ORDERS_MAX_PER_PASS
        for m in listed:
            ids = our_order_ids(list((w.get("rows") or {}).get(m) or ()))
            take = ids[:min(ORDERS_MAX_PER_MARKET, budget)]
            budget -= len(take)
            plan["markets"][m] = {"ids": take,
                                  "omitted": len(ids) - len(take)}
            plan["queue"].extend(i for i in take
                                 if i not in self._order_cache
                                 and i not in plan["queue"])
        self._orders = plan
        if not plan["queue"]:
            return self._orders_done(None)
        return None

    def _read_one_order(self, transport: Any) -> Dict[str, Any]:
        plan = self._orders or {}
        read = getattr(transport, "order", None)
        if not callable(read):
            return {"orders": self._orders_done(
                "NO_ORDER_READ_ON_TRANSPORT")}
        oid = plan["queue"].pop(0)
        try:
            self._order_cache[oid] = order_fields(read(oid))
        except BaseException as exc:                           # noqa: BLE001
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            #: recorded, not cached and not retried in this pass
            plan["why"][oid] = "ORDER_READ_FAILED:%s" % type(exc).__name__
        if plan["queue"]:
            return {"reading_orders": len(plan["queue"])}
        return {"orders": self._orders_done(None)}

    def _orders_done(self, note: Optional[str]) -> List[Dict[str, Any]]:
        plan = self._orders or {"markets": {}}
        self._orders = None
        out = []
        for m in sorted(plan["markets"]):
            rec = plan["markets"][m]
            orders = []
            for oid in rec["ids"]:
                if oid in self._order_cache:
                    orders.append({"venue_order_id": oid,
                                   "fields": dict(self._order_cache[oid])})
                else:
                    orders.append({"venue_order_id": oid, "fields": None,
                                   "error": (plan.get("why") or {}).get(
                                       oid, note or "NOT_READ")})
            out.append({
                "market": m, "as_of": plan.get("as_of"),
                "orders": orders, "orders_omitted": rec["omitted"],
                "note": note if note else (
                    None if orders else
                    "NO ORDER ID OF OURS ON THIS MARKET'S VENUE ROWS"),
                "labels": ("READ-ONLY. The venue's own order rows for the "
                           "order ids on OUR executions, an allowlist of "
                           "fields, verbatim. Nothing is attributed and "
                           "nothing was written.")})
        return out

    def lines(self) -> Dict[str, Any]:
        """The small block for the heartbeat and the account-risk record."""
        md = mode()
        if md != MODE_REPORT:
            return {"state": MODE_OFF, "applied": False}
        w = self._walk
        out: Dict[str, Any] = {
            "state": MODE_REPORT, "applied": False,
            "passes_completed": self.passes,
            "walking_pages": None if w is None else int(w["pages"]),
            "walk_consecutive_errors": None if w is None
            else int(w.get("errors") or 0),
            "last_error": self.last_error,
            "summary": None if self.last is None else small(self.last),
            "labels": ("REPORT ONLY. The venue's executions beside the "
                       "ledger's booked results; nothing is applied and no "
                       "gate reads this. Settled arithmetic on confirmed "
                       "fills, not realized cash.")}
        return out
