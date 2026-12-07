"""The account's non-trade cash rows, row by row. GET only. Once.

WHY. The account reconciliation (scripts/pmus_account_reconcile_readonly.py)
counted the venue's non-trade activity rows -- transfers, deposits,
withdrawals, referral bonuses, taker-fee rebates -- and summed them by
type, but never printed the rows. Without each row's time and signed
amount, "opening cash + flows = closing cash" cannot be closed from the
ledger's cash anchor: what arrived AFTER the anchor is unknown. This run
prints every such row and evaluates that identity with explicit terms.

WHAT IT PRINTS. Per non-trade row: the venue's type, the row's id, its
time, the amount exactly as served (sign included), status, a sanitised
payment-method label, the taxonomy class below and whether it falls after
the anchor. Per earnings row: id, program, market, status, amount, time.
Then the identity. Never a header, a key or a signature (`redact`), and
no free-text field of a row: only the listed fields, each length-capped.

TAXONOMY (owner, issue #251). Four classes, never merged:
  EXTERNAL_CAPITAL      deposits and withdrawals
  INTERNAL_TRANSFER     ACTIVITY_TYPE_TRANSFER; what each one IS is not
                        established until its row is read (a reward payout
                        arrives as one). Matched below against the paid
                        earnings rows; whatever is not matched stays
                        UNEXPLAINED, it is not assumed to be either.
  PROMOTIONAL_BONUS     referral bonuses
  STRATEGY_INCENTIVE    rebate rows, and transfers matched to a PAID
                        earnings row
Nothing here changes any risk figure: it is a report.

GET ONLY, BOUNDED, ONE SHOT. The reader is the reconciliation's `Reader`
(raises on any method but GET before a byte is sent, over
`pmus_auth.ReadOnlyTransport`, which refuses again), never faster than one
signed request per 1.1 s, and never more than 600 requests whatever the
environment says. It prints, returns 0 and does not loop: the host
service's restart policy must be NEVER.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sys
from collections import Counter
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional

import scripts.pmus_account_reconcile_readonly as R
from src import pmus_auth as Q1

#: no environment value can raise the total above this
HARD_REQUEST_CEILING = 600
MAX_REQUESTS_ENV = "CASH_AUDIT_MAX_REQUESTS"
MAX_PAGES_ENV = "CASH_AUDIT_MAX_PAGES"
DEFAULT_MAX_PAGES = 500

#: the ledger's flat cash anchor (accounting_rebase_log, 2026-11-16); the
#: environment may restate it, and the run prints which it used
ANCHOR_UTC_ENV = "CASH_AUDIT_ANCHOR_UTC"
ANCHOR_CASH_ENV = "CASH_AUDIT_ANCHOR_CASH_USD"
DEFAULT_ANCHOR_UTC = "2026-11-16T00:11:52+00:00"
DEFAULT_ANCHOR_CASH = "338.3456"

EXTERNAL_CAPITAL = "EXTERNAL_CAPITAL"
INTERNAL_TRANSFER = "INTERNAL_TRANSFER"
PROMOTIONAL_BONUS = "PROMOTIONAL_BONUS"
STRATEGY_INCENTIVE = "STRATEGY_INCENTIVE"
UNCLASSIFIED = "UNCLASSIFIED"
CLASS_OF = {
    "ACTIVITY_TYPE_ACCOUNT_DEPOSIT": EXTERNAL_CAPITAL,
    "ACTIVITY_TYPE_ACCOUNT_WITHDRAWAL": EXTERNAL_CAPITAL,
    "ACTIVITY_TYPE_TRANSFER": INTERNAL_TRANSFER,
    "ACTIVITY_TYPE_REFERRAL_BONUS": PROMOTIONAL_BONUS,
    "ACTIVITY_TYPE_TAKER_FEE_REBATE": STRATEGY_INCENTIVE,
    "ACTIVITY_TYPE_MAKER_FEE_REBATE": STRATEGY_INCENTIVE,
}
TRADING_TYPES = ("ACTIVITY_TYPE_TRADE", "ACTIVITY_TYPE_POSITION_RESOLUTION")
PAID = ("PAID",)
ROWS_PER_LINE = 20
#: the balance field taken as cash, first present wins; the run names it
CASH_FIELDS = ("currentBalance", "cashBalance", "balance", "cash")
_LABEL = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")


def label(v: Any) -> Optional[str]:
    """An enum-like value verbatim; anything else is withheld, not echoed."""
    if v in (None, ""):
        return None
    s = str(v)
    return s if _LABEL.match(s) else "[WITHHELD]"


def when(v: Any) -> Optional[dt.datetime]:
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else None


def cash_row(row: Mapping[str, Any], anchor: dt.datetime) -> Dict[str, Any]:
    typ = str(row.get("type"))
    chg = row.get("accountBalanceChange")
    chg = chg if isinstance(chg, Mapping) else {}
    amt = R.dec(chg.get("amount"))
    t = R._row_time(row)
    at = when(t)
    return {
        "type": label(typ), "class": CLASS_OF.get(typ, UNCLASSIFIED),
        "id": label(chg.get("transactionId") or chg.get("id")
                    or row.get("id")),
        "time": label(t),
        "amount_as_served": None if amt is None else str(amt),
        "status": label(chg.get("status")),
        "payment_method": label(chg.get("paymentMethod")),
        "after_anchor": None if at is None else bool(at > anchor),
        #: names only, so an unexpected schema is seen without its values
        "fields_present": sorted(str(k)[:40] for k in chg)[:30]}


def earning_row(row: Mapping[str, Any]) -> Dict[str, Any]:
    amt = R.dec(row.get("reward"))
    if amt is None:
        amt = R.dec(row.get("amount"))
    return {"id": label(row.get("id") or row.get("earningId")),
            "program": label(row.get("programType") or row.get("programId")),
            "market": label(row.get("marketSlug")),
            "status": label(str(row.get("status") or "").upper() or None),
            "amount": None if amt is None else str(amt),
            "time": label(R._row_time(row))}


def match_transfers(cash: List[Mapping[str, Any]],
                    earnings: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """Which transfer rows a PAID earnings total explains. A transfer is
    matched only as part of an exact total: the sum of ALL counted transfer
    amounts against the sum of ALL paid earnings. Anything short of an
    exact match leaves the difference UNEXPLAINED; no row is guessed."""
    tr = [D(r["amount_as_served"]) for r in cash
          if r["class"] == INTERNAL_TRANSFER
          and r["amount_as_served"] is not None]
    paid = [D(e["amount"]) for e in earnings
            if e["status"] in PAID and e["amount"] is not None]
    t, p = sum(tr, D(0)), sum(paid, D(0))
    single = Counter(paid)
    one_to_one = 0
    for a in tr:
        if single.get(a, 0) > 0:
            single[a] -= 1
            one_to_one += 1
    return {"transfer_rows": len(tr), "transfers_signed_sum_usd": str(t),
            "paid_earnings_rows": len(paid), "paid_earnings_usd": str(p),
            "transfers_minus_paid_earnings_usd": str(t - p),
            "transfer_rows_equal_to_one_paid_earning": one_to_one,
            "explained": bool(tr) and t == p,
            "labels": ("a transfer equal to one paid earning is a count, "
                       "not an attribution; only an exact total match is "
                       "reported as explained.")}


def identity(*, cash: List[Mapping[str, Any]], anchor_cash: D,
             closing_cash: Optional[D], ledger_lifetime: Optional[D],
             feed_complete: bool) -> Dict[str, Any]:
    """opening cash + non-trade flows since the anchor + trading cash since
    the anchor = closing cash. The first two and the last are read here;
    the trading term is what must balance it, and it is set beside the
    ledger's booked lifetime figure so the gap is explicit."""
    by: Dict[str, D] = {}
    undated = unread = 0
    for r in cash:
        if r["amount_as_served"] is None:
            unread += 1
            continue
        if r["after_anchor"] is None:
            undated += 1
            continue
        if r["after_anchor"]:
            by[r["class"]] = by.get(r["class"], D(0)) \
                + D(r["amount_as_served"])
    flows = sum(by.values(), D(0))
    out: Dict[str, Any] = {
        "opening_cash_usd": str(anchor_cash),
        "non_trade_flows_since_anchor_usd": str(flows),
        "non_trade_flows_since_anchor_by_class": {
            k: str(v) for k, v in sorted(by.items())},
        "rows_without_a_time": undated, "rows_without_an_amount": unread,
        "closing_cash_usd": None if closing_cash is None
        else str(closing_cash),
        "ledger_booked_lifetime_usd": None if ledger_lifetime is None
        else str(ledger_lifetime),
        "evaluated": False, "sign_convention": (
            "amounts are summed with the sign the venue served; the rows "
            "above show each one, so a withdrawal or outgoing transfer "
            "served unsigned is visible and is corrected by hand, not here")}
    why = ("FEED_NOT_COMPLETE" if not feed_complete else
           "ROWS_UNREADABLE" if undated or unread else
           "CLOSING_CASH_UNAVAILABLE" if closing_cash is None else None)
    if why:
        return dict(out, why=why)
    implied = closing_cash - anchor_cash - flows
    out.update(evaluated=True, why=None,
               implied_trading_cash_since_anchor_usd=str(implied))
    if ledger_lifetime is not None:
        out["implied_minus_ledger_booked_usd"] = str(implied - ledger_lifetime)
        out["reading"] = (
            "implied_minus_ledger_booked is cash the booked ledger does "
            "not explain. It is made of: cash now in open positions and "
            "resting buys (negative; the POSITIONS and OPEN_ORDERS lines "
            "of this run), unbooked settled results (the venue-basis "
            "differences), and any residual. Negative beyond the first "
            "two is an unbooked LOSS and stays reserved; positive is not "
            "credited to any limit by this report.")
    return out


