"""Offline only. Run as python -m analysis.l5.sports.journal_coverage
SNAPSHOT_DIR SPORTS_BOOK_JSON COVERAGE_THROUGH_UTC on frozen copies.

SNAPSHOT_DIR contains events.jsonl and cursor.json for the same completed
checkpoint. SPORTS_BOOK_JSON is a closed, historical engine book containing
markets and their orders, not a campaign summary. Never open a Journal here.
Order matching and cash checks only. No claim about paid rewards, the
completeness of the supplied book, final settlement or strategy profit.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D
import json
from pathlib import Path

from src import l5_account_journal as AJ


def require(ok, code):
    if not ok:
        raise ValueError(code)


def unique(items):
    obj = dict(items)
    require(len(obj) == len(items), "duplicate_field")
    return obj


def token(x):
    return isinstance(x, str) and bool(x) and x.strip() == x


def amount(x):
    if isinstance(x, dict):
        require(x.get("currency", "USD") == "USD", "currency")
        x = x.get("value")
    d = D(str(x))
    require(d.is_finite(), "amount")
    return d


def timestamp(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    require(t.utcoffset() is not None, "timezone")
    return t


def stamp(p):
    s = p.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def current_events(path, cursor, cutoff):
    # A short overlap scan is insufficient. Never truncate even a torn tail.
    require(timestamp(cursor["full_pass_utc"]) >= cutoff, "stale_full_pass")
    require(type(cursor["full_passes"]) is int and cursor["full_passes"] > 0, "full_pass")
    require(type(cursor["events"]) is int and cursor["events"] > 0, "count")
    latest = {}
    end, head, n = 0, None, 0
    for e, end in AJ._scan_chain(str(path)):
        k = e["key"]
        require(token(k) and e["seq"] == n, "sequence")
        require(e.get("revises_seq") == latest.get(k), "revision")
        latest[k] = n
        head = e["hash"]
        n += 1
    require(end == path.stat().st_size and cursor["events"] == n
            and head == cursor["head"], "checkpoint")
    # Only retain latest sequence numbers, never the entire account history.
    for e, end in AJ._scan_chain(str(path)):
        if latest[e["key"]] == e["seq"]:
            yield e


def check_fill(e, owner):
    row, slug = e["row"], e["market"]
    tr = row["trade"]
    flag = tr["isAggressor"]
    require(type(flag) is bool, "execution_flag")
    ex = tr["aggressorExecution" if flag else "passiveExecution"]
    order = ex["order"]
    opposite = tr.get("passiveExecution" if flag else "aggressorExecution")
    require(AJ.CBA._exec_order_id(opposite) != owner, "same_order_both_sides")
    require(tr.get("marketSlug") == slug and tr.get("tradeId", e["venue_id"]) == e["venue_id"]
            and tr.get("id", e["venue_id"]) == e["venue_id"], "identity")
    require(token(owner) and order["id"] == owner and order.get("marketSlug", slug) == slug,
            "execution_identity")
    require(order.get("manualOrderIndicator") == AJ.AUTOMATIC, "origin")
    require(tr.get("state") == "TRADE_STATE_CLEARED",
            "trade_state")
    # Reuse the journal's own outcome/price, fee and venue-cost cross-checks.
    fills, why = AJ.VBR._signed_fills([row], slug)
    require(not why and len(fills) == 1, "fill_unreadable")
    f = fills[0]
    require(token(e["venue_id"]) and not e["key_derived"]
            and e["venue_id"] == f["id"], "trade_id")
    side = {"UP": "YES", "DOWN": "NO"}[f["side"]]
    buy = f["action"] == "BUY"
    intent = ("ORDER_INTENT_BUY_" if buy else "ORDER_INTENT_SELL_")
    require(order["intent"] == intent + ("LONG" if side == "YES" else "SHORT")
            and order["outcomeSide"] == "OUTCOME_SIDE_" + side
            and order["side"] == ("ORDER_SIDE_BUY" if buy == (side == "YES")
                                 else "ORDER_SIDE_SELL"), "side")
    require(ex.get("orderId", owner) == owner and
            order.get("action", "ORDER_ACTION_" + f["action"]) in
            (f["action"], "ORDER_ACTION_" + f["action"]), "conflict")
    fee = amount(ex["commissionNotionalCollected"])
    require(fee == amount(f["fee"]), "fee")
    q, px = amount(f["qty"]), amount(f["price"])
    require(q == amount(tr["qtyDecimal"]) and px == AJ.CBA.own_price(
            amount(tr["price"]), f["side"]), "execution_conflict")
    require(amount(ex["lastShares"]) == q and amount(ex["lastPx"]) == amount(tr["price"]),
            "execution_terms")
    require(amount(tr["cost"]) == q * px + (fee if buy else -fee), "notional")
    require(q > 0 and 0 < px < 1, "terms")
    return slug, side, f["action"], q, q * px, fee


def audit(directory, book_file, through):
    paths = [Path(directory) / AJ.EVENTS_FILE, Path(directory) / AJ.CURSOR_FILE,
             Path(book_file)]
    before = list(map(stamp, paths))
    cursor = json.loads(paths[1].read_text(), object_pairs_hook=unique)
    markets = json.loads(paths[2].read_text(), object_pairs_hook=unique)["markets"]
    require(isinstance(markets, dict) and markets, "empty_book")
    orders = {}
    expected = set()
    for slug, mk in markets.items():
        require(token(slug) and isinstance(mk["orders"], dict), "market")
        for oid, o in mk["orders"].items():
            require(token(oid) and oid not in orders, "duplicate_order")
            require(o.get("open") is False, "not_closed")
            qty = amount(o["filled"])
            require(qty >= 0 and o["side"] in ("YES", "NO"), "book")
            orders[oid] = (slug, o)
            if qty:
                expected.add(oid)
    require(expected, "no_fills")
    reasons = Counter()
    by_order = defaultdict(list)
    bad, seen = set(), set()
    cutoff = timestamp(through)
    for e in current_events(paths[0], cursor, cutoff):
        if e["kind"] != AJ.TRADE:
            if e["kind"] == AJ.UNKNOWN and e.get("source") == "activities":
                reasons["unclassified_activity"] += 1
            continue
        r = e["row"]
        slug = e.get("market")
        oid, all_ids, _ = AJ.CBA._row_venue_order_candidates(r["trade"])
        candidates = all_ids.intersection(orders)
        if not token(slug):
            reasons["trade_market_missing"] += 1
        if slug not in markets and not candidates:
            continue
        mark = "aggressorExecution" if r["trade"].get("isAggressor") else "passiveExecution"
        execution = r["trade"].get(mark) or {}
        if (execution.get("order") or {}).get("manualOrderIndicator") == AJ.MANUAL:
            reasons["manual_execution"] += 1
            bad.update(candidates)
            continue
        if oid not in expected or candidates != {oid}:
            reasons["unmatched_or_conflicting_execution"] += 1
            bad.update(candidates)
            continue
        try:
            require(orders[oid][0] == slug, "market")
            require(timestamp(e["time"]) <= cutoff, "scope")
            require(e["venue_id"] not in seen, "duplicate_execution")
            seen.add(e["venue_id"])
            by_order[oid].append(check_fill(e, oid))
        except (ArithmeticError, AttributeError, KeyError, TypeError, ValueError):
            bad.add(oid)
            reasons["unproven_execution"] += 1
    verified, n_fills = 0, 0
    fees = rebates = D(0)
    for oid in sorted(expected - bad):
        slug, o = orders[oid]
        pieces = by_order[oid]
        if not pieces:
            reasons["missing_venue_order"] += 1
            continue
        if any(p[:3] != (slug, o["side"], o.get("action", "BUY")) for p in pieces):
            reasons["side_or_action"] += 1
            continue
        if sum(p[3] for p in pieces) != amount(o["filled"]):
            reasons["quantity"] += 1
            continue
        if o.get("fill_cost") is None:
            reasons["missing_recorded_basis"] += 1
            continue
        if sum(p[4] for p in pieces) != amount(o["fill_cost"]):
            reasons["cost"] += 1
            continue
        verified += 1
        n_fills += len(pieces)
        fees += sum(max(p[5], 0) for p in pieces)
        rebates += sum(max(-p[5], 0) for p in pieces)
    require(before == list(map(stamp, paths)), "inputs_changed")
    return {"through": through, "orders": len(expected), "matched_orders": verified,
            "matched_trades": n_fills, "matched_fees_usd": str(fees),
            "matched_execution_rebates_usd": str(rebates),
            "all_order_checks_pass": verified == len(expected) and not reasons,
            "exceptions": dict(reasons), "settled_strategy_net_usd": None}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("directory", "book", "through"):
        ap.add_argument(key)
    args = ap.parse_args()
    try:
        report = audit(args.directory, args.book, args.through)
    except (OSError, ArithmeticError, AttributeError, TypeError, ValueError,
            KeyError, AJ.JournalCorrupt):
        report = {"all_order_checks_pass": False, "error": "invalid_snapshot"}
    print(json.dumps(report, sort_keys=True))
    return 0 if report["all_order_checks_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
