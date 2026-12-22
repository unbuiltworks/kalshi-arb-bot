"""Offline, single-order counterfactual on the YES book. No trading imports."""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal as D
import gzip
import json
from pathlib import Path

import hftbacktest as h
import numpy as np
from hftbacktest.order import PARTIALLY_FILLED, REJECTED

from .frames import direction, public_row

NS = 1_000_000_000
BASE = 10 * NS
STATE = {h.NEW: "resting", h.EXPIRED: "expired", h.CANCELED: "cancelled",
         h.FILLED: "filled", PARTIALLY_FILLED: "partial", REJECTED: "rejected"}


def units(x):
    n = D(str(x)) * 100
    if not n.is_finite() or n != n.to_integral_value() or not 0 < n <= 10**12:
        raise ValueError("expected positive cent grid")
    return int(n)


def ticks(x):
    p = units(x)
    if p >= 100:
        raise ValueError("invalid binary quote")
    return p


def book(row):
    def side(key, reverse):
        if not isinstance(row.get(key), list):
            raise ValueError("missing side of book")
        pairs = [(ticks(px), units(sz)) for px, sz in row[key]]
        if not pairs or [p for p, _ in pairs] != sorted({p for p, _ in pairs}, reverse=reverse):
            raise ValueError("empty, duplicate or unordered book")
        return dict(pairs)
    bids, asks = side("bids", True), side("asks", False)
    if max(bids) >= min(asks):
        raise ValueError("locked or crossed")
    return bids, asks


def _clock(row):
    stamp = D(str(row["recv_t"]))
    if not stamp.is_finite() or not 0 <= stamp < 10**10:
        raise ValueError("bad receipt time")
    return int(stamp * NS)


def feed(rows):
    """Use receipt sequence on both clocks. A trade's older venue time never
    gets backdated. Market data have no calibrated exchange latency here.
    Quantities are integer hundredths to preserve fractional partial fills.
    """
    if len(rows) < 2 or rows[0]["kind"] != "depth" or not rows[0]["slug"]:
        raise ValueError("need initial book and later evidence")
    start, events = _clock(rows[0]), []
    last, prev, counts = 0, ({}, {}), Counter()
    for row in rows:
        t = _clock(row) - start
        if t < last or t > 300 * NS or row["slug"] != rows[0]["slug"]:
            raise ValueError("mixed window or unsorted receipt times")
        if t == 0 and counts["books"]:
            raise ValueError("ambiguous first decision timestamp")
        counts["max_gap_ns"] = max(counts["max_gap_ns"], t - last)
        last = t

        def emit(kind, px, size):
            # Local and exchange timestamps are both the recorded receipt.
            events.append((kind | h.EXCH_EVENT | h.LOCAL_EVENT, BASE+t, BASE+t,
                           px / 100, size, 0, 0, 0))

        if row["kind"] == "depth":
            curr = book(row)
            for flags, old, new in zip((h.BUY_EVENT, h.SELL_EVENT), prev, curr):
                for px in sorted(old.keys() - new.keys()):
                    emit(h.DEPTH_EVENT | flags, px, 0)
            for flags, old, new in zip((h.BUY_EVENT, h.SELL_EVENT), prev, curr):
                for px, size in new.items():
                    if old.get(px) != size:
                        emit(h.DEPTH_EVENT | flags, px, size)
            prev = curr
            counts["books"] += 1
        elif row["kind"] == "trade" and row.get("public") is True:
            side = direction(row.get("taker_side"))
            if not side:
                counts["ignored_direction"] += 1
                continue
            emit(h.TRADE_EVENT | (h.BUY_EVENT if side == "BUY" else h.SELL_EVENT),
                 ticks(row["price"]), units(row["qty"]))
            counts["prints"] += 1
        else:
            raise ValueError("unexpected or non-public event")
    if last <= 1:
        raise ValueError("empty horizon")
    # Final clock marker has no trade or change in displayed liquidity.
    p = max(prev[0])
    t = last + 1
    emit(h.DEPTH_EVENT | h.BUY_EVENT, p, prev[0][p])
    return np.array(events, dtype=h.event_dtype), last, dict(counts)