def closing_cash_of(bal: Mapping[str, Any]) -> Optional[D]:
    """The venue's cash figure, only when the balance row names exactly one
    obvious cash field; otherwise None and the row is read by a person."""
    rows = bal.get("balances") if isinstance(bal, Mapping) else None
    if not isinstance(rows, list) or len(rows) != 1:
        return None
    for k in CASH_FIELDS:
        if rows[0].get(k) is not None:
            return R.dec(rows[0][k])
    return None


def closing_cash_field(bal: Mapping[str, Any]) -> Optional[str]:
    rows = bal.get("balances") if isinstance(bal, Mapping) else None
    if not isinstance(rows, list) or len(rows) != 1:
        return None
    return next((k for k in CASH_FIELDS if rows[0].get(k) is not None), None)


def _cap(env: Mapping[str, str]) -> int:
    return min(HARD_REQUEST_CEILING, R._int_env(
        env, MAX_REQUESTS_ENV, HARD_REQUEST_CEILING))


def run(*, reader: R.Reader, env: Mapping[str, str],
        internal: Optional[Callable[[str], Any]] = None,
        out: Callable[[str], None] = print) -> Dict[str, Any]:
    pages = R._int_env(env, MAX_PAGES_ENV, DEFAULT_MAX_PAGES)
    anchor = when(env.get(ANCHOR_UTC_ENV) or DEFAULT_ANCHOR_UTC) \
        or when(DEFAULT_ANCHOR_UTC)
    anchor_cash = R.dec(env.get(ANCHOR_CASH_ENV)) or D(DEFAULT_ANCHOR_CASH)
    R.emit("PMUS_CASH_AUDIT_START", {
        "utc": R.utc_now(), "methods": ["GET"],
        "venue_routes": [R.ROUTE_BALANCES, R.ROUTE_POSITIONS,
                         R.ROUTE_OPEN_ORDERS, R.ROUTE_ACTIVITIES,
                         R.ROUTE_EARNINGS],
        "max_venue_requests": reader.cap, "min_gap_s": reader.min_gap_s,
        "max_pages_per_walk": pages, "anchor_utc": anchor.isoformat(),
        "anchor_cash_usd": str(anchor_cash)}, out)

    bal = R.balances_section(reader.get(R.ROUTE_BALANCES))
    R.emit("PMUS_CASH_AUDIT_BALANCES", bal, out)
    pos = R.positions_section(
        R.walk(reader, R.ROUTE_POSITIONS, ("positions",), pages))
    R._chunks("PMUS_CASH_AUDIT_POSITIONS", pos, out)
    orders = R.open_orders_section(
        R.walk(reader, R.ROUTE_OPEN_ORDERS, ("orders",), pages))
    R._chunks("PMUS_CASH_AUDIT_OPEN_ORDERS", orders, out)

    w = R.walk(reader, R.ROUTE_ACTIVITIES, ("activities",), pages)
    types = Counter(str(r.get("type")) for r in w["rows"])
    cash = [cash_row(r, anchor) for r in w["rows"]
            if isinstance(r.get("accountBalanceChange"), Mapping)
            or str(r.get("type")) not in TRADING_TYPES]
    R.emit("PMUS_CASH_AUDIT_FEED", {
        "source_route": R.ROUTE_ACTIVITIES, "read_utc": w["read_utc"],
        "complete": w["complete"], "ended": w["ended"],
        "walk_error": w["error"], "pages": w["pages"],
        "rows": len(w["rows"]), "types": {
            (label(k) or "?"): n for k, n in sorted(types.items())},
        "non_trade_rows": len(cash),
        "oldest_time": R._row_time(w["rows"][-1]) if w["rows"] else None,
        "newest_time": R._row_time(w["rows"][0]) if w["rows"] else None}, out)
    for i, r in enumerate(cash):
        R.emit("PMUS_CASH_AUDIT_ROW", dict(r, n=i + 1, of=len(cash)), out)

    ew = R.walk(reader, R.ROUTE_EARNINGS,
                ("earnings", "rewards", "data", "items", "results"), pages)
    earn = [earning_row(r) for r in ew["rows"]]
    for i in range(0, len(earn), ROWS_PER_LINE):
        R.emit("PMUS_CASH_AUDIT_EARNINGS", {
            "from": i + 1, "of": len(earn),
            "rows": earn[i:i + ROWS_PER_LINE]}, out)
    R.emit("PMUS_CASH_AUDIT_EARNINGS_FEED", {
        "source_route": R.ROUTE_EARNINGS, "complete": ew["complete"],
        "ended": ew["ended"], "walk_error": ew["error"],
        "pages": ew["pages"], "rows": len(earn),
        "by_status": dict(Counter(str(e["status"]) for e in earn))}, out)
    match = match_transfers(cash, earn)
    if not (w["complete"] and ew["complete"]):
        match = dict(match, explained=False, partial=True)
    R.emit("PMUS_CASH_AUDIT_TRANSFERS_VS_REWARDS", match, out)

    url = str(env.get(R.RISK_URL_ENV) or "").strip()
    ledger = R.ledger_section(R.internal_get(url, opener=internal)
                              if url else None)
    ident = identity(
        cash=cash, anchor_cash=anchor_cash,
        closing_cash=closing_cash_of(bal),
        ledger_lifetime=R.dec(ledger.get("lifetime_realized_usd"))
        if ledger.get("kind") == R.LEDGER else None,
        feed_complete=bool(w["complete"]))
    ident["closing_cash_field"] = closing_cash_field(bal)
    ident["ledger_document_as_of_utc"] = ledger.get("document_as_of_utc")
    R.emit("PMUS_CASH_AUDIT_IDENTITY", ident, out)
    summary = {"utc": R.utc_now(), "venue_requests_sent": reader.sent,
               "max_venue_requests": reader.cap,
               "non_trade_rows": len(cash), "earnings_rows": len(earn),
               "activities_complete": bool(w["complete"]),
               "earnings_complete": bool(ew["complete"]),
               "identity_evaluated": ident["evaluated"],
               "labels": ("READ-ONLY. GET only. Nothing was placed, "
                          "cancelled, claimed or written. No risk figure "
                          "is changed by this report.")}
    R.emit("PMUS_CASH_AUDIT_SUMMARY", summary, out)
    return {"cash": cash, "earnings": earn, "match": match,
            "identity": ident, "summary": summary}


def main() -> int:
    try:
        if not Q1.has_credentials():
            R.emit("PMUS_CASH_AUDIT_SUMMARY", {"refused": "NO_CREDENTIALS",
                                               "utc": R.utc_now()})
            return 0
        run(reader=R.Reader(cap=_cap(os.environ)), env=os.environ)
    except Exception as exc:                                   # noqa: BLE001
        R.emit("PMUS_CASH_AUDIT_ERROR", {"error": type(exc).__name__,
                                         "detail": str(exc)[:200]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
