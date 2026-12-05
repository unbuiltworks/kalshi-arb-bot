#!/usr/bin/env python3
"""Paper replay of the PMUS_EDGE_TAKER rule on the keyless prospective
samples written by et_prospective_sampler.py. Read-only; no network.

For every market, walks its samples in time order with the executor's rule:
  ENTRY  when the sampler's frozen-rule decision passes (edge >= class
         threshold, round trip >= 0.5c, fresh intl fair) AND the engine's
         own gates that the sampler does not model hold:
           * minimum displayed touch (PMUS_TWO_SIDED_MIN_TOUCH_QTY, 10) on
             the side's own bid (the exit side);
           * size q = min(q0, displayed entry, displayed exit) >= 0.01;
         one position per market at a time.
  EXIT   at a later sample of the same market: remaining edge (side fair -
         side bid) <= 0, or held >= 30 s and remaining < 1c (or fair not
         usable), or held >= 300 s; SELL at the side's bid, filled only up
         to the displayed bid size (the rest is held to the next sample).
Fees: banker's-rounded per fill (src.pmus_fees.taker_fee_order, the API
schedule) and, separately, a conservative theta 0.11 (the market's
published app coefficient). NOT realized P&L: displayed-book paper fills at
a 4-15 s sample cadence, no queue / latency / rejection modelling.

Usage: et_prospective_analyze.py PROSPECTIVE_DIR [OUT_JSON]
"""
from __future__ import annotations

import collections
import glob
import json
import os
import sys
from decimal import Decimal as D, ROUND_DOWN, ROUND_HALF_EVEN

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from src import pmus_fees as FEES  # noqa: E402

MIN_TOUCH = D("10")
EXIT_S, MAX_HOLD_S, HOLD_EDGE = 30.0, 300.0, D("0.01")


def fee_api(px: D, q: D) -> D:
    return sum(FEES.taker_fee_order([(px, q)]), D(0))


def fee_cons(px: D, q: D) -> D:
    return (D("0.11") * q * px * (1 - px)).quantize(
        D("0.01"), rounding=ROUND_HALF_EVEN)


def side_px(r, side):
    b, a = D(r["pm"]["bid"]), D(r["pm"]["ask"])
    bq, aq = D(r["pm"]["bid_qty"]), D(r["pm"]["ask_qty"])
    if side == "YES":
        return {"ask": a, "bid": b, "ask_qty": aq, "bid_qty": bq}
    return {"ask": 1 - b, "bid": 1 - a, "ask_qty": bq, "bid_qty": aq}


def fair(r, side):
    it = r["intl"]
    sp = D(it["ask"]) - D(it["bid"])
    age = float(r.get("age_s") or 0)
    if sp > D("0.06") or age > 10:
        return None
    half = sp / 2 + D("0.005") + D("0.001") * D(str(round(age, 1)))
    if 2 * half > D("0.05"):
        return None
    p = (D(it["ask"]) + D(it["bid"])) / 2
    return p if side == "YES" else 1 - p


def run(rows):
    by = collections.defaultdict(list)
    for r in rows:
        by[r["slug"]].append(r)
    trades, gated = [], collections.Counter()
    for slug, rs in by.items():
        rs.sort(key=lambda r: r["t"])
        pos = None
        for r in rs:
            if pos is not None:
                sp = side_px(r, pos["side"])
                f = fair(r, pos["side"])
                rem = None if f is None else f - sp["bid"]
                held = r["t"] - pos["t"]
                why = ("edge_gone" if rem is not None and rem <= 0 else
                       "max_hold" if held >= MAX_HOLD_S else
                       "exit_timer" if held >= EXIT_S and (
                           rem is None or rem < HOLD_EDGE) else None)
                if why is None or sp["bid"] <= 0:
                    continue
                q = min(pos["left"], sp["bid_qty"]).quantize(
                    D("0.01"), rounding=ROUND_DOWN)
                if q <= 0:
                    continue
                pos["exits"].append((r["t"], sp["bid"], q, why))
                pos["left"] -= q
                if pos["left"] <= D("0.005"):
                    trades.append(close(pos))
                    pos = None
                continue
            d = r["dec"]
            if not (d.get("usable") and d.get("ok")):
                continue
            side = d["side"]
            sp = side_px(r, side)
            if sp["bid_qty"] < MIN_TOUCH:
                gated["thin_exit_touch_lt_10"] += 1
                continue
            q = min(D(d["q0"]), sp["ask_qty"], sp["bid_qty"]).quantize(
                D("0.01"), rounding=ROUND_DOWN)
            if q < D("0.01"):
                gated["no_size"] += 1
                continue
            pos = {"slug": slug, "lg": r["lg"], "side": side, "t": r["t"],
                   "px": sp["ask"], "q": q, "left": q, "exits": [],
                   "edge": d["edge"], "rt_exp": d["rt"]}
        if pos is not None:
            pos["open_at_end"] = True
            trades.append(close(pos))
    return trades, gated


