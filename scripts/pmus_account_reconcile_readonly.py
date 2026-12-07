"""One read-only reconciliation of the shared PMUS account. GET only. Once.

WHAT IT ANSWERS, for the Polymarket US account the sports lane and the BTC5m
lane share: balances, positions, open orders, settled trading P&L, confirmed
rewards, rebates and fees (each separately), the BTC5m lifetime loss ceiling
with its components, and the risk headroom each lane has.

TWO KINDS OF FIGURE, NEVER MIXED. Every section says which it is.

  VENUE_REPORTED   read from the venue in this run, over a signed GET
                   through `pmus_auth.ReadOnlyTransport`.
  LEDGER_DERIVED   read from the account-risk document the l5-pmus-live
                   service publishes on the private network. It is that
                   service's durable ledger talking, not the venue.
  UNAVAILABLE      could not be obtained here, with the reason. Never a
                   zero, never an estimate.

WHAT IT CANNOT REACH, said once here and again in the report: the BTC5m
lane's own settled history (its `btc5m_lifetime_losses_added_usd`) and the
sports lane's own campaign/daily stops live on those services' volumes and
are served by no HTTP endpoint. They are UNAVAILABLE in this run.

GET ONLY, IN CODE. `Reader` raises PermissionError on any other method
before a byte is sent, and the only signed transport in the image is
`pmus_auth.ReadOnlyTransport`, which refuses the same thing again. No
order-placing module is imported, and the image does not contain one.

BOUNDED. At most one signed request per `MIN_GAP_S` (1.1 s), and a hard cap
on the total; a read refused by the cap is reported as such. It prints its
report, returns 0 and does not loop: the host service's restart policy must
be NEVER.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional

from scripts.pmus_readonly_recovery import redact
from src import l5_realized_bridge as BRIDGE
from src import l5_series_registry as SERIES
from src import pmus_auth as Q1

VENUE = "VENUE_REPORTED"
LEDGER = "LEDGER_DERIVED"
UNAVAILABLE = "UNAVAILABLE"

#: never faster than this between two venue requests
MIN_GAP_S = 1.1
#: no environment value can raise the total above this
HARD_REQUEST_CEILING = 1500
MAX_REQUESTS_ENV = "RECON_MAX_REQUESTS"
DEFAULT_MAX_REQUESTS = 600
MAX_PAGES_ENV = "RECON_MAX_PAGES"
DEFAULT_MAX_PAGES = 500

ROUTE_BALANCES = "/v1/account/balances"
ROUTE_POSITIONS = "/v1/portfolio/positions"
ROUTE_OPEN_ORDERS = "/v1/orders/open"
ROUTE_ACTIVITIES = "/v1/portfolio/activities"
ROUTE_EARNINGS = "/v1/incentives/earnings"
VENUE_ROUTES = (ROUTE_BALANCES, ROUTE_POSITIONS, ROUTE_OPEN_ORDERS,
                ROUTE_ACTIVITIES, ROUTE_EARNINGS)

#: the document both lanes already read; same variable name they use
RISK_URL_ENV = "L5_ACCOUNT_RISK_URL"
INTERNAL_SUFFIX = ".railway.internal"
INTERNAL_MAX_REQUESTS = 2

#: optional, operator-supplied from the BTC5m lane's own log line. Reported
#: under its own label and never called a reading of this run.
BTC5M_ADD_ENV = "RECON_BTC5M_LIFETIME_ADD_USD"
BTC5M_ADD_AS_OF_ENV = "RECON_BTC5M_LIFETIME_ADD_AS_OF_UTC"

CURSOR_PARAMS = ("cursor", "nextCursor", "pageToken", "page_token",
                 "next_cursor")
ROWS_PER_LINE = 20


class RequestCapExceeded(RuntimeError):
    pass


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def dec(v: Any) -> Optional[D]:
    if isinstance(v, Mapping):
        v = v.get("value", v.get("amount"))
    if v is None or v == "":
        return None
    try:
        d = D(str(v))
    except Exception:                                          # noqa: BLE001
        return None
    return d if d.is_finite() else None


def emit(label: str, obj: Mapping[str, Any],
         out: Callable[[str], None] = print) -> None:
    out("%s %s" % (label, redact(json.dumps(obj, sort_keys=True,
                                            default=str))))


def unavailable(reason: str, **kw: Any) -> Dict[str, Any]:
    return dict(kw, kind=UNAVAILABLE, reason=reason)


class Reader:
    """Paced, capped, GET-only access to the venue."""

    def __init__(self, transport: Any = None, *, cap: int,
                 min_gap_s: float = MIN_GAP_S,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.transport = transport or Q1.ReadOnlyTransport()
        self.cap = max(0, min(int(cap), HARD_REQUEST_CEILING))
        self.min_gap_s = max(float(min_gap_s), MIN_GAP_S)
        self.sent = 0
        self._sleep, self._clock, self._last = sleep, clock, None

    def request(self, method: str, path: str) -> Any:
        if str(method).upper() != "GET":
            raise PermissionError("%s %s refused: this run only reads"
                                  % (method, path.split("?", 1)[0]))
        if self.sent >= self.cap:
            raise RequestCapExceeded("request cap %d reached" % self.cap)
        if self._last is not None:
            wait = self.min_gap_s - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self.sent += 1
        self._last = self._clock()
        return self.transport.request("GET", path, None, Q1.API)

    def get(self, path: str) -> Dict[str, Any]:
        """One read and whatever came back. Never raises."""
        res = {"route": path.split("?", 1)[0], "read_utc": utc_now()}
        try:
            return dict(res, ok=True, body=self.request("GET", path))
        except RequestCapExceeded:
            return dict(res, ok=False, error="REQUEST_CAP_REACHED")
        except urllib.error.HTTPError as exc:
            return dict(res, ok=False, error="HTTP_%s" % exc.code)
        except Exception as exc:                               # noqa: BLE001
            return dict(res, ok=False, error=type(exc).__name__)


def rows_of(resp: Any, keys: tuple) -> Optional[List[dict]]:
    """The row list under the first key present; None when there is none."""
    if isinstance(resp, list):
        return [dict(r) for r in resp if isinstance(r, Mapping)]
    if not isinstance(resp, Mapping):
        return None
    for key in keys:
        rows = resp.get(key)
        if isinstance(rows, Mapping):
            return [{"marketSlug": k, **v} for k, v in rows.items()
                    if isinstance(v, Mapping)]
        if isinstance(rows, list):
            return [dict(r) for r in rows if isinstance(r, Mapping)]
    return None


def walk(reader: Reader, route: str, keys: tuple, max_pages: int
         ) -> Dict[str, Any]:
    """Every row behind `route`, following the venue's cursor to its end.

    `complete` is True only when the feed itself ran out. A walk stopped by
    the page cap, the request cap or a failed read says so, because a row
    missing from a partial walk proves nothing.
    """
    first = reader.get(route)
    out = {"route": route, "read_utc": first["read_utc"], "pages": 0,
           "rows": [], "ended": None, "complete": False, "error": None}
    if not first["ok"]:
        return dict(out, ended="error", error=first["error"])
    resp, param = first["body"], None
    out["first_body"] = resp
    while True:
        page = rows_of(resp, keys)
        if page is None:
            return dict(out, ended="error", error="ROWS_KEY_NOT_FOUND",
                        top_level_keys=sorted(resp) if isinstance(
                            resp, Mapping) else type(resp).__name__)
        out["pages"] += 1
        out["rows"].extend(page)
        eof = bool(resp.get("eof")) if isinstance(resp, Mapping) else True
        cursor = resp.get("nextCursor") if isinstance(resp, Mapping) else None
        if eof or not cursor or not page:
            out["ended"] = ("eof" if eof else
                            "no_cursor" if not cursor else "empty_page")
            return dict(out, complete=True)
        if out["pages"] >= max_pages:
            return dict(out, ended="max_pages")
        nxt = None
        for name in ([param] if param else list(CURSOR_PARAMS)):
            got = reader.get("%s?%s=%s" % (route, name, urllib.parse.quote(
                str(cursor), safe="")))
            if not got["ok"]:
                # a failed read is not a wrong parameter name
                return dict(out, ended="error", error=got["error"])
            cand = rows_of(got["body"], keys)
            # a venue that ignores an unknown parameter serves page one
            # again; following that would never end
            if cand is not None and not (cand and cand[0] == page[0]):
                nxt, param = got["body"], name
                break
        if nxt is None:
            return dict(out, ended="cursor_param_unknown")
        resp = nxt


# ------------------------------------------------------------ venue facts

def balances_section(res: Mapping[str, Any]) -> Dict[str, Any]:
    head = {"source_route": ROUTE_BALANCES, "read_utc": res["read_utc"]}
    if not res["ok"]:
        return unavailable(res["error"], **head)
    body = res["body"]
    raw = body.get("balances") if isinstance(body, Mapping) else None
    entries = raw if isinstance(raw, list) else [raw if isinstance(
        raw, Mapping) else body]
    rows = []
    for e in entries:
        if not isinstance(e, Mapping):
            continue
        row = {}
        for k, v in sorted(e.items()):
            if k.lower() in ("currency", "asset"):
                row[k] = str(v) if str(v).isalnum() and len(str(v)) <= 6 \
                    else "[UNEXPECTED]"
            elif dec(v) is not None and not isinstance(v, bool):
                row[k] = str(dec(v))
        rows.append(row)
    if not any(rows):
        return unavailable("NO_NUMERIC_BALANCE_FIELDS", **head)
    return dict(head, kind=VENUE, balances=rows, labels=(
        "every numeric field the venue served, verbatim. Cash and equity "
        "are whichever of these the venue names so; nothing is computed."))


def _slug(row: Mapping[str, Any]) -> str:
    return str(row.get("marketSlug") or row.get("market") or "")


def positions_section(w: Mapping[str, Any]) -> Dict[str, Any]:
    head = {"source_route": ROUTE_POSITIONS, "read_utc": w["read_utc"]}
    if w["error"]:
        return unavailable(w["error"], **head)
    rows = []
    for p in w["rows"]:
        row = {"marketSlug": _slug(p)}
        for k, v in sorted(p.items()):
            if k != "marketSlug" and dec(v) is not None \
                    and not isinstance(v, bool):
                row[k] = str(dec(v))
        rows.append(row)
    avail = rows_of(w.get("first_body"), ("availablePositions",)) or []
    return dict(head, kind=VENUE, count=len(rows), rows=rows,
                complete=w["complete"], ended=w["ended"],
                available_positions_count=len(avail))


def order_notional(o: Mapping[str, Any]) -> Optional[D]:
    """What a resting BUY can still cost. The venue quotes every price in
    long terms, so a short buy costs 1 - price. None for anything else."""
    qty, px = dec(o.get("leavesQuantity")), dec(o.get("price"))
    intent = str(o.get("intent") or "")
    if qty is None or px is None:
        return None
    if intent == "ORDER_INTENT_BUY_LONG":
        return qty * px
    if intent == "ORDER_INTENT_BUY_SHORT":
        return qty * (D(1) - px)
    return None


def open_orders_section(w: Mapping[str, Any]) -> Dict[str, Any]:
    head = {"source_route": ROUTE_OPEN_ORDERS, "read_utc": w["read_utc"]}
    if w["error"]:
        return unavailable(w["error"], **head)
    rows, total, unpriced = [], D(0), 0
    for o in w["rows"]:
        n = order_notional(o)
        if n is None:
            unpriced += 1
        else:
            total += n
        rows.append({"id": o.get("id"), "marketSlug": _slug(o),
                     "intent": o.get("intent"), "state": o.get("state"),
                     "price": None if dec(o.get("price")) is None
                     else str(dec(o.get("price"))),
                     "leavesQuantity": o.get("leavesQuantity"),
                     "cumQuantity": o.get("cumQuantity"),
                     "manualOrderIndicator": o.get("manualOrderIndicator"),
                     "insertTime": o.get("insertTime") or o.get("createTime"),
                     "resting_buy_notional_usd": None if n is None
                     else str(n)})
    return dict(head, kind=VENUE, count=len(rows), rows=rows,
                complete=w["complete"], ended=w["ended"],
                resting_buy_notional_usd=str(total),
                orders_without_a_buy_notional=unpriced, labels=(
                    "rows are the venue's. resting_buy_notional_usd is "
                    "arithmetic on them (leaves x own-terms price) for the "
                    "WHOLE account: the venue does not say whose an order "
                    "is."))


def _commission(ex: Any) -> D:
    if not isinstance(ex, Mapping):
        return D(0)
    return dec(ex.get("commissionNotionalCollected")) or D(0)


def series_of(slug: str) -> str:
    for s in SERIES.REGISTRY:
        if slug.startswith(s.prefix):
            return s.strategy
    return "OTHER"


def _row_time(row: Mapping[str, Any]) -> Optional[str]:
    for k in ("createTime", "updateTime", "time", "timestamp"):
        if row.get(k):
            return str(row[k])
    for v in row.values():
        if isinstance(v, Mapping) and v.get("createTime"):
            return str(v["createTime"])
    return None


def activities_section(w: Mapping[str, Any]) -> Dict[str, Any]:
    """Settled trading P&L, fees and rebates as the venue's own rows state
    them. Our side of a trade is the execution `isAggressor` names; a
    NEGATIVE commission there is money the venue paid us (a rebate)."""
    head = {"source_route": ROUTE_ACTIVITIES, "read_utc": w["read_utc"]}
    if w["error"] and not w["rows"]:
        return unavailable(w["error"], **head)
    types: Counter = Counter()

    def z() -> Dict[str, Any]:
        return {"trades": 0, "realized_pnl_usd": D(0),
                "trades_without_realized_pnl": 0}
    by_series: Dict[str, Dict[str, Any]] = {}
    fee = {"maker_rebates_credited_usd": D(0),
           "taker_rebates_credited_usd": D(0),
           "maker_fees_charged_usd": D(0), "taker_fees_charged_usd": D(0)}
    res_n, res_pnl, res_with = 0, D(0), 0
    cash: Dict[str, Dict[str, Any]] = {}
    for row in w["rows"]:
        typ = str(row.get("type"))
        types[typ] += 1
        tr = row.get("trade")
        if isinstance(tr, Mapping):
            b = by_series.setdefault(series_of(_slug(tr)), z())
            b["trades"] += 1
            pnl = dec(tr.get("realizedPnl"))
            if pnl is None:
                b["trades_without_realized_pnl"] += 1
            else:
                b["realized_pnl_usd"] += pnl
            taker = bool(tr.get("isAggressor"))
            ours = _commission(tr.get("aggressorExecution" if taker
                                      else "passiveExecution"))
            role = "taker" if taker else "maker"
            if ours < 0:
                fee["%s_rebates_credited_usd" % role] += -ours
            else:
                fee["%s_fees_charged_usd" % role] += ours
        pr = row.get("positionResolution")
        if isinstance(pr, Mapping):
            res_n += 1
            pnl = dec(pr.get("realizedPnl"))
            if pnl is not None:
                res_pnl, res_with = res_pnl + pnl, res_with + 1
        chg = row.get("accountBalanceChange")
        if isinstance(chg, Mapping):
            c = cash.setdefault(typ, {"n": 0, "usd": D(0)})
            c["n"] += 1
            c["usd"] += dec(chg.get("amount")) or D(0)
    total = sum((b["realized_pnl_usd"] for b in by_series.values()), D(0))
    missing = sum(b["trades_without_realized_pnl"] for b in by_series.values())
    return dict(
        head, kind=VENUE, complete=w["complete"], ended=w["ended"],
        walk_error=w["error"], pages=w["pages"], rows=len(w["rows"]),
        oldest_time=_row_time(w["rows"][-1]) if w["rows"] else None,
        newest_time=_row_time(w["rows"][0]) if w["rows"] else None,
        types=dict(types),
        settled_trading_pnl={
            "trade_realized_pnl_usd": str(total),
            "trades_without_realized_pnl": missing,
            "by_series": {k: {"trades": v["trades"],
                              "realized_pnl_usd": str(v["realized_pnl_usd"]),
                              "trades_without_realized_pnl":
                                  v["trades_without_realized_pnl"]}
                          for k, v in sorted(by_series.items())},
            "position_resolution_rows": res_n,
            "position_resolution_rows_with_realized_pnl": res_with,
            "position_resolution_realized_pnl_usd": str(res_pnl),
            "labels": ("sums of the venue's own realizedPnl fields, trade "
                       "rows and resolution rows kept APART and not added: "
                       "whether the venue repeats a result in both is not "
                       "established here. by_series is the market's series, "
                       "NOT the lane: the account is shared and a series "
                       "can be traded by hand.")},
        fees={k: str(v) for k, v in fee.items()},
        fees_labels=("the venue's commissionNotionalCollected on OUR side "
                     "of each trade. Rebates and fees are separate figures "
                     "and neither is inside the P&L above by assumption."),
        cash_movements={k: {"n": v["n"], "usd": str(v["usd"])}
                        for k, v in sorted(cash.items())},
        coverage=("the whole feed" if w["complete"] else
                  "PARTIAL: the walk stopped at %s. Every total above "
                  "covers only rows back to oldest_time." % w["ended"]))


def rewards_section(w: Mapping[str, Any]) -> Dict[str, Any]:
    head = {"source_route": ROUTE_EARNINGS, "read_utc": w["read_utc"]}
    if w["error"] and not w["rows"]:
        return unavailable(w["error"], **head)
    split = BRIDGE.rewards_by_status(w["rows"])
    return dict(head, kind=VENUE, complete=w["complete"], ended=w["ended"],
                walk_error=w["error"], rows=len(w["rows"]),
                confirmed_credited_usd=split["credited_usd"],
                not_credited_usd=split["accrued_but_not_credited_usd"],
                by_status=split["by_status"],
                by_program=dict(Counter(str(
                    r.get("programType") or r.get("programId") or "?")
                    for r in w["rows"])),
                labels=("only a row whose status says the venue PAID is "
                        "confirmed; every other status is not money."))


# -------------------------------------------------------- durable ledgers

def internal_get(url: str, *, opener: Optional[Callable[[str], Any]] = None
                 ) -> Dict[str, Any]:
    """One unsigned GET to another service's read endpoint on the private
    network. Refuses any host that is not a private one: no credential is
    ever attached, and nothing leaves the project."""
    res = {"read_utc": utc_now()}
    try:
        u = urllib.parse.urlsplit(url)
        if u.scheme != "http" or not (u.hostname or "").endswith(
                INTERNAL_SUFFIX):
            return dict(res, ok=False, error="NOT_A_PRIVATE_NETWORK_URL")
        res["path"] = u.path
        if opener is not None:
            return dict(res, ok=True, body=opener(url))
        req = urllib.request.Request(url, data=None, method="GET")
        with urllib.request.urlopen(req, timeout=5.0) as r:    # noqa: S310
            return dict(res, ok=True, body=json.loads(r.read() or b"{}"))
    except Exception as exc:                                   # noqa: BLE001
        return dict(res, ok=False, error=type(exc).__name__)


def _numbers(blk: Any) -> Any:
    """A published block without its row lists: scalars and nested scalars
    only, so the figures survive a log line."""
    if not isinstance(blk, Mapping):
        return None
    out = {}
    for k, v in blk.items():
        if isinstance(v, Mapping):
            out[k] = _numbers(v)
        elif isinstance(v, list):
            out["%s_count" % k] = len(v)
        elif k != "labels":
            out[k] = v
    return out


def ledger_section(res: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    src = "GET $%s (l5-pmus-live registry, private network)" % RISK_URL_ENV
    if res is None:
        return unavailable("%s_NOT_SET" % RISK_URL_ENV, source=src)
    head = {"source": src, "read_utc": res["read_utc"],
            "source_path": res.get("path")}
    if not res["ok"]:
        return unavailable(res["error"], **head)
    doc = res["body"]
    risk = doc.get("account_risk") if isinstance(doc, Mapping) else None
    if not isinstance(risk, Mapping):
        return unavailable("ACCOUNT_RISK_NOT_PUBLISHED", **head)
    if not risk.get("readable"):
        return unavailable("ACCOUNT_RISK_SAYS_UNREADABLE:%s"
                           % str(risk.get("reason"))[:60], **head)
    basis = risk.get("lifetime_basis")
    since = basis.get("results_since_rebase") if isinstance(
        basis, Mapping) else None
    out = dict(head, kind=LEDGER, document_as_of_utc=doc.get("as_of_utc"))
    for k in ("utc_day", "utc_day_realized_usd", "daily_halt_usd",
              "daily_would_halt", "lifetime_realized_usd",
              "cumulative_loss_ceiling_usd", "cumulative_would_halt",
              "operator_halt"):
        out[k] = risk.get(k)
    out["retired_markets_published"] = len(risk.get("retired_markets") or ())
    out["lifetime_basis"] = None if not isinstance(basis, Mapping) else dict(
        {k: basis.get(k) for k in ("reconciled", "complete", "rows",
                                   "rebased_at_utc", "cash_read_utc",
                                   "lifetime_realized_usd")},
        results_since_rebase_markets=len(since) if isinstance(
            since, Mapping) else None,
        results_since_rebase_sum_usd=str(sum(
            (dec(v) or D(0) for v in since.values()), D(0)))
        if isinstance(since, Mapping) else None)
    vb = risk.get("venue_basis")
    out["venue_basis"] = None if not isinstance(vb, Mapping) else {
        "state": vb.get("state"), "summary": _numbers(vb.get("summary"))}
    out["portfolio_drawdown"] = _numbers(risk.get("portfolio_drawdown"))
    out["equity_baseline"] = _numbers(risk.get("equity_baseline"))
    out["live_orders_claimed_by_l5_pmus_live"] = len(doc.get("orders") or ())
    return out


# -------------------------------------------------------------- arithmetic

def venue_basis_add(vb: Any) -> Optional[D]:
    """What the BTC5m runner adds for the venue-basis report: the downward
    adjustment when the state is REPORT, never above zero. None when no
    readable figure is published (the runner then adds nothing)."""
    if not isinstance(vb, Mapping) or str(vb.get("state")) != "REPORT":
        return None
    sm = vb.get("summary")
    adj = dec(sm.get("downward_adjustment_usd")) if isinstance(
        sm, Mapping) else None
    return None if adj is None else min(D(0), adj)


def ceiling_reconciliation(*, ledger_lifetime: Optional[D],
                           ceiling: Optional[D],
                           btc5m_add: Optional[D],
                           venue_basis: Optional[D]) -> Dict[str, Any]:
    """The BTC5m lifetime figure exactly as `l5_btc5m_runner.account_risk`
    forms it: account ledger + this lane's losses the ledger lacks + the
    venue-basis shortfall, judged against the ceiling. A component that is
    not known makes the total UNKNOWN; it is never read as zero."""
    comps = {"account_ledger_lifetime_realized_usd": ledger_lifetime,
             "btc5m_lifetime_losses_added_usd": btc5m_add,
             "venue_basis_losses_added_usd": venue_basis}
    out: Dict[str, Any] = {
        "components": {k: None if v is None else str(v)
                       for k, v in comps.items()},
        "cumulative_loss_ceiling_usd": None if ceiling is None
        else str(ceiling),
        "formula": ("lifetime = ledger + btc5m_added + venue_basis_added; "
                    "room = ceiling + lifetime; blocked when room <= 0"),
        "overlap": ("none between components by construction: "
                    "btc5m_added counts only this lane's settled losses the "
                    "ledger has NOT booked (min(0, own - booked) per "
                    "market), and venue_basis_added only the amount by "
                    "which the venue's fills are worse than the booked "
                    "results. Whether those two can cover the same BTC5m "
                    "market is NOT established by this run.")}
    missing = [k for k, v in comps.items() if v is None]
    if ceiling is None:
        missing.append("cumulative_loss_ceiling_usd")
    if missing:
        known = [v for v in comps.values() if v is not None]
        out.update(kind=UNAVAILABLE, reason="COMPONENT_UNKNOWN",
                   unknown=missing,
                   known_components_sum_usd=str(sum(known, D(0)))
                   if known else None)
        if ceiling is not None and known:
            out["room_before_unknown_components_usd"] = str(
                ceiling + sum(known, D(0)))
        return out
    life = ledger_lifetime + btc5m_add + venue_basis
    room = ceiling + life
    return dict(out, lifetime_realized_usd=str(life),
                loss_room_usd=str(room), blocked=bool(room <= 0))


def _sub(a: Optional[D], b: Optional[D]) -> Optional[str]:
    return None if a is None or b is None else str(a - b)


def lanes_section(ledger: Mapping[str, Any], recon: Mapping[str, Any],
                  orders: Mapping[str, Any]) -> Dict[str, Any]:
    """Headroom per lane, each from the figures that lane itself reads."""
    if ledger.get("kind") != LEDGER:
        why = unavailable("ACCOUNT_RISK_DOCUMENT_UNAVAILABLE")
        return {"btc5m": why, "sports": why}
    cum, life = dec(ledger.get("cumulative_loss_ceiling_usd")), \
        dec(ledger.get("lifetime_realized_usd"))
    halt, day = dec(ledger.get("daily_halt_usd")), \
        dec(ledger.get("utc_day_realized_usd"))
    pd = ledger.get("portfolio_drawdown") or {}
    eb = ledger.get("equity_baseline") or {}
    mx, dd = dec(pd.get("max_drawdown_usd")), dec(pd.get("drawdown_usd"))
    rest = dec(orders.get("resting_buy_notional_usd")) \
        if orders.get("kind") == VENUE else None
    daily = None if halt is None or day is None else str(halt + day)
    btc5m = {
        "kind": LEDGER,
        "cumulative_ceiling_room_usd": recon.get("loss_room_usd"),
        "cumulative_ceiling_blocked": recon.get("blocked"),
        "cumulative_ceiling_note": None if "blocked" in recon else (
            "UNAVAILABLE: %s" % ",".join(recon.get("unknown") or ())),
        "daily_room_before_own_unbooked_losses_usd": daily,
        "portfolio_drawdown_state": pd.get("state"),
        "portfolio_drawdown_room_usd": pd.get("room_usd"),
        "equity_baseline_state": eb.get("state"),
        "equity_baseline_room_usd": eb.get("room_usd"),
        "ceiling_allowance": unavailable(
            "L5_BTC5M_CEILING_ALLOWANCE is set on l5-btc5m-live only; not "
            "readable from this service. It can admit at most 0.60 USD for "
            "at most 3 h, for one named campaign."),
        "own_daily_halt_and_campaign_loss_halt": unavailable(
            "computed from the lane's own ledger on its /state volume")}
    sports = {
        "kind": LEDGER,
        "cumulative_ceiling_room_as_sports_reads_it_usd":
            None if cum is None or life is None else str(cum + life),
        "cumulative_ceiling_note": (
            "sports adds only ITS OWN unbooked losses to the ledger figure; "
            "it does not add the BTC5m or venue-basis components, so the "
            "two lanes judge the same ceiling against different totals."),
        "daily_room_before_own_unbooked_losses_usd": daily,
        "account_limit_ledger_figure_usd": pd.get("drawdown_usd"),
        "account_limit_usd": pd.get("max_drawdown_usd"),
        "account_limit_capacity_before_resting_usd": _sub(mx, dd),
        "account_resting_buy_notional_usd": None if rest is None
        else str(rest),
        "account_limit_capacity_after_all_resting_usd":
            None if rest is None else _sub(
                None if mx is None or dd is None else mx - dd, rest),
        "capacity_note": ("after_all_resting subtracts EVERY resting buy on "
                          "the account, so it is a floor for the sports "
                          "lane: orders that are not its own make it "
                          "smaller than the lane's own figure."),
        "campaign_stop_and_own_daily_loss": unavailable(
            "computed from the sports ledger on its own volume and "
            "published only on that service's heartbeat log")}
    return {"btc5m": btc5m, "sports": sports}


LEDGER_RELATION = (
    "TWO DIFFERENT MEASUREMENTS FROM ONE PUBLISHER. Both come from the "
    "account-risk document of l5-pmus-live. `lifetime_realized_usd` (the "
    "BTC5m ceiling's ledger component) is that service's realized ledger: "
    "a cash re-anchor plus every market it has retired since, signed, "
    "losses negative. The sports `ledger_figure_usd` is "
    "`portfolio_drawdown.drawdown_usd`: anchor minus a worst-case account "
    "value (buying power plus guaranteed matched redemptions), a positive "
    "drawdown that also contains money merely COMMITTED to open positions. "
    "They overlap -- a realized loss since the anchor is inside both -- and "
    "they are never added together: each is judged against its own limit. "
    "Summing them would double count.")


# -------------------------------------------------------------------- main

def _chunks(label: str, section: Mapping[str, Any],
            out: Callable[[str], None]) -> None:
    """A section's rows on their own lines so no line is truncated."""
    rows = section.get("rows") if isinstance(section.get("rows"), list) \
        else None
    emit(label, {k: v for k, v in section.items()
                 if not (k == "rows" and rows is not None)}, out)
    for i in range(0, len(rows or ()), ROWS_PER_LINE):
        emit(label + "_ROWS", {"from": i, "rows": rows[i:i + ROWS_PER_LINE]},
             out)


