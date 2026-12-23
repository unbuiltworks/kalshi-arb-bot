"""Offline S04/S08/S09/S10. Attribute a completed PMUS market to the first
equal position and subsequent acquisitions. Never treat a quote as a fill.

One sanitized record per distinct SESSION_REPORT. w identifies the window.
fills rows are (venue lastTransactTime UTC, side, filled_qty, venue avgPx,
commission, sent_post_only) for distinct terminal orders, each fully filled.
Use the terminal event as an ordering proxy. Group equal timestamps. c and
fee are report fills_cost_usd (ex commission) and venue_fees.total_usd.
v is the matching retired VENUE_SETTLEMENT_PX tuple (yes_value, up_qty,
dn_qty, cost_total including commission, settlement_pnl), absent on skips.
No assumed credits. This is accounting, not a simulation of earlier exits.
"""
from decimal import Decimal as D, InvalidOperation
import re
from itertools import groupby

from src import l5_btc5m_attribution as A
from src import l5_btc5m_winwin_seed as W


def number(x):
    try:
        n = D(str(x))
    except InvalidOperation as exc:
        raise ValueError("missing amount") from exc
    if not n.is_finite() or n < 0:
        raise ValueError("invalid amount")
    return n


def contribution(row):
    orders = row["fills"]
    reported = number(row["c"]), number(row["fee"])
    if not orders:
        if row.get("v") is not None or any(reported):
            raise ValueError("inconsistent skip")
        return {"status": "NO_FILL", "net": D(0)}
    if not row.get("v"):
        raise ValueError("missing settlement")
    yes, up, down, cost, net = row["v"]
    yes = number(yes)
    if yes not in (0, 1):
        raise ValueError("not a binary final")
    q = dict(UP=D(0), DOWN=D(0))
    c = q.copy()
    rows, balanced, floors = [], None, []
    def event(f):
        time = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z", str(f[0]))
        if not time:
            raise ValueError("missing UTC terminal time")
        return time[1], (time[2] or "").ljust(9, "0")

    peak, observations, below_half = None, 0, 0
    for _, batch in groupby(sorted(orders, key=event), key=event):
        for _, side, filled, avg, commission, post_only in batch:
            qty, avg, fee = map(number, (filled, avg, commission))
            if side not in q or qty <= 0 or not 0 < avg < 1 or not isinstance(post_only, bool):
                raise ValueError("invalid terminal order")
            spend = qty * (avg if side == "UP" else 1 - avg)
            rows.append(dict(side=side, qty=qty, cost=spend, fee=fee, maker=post_only))
            q[side] += qty
            c[side] += spend + fee
        minimum = W.floor(q, c)
        if peak is not None and peak > 0:
            observations += 1
            below_half += minimum < peak / 2
        peak = minimum if peak is None else max(peak, minimum)
        if balanced is None and q["UP"] == q["DOWN"]:
            balanced = len(rows)
        if balanced is not None:
            floors.append(minimum)
    gross = sum(f["cost"] for f in rows)
    fees = sum(f["fee"] for f in rows)
    payout = W.payoffs(q, c)
    actual = payout["UP" if yes else "DOWN"]
    if (reported != (gross, fees) or (number(up), number(down)) != (q["UP"], q["DOWN"])
            or number(cost) != gross + fees or actual != D(str(net))):
        raise ValueError("session and settlement disagree")
    result = dict(net=actual, fees=fees, fills=len(rows), up=payout["UP"], down=payout["DOWN"],
                  floor=min(payout.values()), peak=peak, observed=observations,
                  below_half=below_half, post_only=sum(r["maker"] for r in rows))
    if balanced is None:
        return dict(result, status="ONE_SIDE" if not min(q.values()) else "NEVER_EQUAL")
    # No residual exists at the split. All later unmatched inventory belongs
    # to the later acquisition block. Fees on the opening have already been paid.
    later = rows[balanced:]
    attr = A.attribute(later, bool(yes))
    if not attr["ok"] or attr["net_usd"] != actual - floors[0]:
        raise ValueError("later fills cannot be reconciled")
    return dict(result, status="BALANCED_ONCE", first=floors[0], later=attr["net_usd"],
                later_matched=attr["matched"]["pnl"], later_residual=attr["unmatched"]["pnl"],
                later_fee=attr["fees_usd"], later_orders=len(later),
                later_makers=sum(r["maker"] for r in later),
                floor_change=floors[-1]-floors[0], low_after=min(floors))


def audit(records):
    by_window = {}
    for row in records:
        w = row["w"]
        if not w or w in by_window:
            raise ValueError("missing or duplicate window")
        by_window[w] = contribution(row)
    return by_window
