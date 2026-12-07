#!/usr/bin/env python3
"""Recover the Friday reference ledger from Railway log exports (read-only).

Campaign btc5m-campaign-20261204-1505z, service l5-btc5m-live, deployment
e38cf464-bbd4-4e5d-97ee-cee8b772302a, commit 99e4a7bc3.

Inputs (NOT committed; raw Railway `get-logs` JSON exports, schema
{"deploy": [{"timestamp", "message"}, ...]}):
  --reports  one file holding the 24 L5_BTC5M_SESSION_REPORT lines
  --steps    one or more files holding the L5_BTC5M_STEP lines
  --baseline reports/l5_btc5m_campaign_1505z_baseline_metrics.json
             (git show origin/release/pmdata-analysis-oneshot:<path>); used
             ONLY for the venue-settled winner and settled P&L per window.

Outputs (derived from our own orders/fills; committed under data/):
  orders.csv      every submitted order (379), venue-confirmed terminal state
  fills.csv       every filled order (194), one row per order
  steps.csv       one row per controller STEP: book top, p_up, action, why
  settlement.csv  per window: winner, settled P&L, settlement source

Fill semantics. The venue reports one terminal record per order. In this
campaign every filled order filled completely (filled_qty == qty for all
194), so one row per order is the full fill sequence at order granularity.
Fill time:
  FILL_TIME_VENUE   venue lastTransactTime of an ORDER_STATE_FILLED order
                    (the last execution on that order; for these single-clip
                    orders that is the fill).
Own price: the venue wire price is the YES price. UP own = avgPx,
DOWN own = 1 - avgPx. `step_seen_utc` is the first controller STEP whose
`fills` listed the order (blank when it filled after the last STEP, i.e.
during the close cancel).

Nothing is interpolated. A row exists only where the venue order record
shows filled_qty > 0.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
from datetime import datetime
from decimal import Decimal as D

MARKET_RE = re.compile(r"cpc-btc-updown-5m-(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})z$")


def ts(s):
    s = s.replace("Z", "+00:00")
    m = re.match(r"(.*\.\d{6})\d*(\+00:00)$", s)
    if m:
        s = m.group(1) + m.group(2)
    return datetime.fromisoformat(s)


def wstart(market):
    m = MARKET_RE.search(market)
    return datetime.fromisoformat("%sT%s:%s:00+00:00" % m.groups())


def bodies(path, label):
    with open(path) as fh:
        rows = json.load(fh)["deploy"]
    for r in rows:
        msg = r["message"]
        if msg.startswith(label + " "):
            yield json.loads(msg[msg.find("{"):])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reports", required=True)
    ap.add_argument("--steps", nargs="+", required=True)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    steps = {}
    for p in a.steps:
        for b in bodies(p, "L5_BTC5M_STEP"):
            steps[(b["market"], b["utc"])] = b
    seen = {}
    for (mk, utc), b in sorted(steps.items()):
        for f in b.get("fills") or []:
            seen.setdefault(f[3], (utc, b["t_in_window_s"], f))

    reports = {}
    for b in bodies(a.reports, "L5_BTC5M_SESSION_REPORT"):
        prev = reports.get(b["market"])
        if prev is None or b["utc"] >= prev["utc"]:
            reports[b["market"]] = b

    orders, fills = [], []
    for mk in sorted(reports):
        rep, ws = reports[mk], wstart(mk)
        cost = D(0)
        for o in rep["orders"]:
            v = o["venue"]
            ins, last = ts(v["insertTime"]), ts(v["lastTransactTime"])
            fq = D(o["filled_qty"])
            row = dict(window=mk[-5:], market=mk, order_id=o["venue_order_id"], side=o["side"],
                       limit_own=o["price"], qty=o["qty"], filled_qty=o["filled_qty"],
                       post_only=int(bool(o["sent_post_only"])), state=o["state"],
                       venue_state=v["state"], insert_utc=v["insertTime"],
                       last_transact_utc=v["lastTransactTime"],
                       t_insert_s="%.3f" % (ins - ws).total_seconds(),
                       t_last_s="%.3f" % (last - ws).total_seconds(),
                       venue_fee=o["venue_fees"])
            orders.append(row)
            if fq <= 0:
                continue
            assert fq == D(o["qty"]) and o["state"] == "FILLED", (mk, o)
            av = D(v["avgPx"])
            own = av if o["side"] == "UP" else D(1) - av
            cost += fq * own
            s = seen.get(o["venue_order_id"])
            if s:
                assert D(s[2][1]) == fq and D(s[2][2]) == own, (mk, o, s)
            fills.append(dict(window=mk[-5:], market=mk, order_id=o["venue_order_id"],
                              fill_utc=v["lastTransactTime"],
                              t_fill_s="%.3f" % (last - ws).total_seconds(),
                              time_source="FILL_TIME_VENUE", side=o["side"],
                              qty=str(fq), own_price=str(own.quantize(D("0.0001"))),
                              limit_own=o["price"], venue_yes_avg_px=v["avgPx"],
                              liquidity="MAKER" if o["sent_post_only"] else "TAKER",
                              t_insert_s=row["t_insert_s"], venue_fee=o["venue_fees"],
                              step_seen_utc=s[0] if s else "",
                              step_seen_t_s=s[1] if s else ""))
        # the lane's own venue-confirmed cost must be reproduced exactly
        assert cost == D(rep["fills_cost_usd"]), (mk, cost, rep["fills_cost_usd"])
    fills.sort(key=lambda r: (r["market"], r["fill_utc"], r["order_id"]))

    srows = []
    for (mk, utc), b in sorted(steps.items()):
        sz = b.get("sizing") or {}
        sr = sz.get("side_refusals") or {}
        ps = sz.get("payoff_sizing") or {}
        srows.append(dict(window=mk[-5:], utc=utc, t_s=b["t_in_window_s"],
                          yes_bid=b.get("bid") or "", yes_ask=b.get("ask") or "",
                          p_up="" if b.get("p_up") is None else "%.4f" % b["p_up"],
                          action=b["action"], why=b["why"],
                          placed=";".join("%s@%sx%s" % (p[0], p[1], p[2]) for p in b.get("placed") or []),
                          refused=";".join(str(x) for x in b.get("refused") or []),
                          up_refusal=sr.get("UP") or "", down_refusal=sr.get("DOWN") or "",
                          up_sizing=(ps.get("UP") or {}).get("why", ""),
                          down_sizing=(ps.get("DOWN") or {}).get("why", ""),
                          yes_bid_shares=(b.get("depth_at_decision") or {}).get("bid_shares") or "",
                          yes_ask_shares=(b.get("depth_at_decision") or {}).get("ask_shares") or "",
                          placed_ids=";".join(p[3] for p in b.get("placed") or []),
                          fills_seen_ids=";".join(f[3] for f in b.get("fills") or []),
                          n_fills_seen=len(b.get("fills") or []),
                          n_cancelled=len(b.get("cancelled") or [])))

    with open(a.baseline) as fh:
        base = json.load(fh)
    setl = [dict(window=w["window"], market=w["market"], winner=w["winner"],
                 settled_net_usd=w["settled_net_usd"], settled_source=w["settled_source"])
            for w in base["windows"]]

    def dump(name, rows):
        with open(os.path.join(a.out, name), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)

    dump("orders.csv", orders)
    dump("fills.csv", fills)
    dump("steps.csv", srows)
    dump("settlement.csv", setl)
    mk_ = sum(1 for f in fills if f["liquidity"] == "MAKER")
    print("orders=%d fills=%d maker=%d taker=%d steps=%d windows=%d" % (
        len(orders), len(fills), mk_, len(fills) - mk_, len(srows), len(reports)))


if __name__ == "__main__":
    main()