def _int_env(env: Mapping[str, str], name: str, default: int) -> int:
    try:
        return max(1, int(str(env.get(name) or default).strip()))
    except ValueError:
        return default


def run(*, reader: Reader, env: Mapping[str, str],
        internal: Optional[Callable[[str], Any]] = None,
        out: Callable[[str], None] = print) -> Dict[str, Any]:
    pages = _int_env(env, MAX_PAGES_ENV, DEFAULT_MAX_PAGES)
    emit("PMUS_RECON_START", {
        "utc": utc_now(), "methods": ["GET"], "venue_routes": VENUE_ROUTES,
        "max_venue_requests": reader.cap, "min_gap_s": reader.min_gap_s,
        "max_pages_per_walk": pages,
        "max_internal_requests": INTERNAL_MAX_REQUESTS}, out)

    bal = balances_section(reader.get(ROUTE_BALANCES))
    emit("PMUS_RECON_BALANCES", bal, out)
    pw = walk(reader, ROUTE_POSITIONS, ("positions",), pages)
    pos = positions_section(pw)
    _chunks("PMUS_RECON_POSITIONS", pos, out)
    orders = open_orders_section(
        walk(reader, ROUTE_OPEN_ORDERS, ("orders",), pages))
    _chunks("PMUS_RECON_OPEN_ORDERS", orders, out)
    rewards = rewards_section(walk(
        reader, ROUTE_EARNINGS,
        ("earnings", "rewards", "data", "items", "results"), pages))
    emit("PMUS_RECON_REWARDS", rewards, out)
    acts = activities_section(
        walk(reader, ROUTE_ACTIVITIES, ("activities",), pages))
    emit("PMUS_RECON_ACTIVITIES", acts, out)

    url = str(env.get(RISK_URL_ENV) or "").strip()
    ledger = ledger_section(internal_get(url, opener=internal)
                            if url else None)
    emit("PMUS_RECON_LEDGER", ledger, out)

    supplied = dec(env.get(BTC5M_ADD_ENV))
    recon = ceiling_reconciliation(
        ledger_lifetime=dec(ledger.get("lifetime_realized_usd")),
        ceiling=dec(ledger.get("cumulative_loss_ceiling_usd")),
        btc5m_add=None, venue_basis=venue_basis_add(
            ledger.get("venue_basis")) if ledger.get("kind") == LEDGER
        else None)
    recon["btc5m_lifetime_losses_added_usd"] = unavailable(
        "the BTC5m lane's settled history is on its own /state volume and "
        "no HTTP endpoint serves it. The live value is the `risk` block of "
        "that service's own L5_BTC5M_BLOCKED / step log line, or "
        "analysis/l5/btc5m/verify_basis_readonly.py run inside it.")
    if supplied is not None:
        alt = ceiling_reconciliation(
            ledger_lifetime=dec(ledger.get("lifetime_realized_usd")),
            ceiling=dec(ledger.get("cumulative_loss_ceiling_usd")),
            btc5m_add=min(D(0), supplied),
            venue_basis=venue_basis_add(ledger.get("venue_basis"))
            if ledger.get("kind") == LEDGER else None)
        recon["with_operator_supplied_btc5m_component"] = dict(
            alt, kind="OPERATOR_SUPPLIED_NOT_READ_BY_THIS_RUN",
            supplied_as_of_utc=str(env.get(BTC5M_ADD_AS_OF_ENV) or "")[:40]
            or None)
    emit("PMUS_RECON_CEILING", recon, out)
    lanes = lanes_section(
        ledger, recon.get("with_operator_supplied_btc5m_component") or recon,
        orders)
    emit("PMUS_RECON_LANES", lanes, out)

    sections = {"balances": bal, "positions": pos, "open_orders": orders,
                "rewards": rewards, "activities": acts, "ledger": ledger}
    summary = {
        "utc": utc_now(), "venue_requests_sent": reader.sent,
        "max_venue_requests": reader.cap,
        "sections": {k: v.get("kind") for k, v in sections.items()},
        "unavailable": {k: v.get("reason") for k, v in sections.items()
                        if v.get("kind") == UNAVAILABLE},
        "partial": sorted(k for k, v in sections.items()
                          if v.get("kind") == VENUE
                          and v.get("complete") is False),
        "ceiling_kind": recon.get("kind") or LEDGER,
        "ledger_relation": LEDGER_RELATION,
        "labels": ("READ-ONLY. GET only. Nothing was placed, cancelled, "
                   "claimed or written. No figure here is realized profit "
                   "unless its section says the venue reported it.")}
    emit("PMUS_RECON_SUMMARY", summary, out)
    return dict(sections, ceiling=recon, lanes=lanes, summary=summary)


def main() -> int:
    try:
        if not Q1.has_credentials():
            emit("PMUS_RECON_SUMMARY", {"refused": "NO_CREDENTIALS",
                                        "utc": utc_now()})
            return 0
        run(reader=Reader(cap=_int_env(os.environ, MAX_REQUESTS_ENV,
                                       DEFAULT_MAX_REQUESTS)),
            env=os.environ)
    except Exception as exc:                                   # noqa: BLE001
        emit("PMUS_RECON_ERROR", {"error": type(exc).__name__,
                                  "detail": str(exc)[:200]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
