"""READ-ONLY BTC5m account-history reconciliation for one campaign.

WHAT IT IS. A source-accounted settlement audit of one BTC5m campaign
(a list of `cpc-btc-updown-5m-YYYY-MM-DD-HHMMz` windows) from the venue's
own account feeds, compared against the lane's provisional per-window nets.

WHAT IT REUSES. The signed GET client and pacing are the BTC lane's own
`PmusTransport` over `pmus_auth.ReadOnlyTransport` (a transport that cannot
build a non-GET request). Paging, row payload unwrapping, money parsing, side
and fee extraction are `l5_cost_basis_audit`'s, which were calibrated on the
production feed. Nothing here writes, submits, cancels or arms.

THE THREE DEFECTS OF THE SPORTS ACCOUNT_AUDIT WALK, AND WHAT THIS DOES.
  * it stopped at walk_ended="max_pages"   -> the walk here is newest-first and
    STOPS AT THE CAMPAIGN'S `since` BOUND (ending "older_than_since"), so it
    needs only the pages that cover the campaign, not the whole history. If
    the page bound binds anyway, `complete` is False and the cursor state is
    reported; nothing is silently truncated.
  * it filtered to sports                  -> filtering here is by the exact
    campaign slug set; every other row in the window is REPORTED as other
    activity, never dropped.
  * it walked forward from 2026-11-14       -> newest-first from now, so the
    most recent rows are the first read, never the ones cut off.

ENDPOINTS (all GET, all already used by this codebase):
  /v1/portfolio/activities[?cursor=]  trades, position resolutions, transfers,
                                       deposits, bonuses (l5_cost_basis_audit)
  /v1/portfolio/positions              open positions at audit time
  /v1/account/balances                 current buying power = anchor_after

LABELS. Trading P&L here is SETTLED, venue-sourced cashflow. Rewards, rebates
and bonuses are reported separately and never added to trading P&L.
Missing is never zero: a row whose cash cannot be computed is listed under
`unresolved_rows` and the identity is reported as not closed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from src import l5_cost_basis_audit as CBA

SCHEMA = "l5-btc5m-account-history/1"
SLUG_PREFIX = "cpc-btc-updown-5m-"
ENABLE_ENV = "L5_BTC5M_ACCOUNT_HISTORY"           # default OFF
POSITIONS_PATH = "/v1/portfolio/positions"
BALANCES_PATH = "/v1/account/balances"
DEFAULT_MAX_PAGES = int(str(os.getenv("L5_BTC5M_ACCOUNT_HISTORY_MAX_PAGES",
                                      "400")).strip() or 400)
WINDOW = dt.timedelta(minutes=5)
DISCREPANCY_TOLERANCE = D("0.005")
COMPLETE_ENDINGS = ("eof", "no_cursor", "older_than_since")
ZERO = D("0")
ONE = D("1")


# ------------------------------------------------------------------ windows

def slug_for(start: dt.datetime) -> str:
    return SLUG_PREFIX + start.strftime("%Y-%m-%d-%H%Mz").lower()


def parse_ts(v: Any) -> Optional[dt.datetime]:
    if not v:
        return None
    s = str(v).strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    try:
        out = dt.datetime.fromisoformat(s)
    except ValueError:
        # nanosecond precision (RFC3339 from protobuf) -> trim to micro
        try:
            head, _, tail = s.partition(".")
            frac = "".join(c for c in tail if c.isdigit())[:6]
            tz = tail[len("".join(c for c in tail if c.isdigit())):] or "+00:00"
            out = dt.datetime.fromisoformat("%s.%s%s" % (head, frac or "0", tz))
        except ValueError:
            return None
    if out.tzinfo is None:
        out = out.replace(tzinfo=dt.timezone.utc)
    return out.astimezone(dt.timezone.utc)


def campaign_windows(first: str, last: str) -> List[Dict[str, Any]]:
    """Every 5-minute window from `first` to `last` inclusive (window STARTS)."""
    a, b = parse_ts(first), parse_ts(last)
    if a is None or b is None or b < a:
        raise ValueError("bad window bounds %r..%r" % (first, last))
    out, t = [], a
    while t <= b:
        out.append({"key": t.strftime("%H%M"), "start": t,
                    "slug": slug_for(t)})
        t += WINDOW
    return out


# --------------------------------------------------------------------- walk

def row_time(row: Mapping[str, Any]) -> Optional[dt.datetime]:
    for k in ("time", "createTime", "updateTime", "timestamp", "createdAt"):
        if row.get(k):
            return parse_ts(row.get(k))
    for v in row.values():
        if isinstance(v, Mapping):
            for k in ("time", "createTime", "updateTime", "timestamp"):
                if v.get(k):
                    return parse_ts(v.get(k))
    return None


def walk_since(transport: Any, since: dt.datetime, *,
               max_pages: int = DEFAULT_MAX_PAGES) -> Dict[str, Any]:
    """Newest-first activity walk that stops once a page reaches `since`.

    One page per call of CBA.walk_activities, using its resumable cursor, so
    the same paging code, limiter and parsing as the cost-basis audit apply.
    """
    rows: List[Dict[str, Any]] = []
    cursor: Optional[str] = None
    pages, ended, undated = 0, "eof", 0
    while True:
        if pages >= max_pages:
            ended = "max_pages"
            break
        before = len(rows)
        w = CBA.walk_activities(transport, max_pages=pages + 1, cursor=cursor,
                                rows=rows, pages_done=pages)
        pages = w["pages"]
        new = rows[before:]
        undated += sum(1 for r in new if row_time(r) is None)
        times = [t for t in (row_time(r) for r in new) if t is not None]
        if w["ended"] != "max_pages":           # eof / no_cursor / error:*
            ended = w["ended"]
            break
        if times and min(times) < since:
            ended = "older_than_since"
            break
        cursor = w["next_cursor"]
        if not cursor:
            ended = "max_pages"                 # cannot resume -> incomplete
            break
    complete = ended in COMPLETE_ENDINGS
    return {"rows": rows, "pages": pages, "ended": ended,
            "complete": complete, "undated_rows": undated,
            "next_cursor": None if complete else cursor,
            "cursor_present": bool(cursor) and not complete}


# ---------------------------------------------------------- classification

def kind_of(row: Mapping[str, Any]) -> str:
    t = str(row.get("type") or "").upper()
    if "POSITION_RESOLUTION" in t or isinstance(row.get("positionResolution"),
                                                Mapping):
        return "resolution"
    if "TRADE" in t or isinstance(row.get("trade"), Mapping):
        return "trade"
    if any(x in t for x in ("REWARD", "REBATE", "BONUS", "INCENTIVE",
                            "REFERRAL", "PROMOTION")):
        return "reward"
    if any(x in t for x in ("TRANSFER", "DEPOSIT", "WITHDRAW")):
        return "transfer"
    return "other"


def payload(row: Mapping[str, Any]) -> Mapping[str, Any]:
    p = CBA._payload(row)
    if p is not row:
        return p
    for k, v in row.items():          # accountDeposit, referralBonus, ...
        if k != "type" and isinstance(v, Mapping):
            return v
    return row


def _amount(p: Mapping[str, Any]) -> Optional[D]:
    for k in ("amount", "value", "reward", "rebate", "bonus", "cash",
              "netAmount"):
        if k in p:
            v = CBA._d(p.get(k))
            if v is not None:
                return v
    return None


def _ids(p: Mapping[str, Any]) -> Dict[str, Optional[str]]:
    ours = CBA._exec_objects(p)
    oid = CBA._first_present(ours, ("orderId",), deep=True) if ours else None
    return {"trade_id": str(p.get("id") or p.get("tradeId") or "") or None,
            "order_id": str(oid or p.get("orderId") or "") or None}


def row_identity(row: Mapping[str, Any]) -> str:
    """Stable identity for de-duplication across pages (feed can shift while
    a newest-first walk pages). Falls back to the canonical JSON of the row."""
    p = payload(row)
    tid = p.get("id") or p.get("tradeId")
    if tid:
        return "%s|%s|%s" % (kind_of(row), tid, p.get("isAggressor"))
    return hashlib.sha256(json.dumps(row, sort_keys=True, default=str)
                          .encode()).hexdigest()


def _direction(ours: List[Mapping[str, Any]]) -> Optional[str]:
    raw = CBA._first_present(ours, ("side", "orderSide"), deep=True)
    v = str(raw or "").upper()
    if v.endswith("BUY"):
        return "BUY"
    if v.endswith("SELL"):
        return "SELL"
    return None


def parse_trade(row: Mapping[str, Any]) -> Dict[str, Any]:
    p = payload(row)
    ours = CBA._exec_objects(p)
    side = CBA._row_side(row)
    qty = CBA._d(CBA._first_present(ours, CBA.EXEC_QTY_KEYS)) if ours else None
    if qty is None:
        for k in ("qtyDecimal", "qty", "quantity"):
            qty = CBA._d(p.get(k))
            if qty is not None:
                break
    px = CBA._d(CBA._first_present(ours, CBA.EXEC_PX_KEYS)) if ours else None
    if px is None:
        px = CBA._d(p.get("price"))
    fee = CBA._d(CBA._first_present([p], CBA.FEE_KEYS))
    if fee is None and ours:
        fee = CBA._d(CBA._first_present(ours, CBA.FEE_KEYS, deep=True))
    direction = _direction(ours) or "BUY"       # the lane only BUYs outcomes
    flag = p.get("isAggressor")
    liq = "taker" if flag is True else "maker" if flag is False else None
    own_px = None if (px is None or side is None) else CBA.own_price(px, side)
    missing = [n for n, v in (("side", side), ("qty", qty), ("price", px))
               if v is None]
    cash = None
    if not missing:
        gross = qty * own_px
        cash = (-gross if direction == "BUY" else gross) - (fee or ZERO)
    return {"kind": "trade", "market": CBA._row_market(row),
            "t": _iso(row_time(row)), "side": side, "direction": direction,
            "qty": _s(qty), "price": _s(own_px), "price_yes": _s(px),
            "fee": _s(fee), "fee_known": fee is not None, "liquidity": liq,
            "venue_realized_pnl": _s(CBA._d(p.get("realizedPnl"))),
            "cash": _s(cash), "missing": missing, **_ids(p)}


def parse_resolution(row: Mapping[str, Any]) -> Dict[str, Any]:
    p = payload(row)
    side = CBA._row_side(row)
    qty = None
    for k in ("quantity", "qty", "qtyDecimal", "shares"):
        qty = CBA._d(p.get(k))
        if qty is not None:
            break
    px = None
    for k in ("price", "settlementPx", "settlementPrice", "payoutPerShare"):
        px = CBA._d(p.get(k))
        if px is not None:
            break
    cash = None
    for k in ("payout", "amount", "cash", "proceeds"):
        cash = CBA._d(p.get(k))
        if cash is not None:
            break
    if cash is None and qty is not None and px is not None:
        cash = qty * px
    after = p.get("afterPosition") if isinstance(p.get("afterPosition"),
                                                 Mapping) else {}
    vr = CBA._d(p.get("realizedPnl"))
    if vr is None:
        vr = CBA._d(after.get("realized"))
    return {"kind": "resolution", "market": CBA._row_market(row),
            "t": _iso(row_time(row)), "side": side, "qty": _s(qty),
            "price": _s(px), "cash": _s(cash),
            "venue_realized_pnl": _s(vr),
            "missing": [] if cash is not None else ["cash"],
            "trade_id": None, "order_id": None}


def parse_money_row(row: Mapping[str, Any], kind: str) -> Dict[str, Any]:
    p = payload(row)
    amt = _amount(p)
    t = str(row.get("type") or "").upper()
    if amt is not None and "WITHDRAW" in t and amt > 0:
        amt = -amt
    desc = p.get("description")
    sub = None
    if isinstance(desc, str) and desc.strip().startswith("{"):
        try:
            sub = json.loads(desc).get("kind")
        except (ValueError, AttributeError):
            sub = None
    return {"kind": kind, "type": row.get("type"), "subkind": sub,
            "t": _iso(row_time(row)), "market": CBA._row_market(row) or None,
            "cash": _s(amt), "missing": [] if amt is not None else ["amount"]}


# ---------------------------------------------------------------- balances

def balance_of(balances: Any) -> Optional[D]:
    from src.l5_pmus_transport import PmusTransport
    return PmusTransport.buying_power(balances or {})


def positions_rows(resp: Any) -> List[Dict[str, Any]]:
    from src.l5_pmus_transport import rows_of
    return rows_of(resp, "positions")


# ------------------------------------------------------------------- build

def _s(v: Optional[D]) -> Optional[str]:
    return None if v is None else format(v.normalize(), "f")


def _iso(t: Optional[dt.datetime]) -> Optional[str]:
    return None if t is None else t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _sum(xs: Iterable[Optional[str]]) -> D:
    return sum((D(x) for x in xs if x is not None), ZERO)


def reconcile(*, campaign_id: str, windows: Sequence[Mapping[str, Any]],
              walk: Mapping[str, Any], since: dt.datetime,
              balances: Any = None, positions: Any = None,
              anchor_before: Optional[str] = None,
              provisional: Optional[Mapping[str, Any]] = None,
              redact: bool = False) -> Dict[str, Any]:
    """Pure function of its inputs: no I/O, deterministic, idempotent."""
    slugs = {w["slug"]: w for w in windows}
    seen, dups, rows = set(), 0, []
    for r in walk.get("rows") or []:
        rid = row_identity(r)
        if rid in seen:
            dups += 1
            continue
        seen.add(rid)
        rows.append(r)

    btc, other, transfers, rewards, unresolved = [], [], [], [], []
    before_since = 0
    for r in rows:
        t = row_time(r)
        if t is not None and t < since:
            before_since += 1
            continue
        k = kind_of(r)
        if k == "trade":
            e = parse_trade(r)
        elif k == "resolution":
            e = parse_resolution(r)
        else:
            e = parse_money_row(r, k)
        if e["missing"]:
            unresolved.append(e)
        if k in ("trade", "resolution") and e["market"] in slugs:
            btc.append(e)
        elif k == "transfer":
            transfers.append(e)
        elif k == "reward":
            rewards.append(e)
        else:
            other.append(e)

    # ---- per market, leg level and window level
    per_market: Dict[str, Any] = {}
    for w in windows:
        evs = [e for e in btc if e["market"] == w["slug"]]
        fills = [e for e in evs if e["kind"] == "trade"]
        res = [e for e in evs if e["kind"] == "resolution"]
        legs: Dict[str, Any] = {}
        for side in ("UP", "DOWN", None):
            fs = [f for f in fills if f["side"] == side]
            rs = [x for x in res if x["side"] == side]
            if not fs and not rs:
                continue
            cost = -_sum(f["cash"] for f in fs)           # incl. fees
            settle = _sum(x["cash"] for x in rs)
            legs[side or "UNKNOWN"] = {
                "fills": len(fs), "qty": _s(_sum(f["qty"] for f in fs)),
                "fees": _s(_sum(f["fee"] for f in fs)),
                "cost_incl_fees": _s(cost), "settlement_cash": _s(settle),
                "leg_pnl": _s(settle - cost),
                "settled": bool(rs)}
        trade_cash = _sum(f["cash"] for f in fills)
        settle_cash = _sum(x["cash"] for x in res)
        vr_rows = [x["venue_realized_pnl"] for x in res + fills
                   if x["venue_realized_pnl"] is not None]
        per_market[w["key"]] = {
            "slug": w["slug"], "fills": [_red(f, redact) for f in fills],
            "n_fills": len(fills),
            "maker_fills": sum(1 for f in fills if f["liquidity"] == "maker"),
            "taker_fills": sum(1 for f in fills if f["liquidity"] == "taker"),
            "fees": _s(_sum(f["fee"] for f in fills)),
            "fees_unknown": sum(1 for f in fills if not f["fee_known"]),
            "trade_cash": _s(trade_cash),
            "settlement_cash": _s(settle_cash),
            "resolutions": [_red(x, redact) for x in res],
            "settled": bool(res) or not fills,
            "net": _s(trade_cash + settle_cash),
            "venue_realized_pnl": _s(_sum(vr_rows)) if vr_rows else None,
            "legs": legs}

    btc_net = _sum(m["net"] for m in per_market.values())
    other_net = _sum(e["cash"] for e in other)
    transfer_net = _sum(e["cash"] for e in transfers)
    reward_net = _sum(e["cash"] for e in rewards)
    explained = btc_net + other_net + transfer_net + reward_net

    a_after = balance_of(balances) if balances is not None else None
    a_before = CBA._d(anchor_before) if anchor_before is not None else None
    derived_before = None if a_after is None else a_after - explained
    unexplained = (None if (a_after is None or a_before is None)
                   else (a_after - a_before) - explained)
    pos = positions_rows(positions) if positions is not None else []
    open_btc = [{"market": p.get("marketSlug"),
                 "net": str(p.get("netPositionDecimal") or p.get("netPosition")
                            or p.get("quantity"))}
                for p in pos if str(p.get("marketSlug") or "") in slugs]
    open_btc = [p for p in open_btc if CBA._d(p["net"]) not in (None, ZERO)]

    complete = bool(walk.get("complete"))
    identity_closed = (complete and not unresolved and not open_btc
                       and unexplained is not None
                       and abs(unexplained) <= DISCREPANCY_TOLERANCE)

    # ---- discrepancies vs the lane's provisional nets
    disc = []
    prov = {str(k): CBA._d(v) for k, v in (provisional or {}).items()}
    for w in windows:
        m = per_market[w["key"]]
        p = prov.get(w["key"], prov.get(w["slug"]))
        acct = D(m["net"]) if m["n_fills"] or m["resolutions"] else None
        if p is None and acct is None:
            continue
        reason = None
        if p is None:
            reason = "account_activity_without_provisional_net"
        elif acct is None:
            reason = "provisional_net_without_account_activity"
        elif not m["settled"]:
            reason = "unsettled"
        elif abs(acct - p) > DISCREPANCY_TOLERANCE:
            reason = "net_mismatch"
        if reason:
            disc.append({"window": w["key"], "reason": reason,
                         "provisional": _s(p), "account": _s(acct),
                         "delta": _s(None if (p is None or acct is None)
                                     else acct - p)})

    prov_total = sum((v for v in prov.values() if v is not None), ZERO)
    return {
        "schema": SCHEMA, "campaign_id": campaign_id, "redacted": redact,
        "labels": {"pnl": "settled, venue-sourced cashflow",
                   "rewards": "separate; never in trading P&L",
                   "anchor_after": "current buyingPower at audit time"},
        "since": _iso(since),
        "windows": [w["key"] for w in windows],
        "walk": {"pages": walk.get("pages"), "ended": walk.get("ended"),
                 "complete": complete,
                 "cursor_present": bool(walk.get("cursor_present")),
                 "next_cursor": None if redact else walk.get("next_cursor"),
                 "rows_read": len(walk.get("rows") or []),
                 "duplicate_rows_dropped": dups,
                 "rows_before_since": before_since,
                 "undated_rows": walk.get("undated_rows", 0)},
        "per_market": per_market,
        "campaign": {
            "btc_trade_cash": _s(_sum(m["trade_cash"]
                                      for m in per_market.values())),
            "btc_settlement_cash": _s(_sum(m["settlement_cash"]
                                           for m in per_market.values())),
            "btc_fees": _s(_sum(m["fees"] for m in per_market.values())),
            "btc_net": _s(btc_net),
            "provisional_total": _s(prov_total),
            "n_fills": sum(m["n_fills"] for m in per_market.values()),
            "maker_fills": sum(m["maker_fills"] for m in per_market.values()),
            "taker_fills": sum(m["taker_fills"] for m in per_market.values()),
            "transfers": {"net": _s(transfer_net),
                          "rows": [_red(e, redact) for e in transfers]},
            "rewards_rebates": {"net": _s(reward_net),
                                "rows": [_red(e, redact) for e in rewards],
                                "excluded_from_trading_pnl": True},
            "other_activity": {"net": _s(other_net), "n": len(other),
                               "rows": [_red(e, redact) for e in other]},
            "open_btc_positions": open_btc,
            "unresolved_rows": [_red(e, redact) for e in unresolved],
        },
        "identity": {
            "formula": ("anchor_after - anchor_before = btc_net + other + "
                        "transfers + rewards + unexplained"),
            "anchor_before": _s(a_before),
            "anchor_before_source": ("supplied" if a_before is not None
                                     else "not supplied"),
            "anchor_before_derived": _s(derived_before),
            "anchor_after": _s(a_after),
            "explained": _s(explained),
            "unexplained": _s(unexplained),
            "closed": identity_closed,
            "note": ("anchor_before_derived = anchor_after - explained is a "
                     "tautology and proves nothing; only a supplied anchor "
                     "tests the identity"),
        },
        "discrepancies": disc,
    }


REDACT_KEYS = ("trade_id", "order_id")


def _red(e: Mapping[str, Any], redact: bool) -> Dict[str, Any]:
    out = dict(e)
    if not out.get("missing"):
        out.pop("missing", None)
    if redact:
        for k in REDACT_KEYS:
            out.pop(k, None)
    return out


def assert_redacted(report: Mapping[str, Any]) -> None:
    """Raise if any id-bearing key survives in a redacted report."""
    def walk(o):
        if isinstance(o, Mapping):
            for k, v in o.items():
                if k in REDACT_KEYS + ("next_cursor", "account_id",
                                       "accountId") and v is not None:
                    raise AssertionError("unredacted key %s" % k)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(report)


# --------------------------------------------------------------------- run

def run(transport: Any, *, campaign_id: str, first: str, last: str,
        pre_margin_min: int = 10, anchor_before: Optional[str] = None,
        provisional: Optional[Mapping[str, Any]] = None, redact: bool = True,
        max_pages: int = DEFAULT_MAX_PAGES) -> Dict[str, Any]:
    windows = campaign_windows(first, last)
    since = windows[0]["start"] - dt.timedelta(minutes=pre_margin_min)
    # balances FIRST, then the walk: any row landing between the two reads is
    # inside the walk, so it is counted rather than missed.
    balances = CBA._get(transport, BALANCES_PATH)
    positions = CBA._get(transport, POSITIONS_PATH)
    walk = walk_since(transport, since, max_pages=max_pages)
    rep = reconcile(campaign_id=campaign_id, windows=windows, walk=walk,
                    since=since, balances=balances, positions=positions,
                    anchor_before=anchor_before, provisional=provisional,
                    redact=redact)
    if redact:
        assert_redacted(rep)
    return rep


class FixtureTransport:
    """Offline transport answering GET paths from a {path: body} mapping."""

    def __init__(self, routes: Mapping[str, Any]) -> None:
        self.routes, self.calls = dict(routes), []

    def _get(self, path: str) -> Any:
        self.calls.append(path)
        if path not in self.routes:
            raise KeyError(path)
        return self.routes[path]


def live_transport(slug: str) -> Any:
    from src.l5_pmus_transport import PmusTransport, SERIES
    series = "BTC5M" if "BTC5M" in SERIES else next(iter(SERIES))
    return PmusTransport(market_slug=slug, series=series)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--campaign-id", required=True)
    ap.add_argument("--first-window", required=True,
                    help="first window START, e.g. 2026-12-13T23:35Z")
    ap.add_argument("--last-window", required=True)
    ap.add_argument("--provisional", help="JSON file {HHMM|slug: net}")
    ap.add_argument("--anchor-before", help="balance before first window")
    ap.add_argument("--pre-margin-min", type=int, default=10)
    ap.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    ap.add_argument("--fixture", help="offline: JSON {path: body}")
    ap.add_argument("--unredacted", action="store_true",
                    help="keep trade/order ids (local use only, never GitHub)")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    prov = None
    if a.provisional:
        with open(a.provisional) as fh:
            prov = json.load(fh)
    if a.fixture:
        with open(a.fixture) as fh:
            transport = FixtureTransport(json.load(fh))
    else:
        if str(os.getenv(ENABLE_ENV, "")).strip() != "1":
            print("refused: %s=1 is required for an authenticated read "
                  "(default OFF)" % ENABLE_ENV, file=sys.stderr)
            return 2
        transport = live_transport(slug_for(parse_ts(a.first_window)))
    rep = run(transport, campaign_id=a.campaign_id, first=a.first_window,
              last=a.last_window, pre_margin_min=a.pre_margin_min,
              anchor_before=a.anchor_before, provisional=prov,
              redact=not a.unredacted, max_pages=a.max_pages)
    text = json.dumps(rep, indent=2, sort_keys=True)
    if a.out:
        with open(a.out, "w") as fh:
            fh.write(text + "\n")
    print(text)
    return 0 if rep["walk"]["complete"] else 3


if __name__ == "__main__":
    sys.exit(main())