def replay(rows, side, qty, behind, *, entry_ms, response_ms, cancel_ms=None):
    """Rest at touch or behind. Each run is independent and uses only
    the first book for price selection. Cancellation time is from decision.
    """
    if side not in ("UP", "DOWN") or type(behind) is not int or behind < 0:
        raise ValueError("invalid order")
    for ms in (entry_ms, response_ms, cancel_ms):
        if ms is not None and (type(ms) is not int or not 0 <= ms <= 300_000):
            raise ValueError("invalid delay")
    data, end, counts = feed(rows)
    bids, asks = book(rows[0])
    px = max(bids) - behind if side == "UP" else min(asks) + behind
    visible = (bids if side == "UP" else asks)
    if not 0 < px < 100 or px < min(bids) or px > max(asks):
        raise ValueError("price outside recorded depth")
    lots = units(qty)
    entry, response = entry_ms * 10**6, response_ms * 10**6
    if entry + response + 1 >= end:
        raise ValueError("horizon before acknowledgement")
    if cancel_ms is not None and not entry + response + 1 < cancel_ms * 10**6 < end:
        raise ValueError("unobservable cancel request")
    asset = (h.BacktestAsset().data(data).linear_asset(1.0)
             .constant_order_latency(entry, response).risk_adverse_queue_model()
             .partial_fill_exchange().tick_size(.01).lot_size(1.0))
    sim = h.HashMapMarketDepthBacktest([asset])
    try:
        def advance(dt):
            if sim.elapse(dt) != 0:
                raise RuntimeError("feed exhausted")
        advance(1)
        submit = sim.submit_buy_order if side == "UP" else sim.submit_sell_order
        if submit(0, 1, px/100, lots, h.GTX, h.LIMIT, False):
            raise RuntimeError("simulated submission failed")
        cancelled, prior = False, 0
        if cancel_ms is not None:
            advance(cancel_ms * 10**6 - 1)
            o = sim.orders(0).get(1)
            if o is None:
                raise RuntimeError("no acknowledgement")
            prior = lots - o.leaves_qty
            if o.status in (h.NEW, PARTIALLY_FILLED):
                if sim.cancel(0, 1, False):
                    raise RuntimeError("simulated cancel failed")
                cancelled = True
        advance(BASE + end - sim.current_timestamp)
        o = sim.orders(0).get(1)
        if o is None or o.status not in STATE:
            raise RuntimeError("unknown simulated order state")
        filled = lots - o.leaves_qty
        if not prior <= filled <= lots or filled != round(filled):
            raise RuntimeError("impossible order leaves")
        if o.status == h.FILLED and filled != lots:
            raise RuntimeError("inconsistent final quantity")
        pending = cancelled and o.status in (h.NEW, PARTIALLY_FILLED)
        return dict(mode="modeled_only", side=side, price=(px if side == "UP" else 100-px)/100,
                    behind=behind, ahead=visible.get(px, 0)/100, filled=filled/100,
                    state=STATE[o.status], cancel_requested=cancelled, cancel_pending=pending,
                    observed_after_cancel_request=(filled-prior)/100 if cancelled else 0,
                    horizon_ms=end/1e6, entry_ms=entry_ms, response_ms=response_ms, **counts)
    finally:
        sim.close()


def read_rows(path, slug):
    """One market and one input format per file. Never merge overlapping feeds."""
    opener = gzip.open if path.suffix == ".gz" else open
    gap = started = False
    source, seen = None, set()
    with opener(path, "rt") as f:
        for line in f:
            row = json.loads(line)
            fmt = "raw" if "frame" in row else "md" if "k" in row else "calib"
            if source is not None and source != fmt:
                raise ValueError("mixed sources")
            source = fmt
            if fmt == "raw":
                row = public_row(row["frame"], row["recv_t"])
            if fmt == "md":
                if row.get("m") not in (slug, "*"):
                    continue
                if row.get("v") != 1:
                    raise ValueError("unsupported md_capture version")
                if row["k"] in ("gap", "session") or row.get("ooo"):
                    gap = started
                    continue
                if row["k"] not in ("book", "trade") or row["m"] != slug:
                    continue
                if gap:
                    raise ValueError("gap or reconnect inside market span")
                t = D(str(row["rw"])) / NS
                if row["k"] == "book":
                    row = dict(kind="depth", slug=slug, recv_t=t, bids=row["b"], asks=row["a"])
                else:
                    tid = row.get("id")
                    if tid is not None:
                        if tid in seen:
                            raise ValueError("repeated trade id")
                        seen.add(tid)
                    row = dict(kind="trade", public=True, slug=slug, recv_t=t,
                               price=row["px"], qty=row["qty"], taker_side=row.get("side"))
            if row.get("slug") != slug:
                continue
            if row.get("kind") == "gap":
                gap = started
            if row.get("kind") in ("depth", "trade"):
                if gap:
                    raise ValueError("gap inside market span")
                started |= row["kind"] == "depth"
                if started:
                    yield row


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("slug")
    p.add_argument("--qty", required=True)
    p.add_argument("--entry-ms", type=int, required=True)
    p.add_argument("--response-ms", type=int, required=True)
    p.add_argument("--cancel-ms", type=int)
    args = p.parse_args()
    rows = list(read_rows(args.file, args.slug))
    for side in ("UP", "DOWN"):
        for n in (0, 1):
            try:
                result = replay(rows, side, args.qty, n, entry_ms=args.entry_ms,
                                response_ms=args.response_ms, cancel_ms=args.cancel_ms)
            except ValueError as err:
                result = dict(side=side, behind=n, unknown=str(err), mode="modeled_only")
            print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
