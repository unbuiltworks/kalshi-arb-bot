"""Offline, buy-only BTC5m window attribution. No settings, service calls or order writes.

Pass a local JSON object on stdin with reports (closed traded SESSION_REPORT entries)
and settlements (market -> signed settled trading P&L including fees, from a separate
ledger read). Supply the opening quantity on the command line. Use complete batches.
This checks arithmetic and consistency, not venue provenance or live permission.
Rewards, rebates, deposits and withdrawals do not belong in trading P&L.

Opening = first opening quantity on each side, including opening recovery. A strand
with no later purchases remains an opening. Reject ambiguous splits. Later fills
use FIFO within each side. Matching convention affects attribution but not net or floor.
An isolated order's terminal VWAP is not an event-level execution history.
"""
import datetime as dt
import json
import re
import sys
from decimal import Decimal as D

UP, DOWN = SIDES = ("UP", "DOWN")
ZERO = D(0)


def check(ok, why):
    if not ok:
        raise ValueError(why)


def number(x):
    check(isinstance(x, (D, str, int)) and not isinstance(x, bool), "expected decimal")
    n = D(x)
    check(n.is_finite(), "non-finite decimal")
    return n


def timestamp(text):
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z", text)
    check(m, "expected venue UTC")
    return dt.datetime.fromisoformat(m[1]), (m[2] or "").ljust(9, "0")


def _attribute(fills, size, net, clock, direction):
    opening = dict.fromkeys(SIDES, ZERO)
    opening_cost = ZERO
    later = {side: [] for side in SIDES}
    # Sort simultaneous same-side fills both ways to bound FIFO attribution.
    def key(f):
        return (f[clock], direction*f[4], f[2])
    for f in sorted(fills, key=key):
        side, qty, price, fee = f[2:]
        if opening[side] < size:
            check(opening[side] + qty <= size, "order spans opening boundary")
            opening[side] += qty
            opening_cost += qty * price + fee
        else:
            check(min(opening.values()) == size, "pre-pair add needs event-level data")
            check(fee == 0, "later commissions need separate allocation")
            later[side].append([qty, price])
    before = min(opening.values()) - opening_cost
    # For a strand with no adds settlement can differ from its guaranteed floor.
    opening_net = before if any(later.values()) else net
    paired = ZERO
    u, d = later[UP], later[DOWN]
    while u and d:
        q = min(u[0][0], d[0][0])
        paired += q * (1 - u[0][1] - d[0][1])
        for leg in (u, d):
            leg[0][0] -= q
            if not leg[0][0]:
                leg.pop(0)
    residual = sum((q * p for leg in (u, d) for q, p in leg), ZERO)
    payout = net - opening_net - paired + residual
    check(payout in (ZERO, sum((q for leg in (u, d) for q, _ in leg), ZERO)), "residual payout")
    return dict(opening=opening_net, opening_floor=before, later_matched=paired,
                later_residual_cost=residual, later_residual_payout=payout,
                later_net=net-opening_net, later_floor_change=paired-residual)


def window(r, net, size, seen):
    check(r["close"]["clean"] is True and r["close"]["unresolved"] == []
          and type(r["submit_uncertain"]) is int and r["submit_uncertain"] == 0, "unclean close")
    rec, fees = r["reconcile"], r["venue_fees"]
    check(rec["agrees"] is True and rec["read"] is True and fees["complete"] is True, "incomplete")
    qty = dict.fromkeys(SIDES, ZERO)
    principal = dict.fromkeys(SIDES, ZERO)
    paid_fees = dict.fromkeys(SIDES, ZERO)
    fills, ids = [], set()
    for row in r["orders"]:
        key, side = row["venue_order_id"], row["side"]
        n = number(row["filled_qty"])
        check(row["state"] in ("FILLED", "CANCELLED", "REJECTED") and side in SIDES, "order status")
        check(n >= 0 and (n or row["state"] != "FILLED")
              and (not n or row["state"] != "REJECTED"), "fill state mismatch")
        if not key:
            check(n == 0 and row.get("venue_fees") in (None, "0", "0.0000"), "unknown fill")
            continue
        check(isinstance(key, str) and key.strip() and key not in seen, "duplicate or invalid venue ID")
        seen.add(key)
        ids.add(key)
        fee = number(row["venue_fees"])
        check(fee == number(fees["per_order"][key]) and fee >= 0, "fee mismatch")
        if not n:
            check(fee == 0, "unallocated fee")
            continue
        v = row["venue"]
        px = number(v["avgPx"])
        check(0 < px < 1, "invalid fill price")
        px = px if side == UP else 1-px
        qty[side] += n
        principal[side] += n*px
        paid_fees[side] += fee
        start, end = timestamp(v["insertTime"]), timestamp(v["lastTransactTime"])
        check(start <= end, "clock order")
        fills.append((start, end, side, n, px, fee))

    check(fills and len(fills) == r["filled_orders"] and ids == set(fees["per_order"]), "coverage")
    cost = sum(principal.values())
    fee = sum(paid_fees.values())
    check(cost == number(r["fills_cost_usd"]) and fee == number(fees["total_usd"]), "cost or fee")
    delta = qty[UP] - qty[DOWN]
    check(sum(qty.values()) == number(r["fills_qty"]) and
          delta == number(rec["ours_net_up_minus_down"]), "inventory")
    # The runner reports no position row for a netted pair. Retain that
    # distinction rather than fabricating an observed numeric zero.
    empty = rec["venue_net"] is None
    if empty:
        check(rec["venue_rows"] == [] and delta == 0, "missing net on non-flat position")
    else:
        check(isinstance(rec["venue_rows"], list) and len(rec["venue_rows"]) == 1 and
              number(rec["venue_net"]) == delta, "net position mismatch")
        v = rec["venue_rows"][0]
        names = {v[k] for k in ("marketSlug", "slug", "market_slug", "market") if v.get(k) is not None}
        check(names == {r["market"]} and number(v["netPositionDecimal"]) == delta, "position row")
    for side in SIDES:
        ours = rec["ours"][side]
        check(number(ours["qty"]) == qty[side] and
              number(ours["cost"]) == principal[side]+paid_fees[side], "side ledger")
    floor = min(qty.values()) - cost - fee
    check(net in (floor, max(qty.values()) - cost - fee), "settlement incompatible with fills")
    attribution = _attribute(fills, size, net, 0, 1)
    for clock, direction in ((0, -1), (1, 1), (1, -1)):
        check(attribution == _attribute(fills, size, net, clock, direction), "timing changes attribution")
    check(attribution["opening_floor"] + attribution["later_floor_change"] == floor, "floor mismatch")
    return dict(attribution, floor=floor, settled=net, fees=fee, filled_orders=len(fills), empty_net_rows=int(empty))


def audit(reports, settlements, opening_size):
    size = number(opening_size)
    check(size > 0 and reports and len(reports) == len(settlements), "batch coverage")
    rows, seen = {}, set()
    for report in reports:
        name = report["market"]
        check(isinstance(name, str) and name.strip() and name in settlements and name not in rows,
              "unexpected or duplicate window")
        rows[name] = window(report, number(settlements[name]), size, seen)
    total = {k: sum(r[k] for r in rows.values()) for k in next(iter(rows.values()))}
    total["later_net_without_best_window"] = total["later_net"] - max(r["later_net"] for r in rows.values())
    return {"windows": rows, "total": total}


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "duplicate JSON key")
    return obj


if __name__ == "__main__":
    data = json.load(sys.stdin, parse_float=D, object_pairs_hook=unique)
    print(json.dumps(audit(data["reports"], data["settlements"], sys.argv[1]), default=str))