def close(p):
    sold = sum((q for _, _, q, _ in p["exits"]), D(0))
    gross = sum(((px - p["px"]) * q for _, px, q, _ in p["exits"]), D(0))
    f_api = fee_api(p["px"], p["q"]) + sum(
        (fee_api(px, q) for _, px, q, _ in p["exits"]), D(0))
    f_con = fee_cons(p["px"], p["q"]) + sum(
        (fee_cons(px, q) for _, px, q, _ in p["exits"]), D(0))
    return {"slug": p["slug"], "lg": p["lg"], "side": p["side"],
            "entry_px": str(p["px"]), "q": str(p["q"]),
            "sold": str(sold), "open_at_end": bool(p.get("open_at_end")),
            "hold_s": round((p["exits"][-1][0] - p["t"]) if p["exits"]
                            else 0, 1),
            "exit_why": p["exits"][-1][3] if p["exits"] else None,
            "exit_px": str(p["exits"][-1][1]) if p["exits"] else None,
            "edge": p["edge"][:7], "rt_expected": p["rt_exp"][:7],
            "gross_usd": str(gross.quantize(D("0.0001"))),
            "net_api_usd": str((gross - f_api).quantize(D("0.0001"))),
            "net_cons_usd": str((gross - f_con).quantize(D("0.0001"))),
            "fees_api_usd": str(f_api), "fees_cons_usd": str(f_con)}


def main():
    root = sys.argv[1]
    rows, hours = [], collections.Counter()
    for seg in sorted(glob.glob(os.path.join(root, "seg*"))):
        fp = os.path.join(seg, "samples.jsonl")
        if not os.path.exists(fp):
            continue
        rs = [json.loads(x) for x in open(fp) if x.strip()]
        rows += rs
        span = collections.defaultdict(list)
        for r in rs:
            span[(r["lg"], r["slug"])].append(r["t"])
        for (lg, _), ts in span.items():
            hours[lg] += (max(ts) - min(ts)) / 3600
    trades, gated = run(rows)
    closed = [t for t in trades if not t["open_at_end"]]
    by_lg = {}
    for lg in sorted(set(hours) | {t["lg"] for t in trades}):
        tt = [t for t in closed if t["lg"] == lg]
        by_lg[lg] = {
            "market_hours": round(hours[lg], 2),
            "entries": len([t for t in trades if t["lg"] == lg]),
            "entries_per_market_hour": round(
                len([t for t in trades if t["lg"] == lg]) / hours[lg], 3)
            if hours[lg] else None,
            "closed": len(tt),
            "net_api_usd": str(sum((D(t["net_api_usd"]) for t in tt), D(0))),
            "net_cons_usd": str(sum((D(t["net_cons_usd"]) for t in tt),
                                    D(0))),
            "wins_api": sum(1 for t in tt if D(t["net_api_usd"]) > 0)}
    nets = sorted(D(t["net_api_usd"]) for t in closed)
    out = {"samples": len(rows), "market_hours": round(sum(hours.values()), 2),
           "entries": len(trades), "closed": len(closed),
           "open_at_end": len(trades) - len(closed),
           "gated_by_engine_rules": dict(gated),
           "net_api_usd": str(sum(nets, D(0))),
           "net_cons_usd": str(sum((D(t["net_cons_usd"]) for t in closed),
                                   D(0))),
           "worst_trade_api_usd": str(nets[0]) if nets else None,
           "best_trade_api_usd": str(nets[-1]) if nets else None,
           "by_league": by_lg, "trades": trades,
           "label": "PAPER on displayed public books; not realized"}
    s = json.dumps(out, indent=1)
    if len(sys.argv) > 2:
        open(sys.argv[2], "w").write(s)
    print(json.dumps({k: v for k, v in out.items() if k != "trades"},
                     indent=1))


if __name__ == "__main__":
    main()
