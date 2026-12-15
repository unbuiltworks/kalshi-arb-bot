"""Recorded BTC5m public book depth + trade tape -> per-window arrays (OFFLINE; read-only; untrusted input).

Input: the recorder's hourly files `<dir>/depth/btc5m_YYYYMMDD_HH.depth.jsonl` (UP/YES book snapshots: top-5 bids
and asks) and `<dir>/trades/btc5m_YYYYMMDD_HH.trades.jsonl` (PUBLIC market trades on the UP book; not our fills;
taker side not recorded). Every line is parsed as JSON and only the numeric fields below are kept; nothing in the
data is executed or followed.

Per window (slug `cpc-btc-updown-5m-YYYY-MM-DD-HHMMz`, start = that minute, 300 s):
  book[t]   for t = 0..299 (one per second): the last snapshot received at or before start + t
            -> (bid, ask, bid_sz, ask_sz, {price: size} bids, {price: size} asks) of the UP book;
  trades    [(t_float, price, qty)] received in [start, start + 300);
  outcome   "UP" / "DOWN" when the last snapshot at t >= 290 has UP mid >= 0.90 / <= 0.10, else None
            (not derivable from the book; such windows are reported, never guessed).

DOWN is the complement: DOWN bid = 1 - UP ask, a DOWN buy at x trades against an UP buy at 1 - x."""
from __future__ import annotations

import datetime as dt
import glob
import json
import os
import pickle
from decimal import Decimal as D
from typing import Any, Dict, List

UTC = dt.timezone.utc


def _start(slug: str) -> float:
    # cpc-btc-updown-5m-2026-12-11-0000z
    tail = slug.rsplit("-", 4)[-4:]
    y, m, d, hm = tail
    return dt.datetime(int(y), int(m), int(d), int(hm[:2]), int(hm[2:4]), tzinfo=UTC).timestamp()


def _num(x: Any) -> float:
    v = float(x)
    if v != v or v in (float("inf"), float("-inf")):
        raise ValueError("non-finite")
    return v


def load(root: str, cache: str = None) -> Dict[str, Dict[str, Any]]:
    if cache and os.path.exists(cache):
        with open(cache, "rb") as fh:
            return pickle.load(fh)
    snaps: Dict[str, List[Any]] = {}
    trades: Dict[str, List[Any]] = {}
    for fn in sorted(glob.glob(os.path.join(root, "depth", "*.depth.jsonl"))):
        with open(fn) as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                    slug = str(d["slug"])
                    if not slug.startswith("cpc-btc-updown-5m-"):
                        continue
                    bids = {round(_num(p), 2): _num(s) for p, s in d.get("bids") or []}
                    asks = {round(_num(p), 2): _num(s) for p, s in d.get("asks") or []}
                    snaps.setdefault(slug, []).append((_num(d["recv_t"]), bids, asks))
                except (ValueError, KeyError, TypeError):
                    continue
    for fn in sorted(glob.glob(os.path.join(root, "trades", "*.trades.jsonl"))):
        with open(fn) as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                    slug = str(d["slug"])
                    if not slug.startswith("cpc-btc-updown-5m-"):
                        continue
                    trades.setdefault(slug, []).append((_num(d["recv_t"]), round(_num(d["price"]), 2),
                                                        _num(d["qty"])))
                except (ValueError, KeyError, TypeError):
                    continue
    out: Dict[str, Dict[str, Any]] = {}
    for slug, ss in snaps.items():
        try:
            t0 = _start(slug)
        except (ValueError, IndexError):
            continue
        ss.sort(key=lambda x: x[0])
        book: List[Any] = []
        j, cur = 0, None
        for t in range(300):
            while j < len(ss) and ss[j][0] <= t0 + t:
                cur = ss[j]
                j += 1
            if cur is None or (not cur[1] and not cur[2]):
                book.append(None)
                continue
            #: a one-sided book is real (the market at an extreme): the empty side reads 0.00 / 1.00
            b = max(cur[1]) if cur[1] else 0.0
            a = min(cur[2]) if cur[2] else 1.0
            if not b < a:
                book.append(None)
                continue
            book.append((b, a, cur[1].get(b, 0.0), cur[2].get(a, 0.0), cur[1], cur[2]))
        last = [x for x in ss if t0 + 285 <= x[0] < t0 + 300 and (x[1] or x[2])]
        outcome, fm = None, None
        if last:
            b = max(last[-1][1]) if last[-1][1] else 0.0
            a = min(last[-1][2]) if last[-1][2] else 1.0
            fm = (a + b) / 2
            outcome = "UP" if (b >= 0.90 or (not last[-1][2] and b >= 0.5)) else (
                "DOWN" if (a <= 0.10 or (not last[-1][1] and a <= 0.5)) else None)
        tr = sorted((x[0] - t0, x[1], x[2]) for x in trades.get(slug, []) if t0 <= x[0] < t0 + 300)
        cover = sum(1 for x in book if x is not None)
        out[slug] = {"slug": slug, "t0": t0, "book": book, "trades": tr, "outcome": outcome, "cover_s": cover,
                     "final_mid": fm}
    if cache:
        with open(cache, "wb") as fh:
            pickle.dump(out, fh)
    return out


def complete(ws: Dict[str, Dict[str, Any]], min_cover: int = 290) -> List[Dict[str, Any]]:
    """Windows with a book on >= min_cover of the 300 seconds (partial first/last hour windows dropped)."""
    return [ws[k] for k in sorted(ws) if ws[k]["cover_s"] >= min_cover]


def two_sided(bk: Any) -> bool:
    return bk is not None and 0 < bk[0] < bk[1] < 1


def side_quotes(bk: Any) -> Dict[str, Dict[str, float]]:
    b, a = bk[0], bk[1]
    return {"UP": {"bid": b, "ask": a, "mid": (a + b) / 2},
            "DOWN": {"bid": round(1 - a, 2), "ask": round(1 - b, 2), "mid": 1 - (a + b) / 2}}


def dec_book(bk: Any) -> Dict[str, Any]:
    """The executor's book shape (UP terms) with top-of-book sizes."""
    return {"bid": D(str(bk[0])), "ask": D(str(bk[1])), "bid_shares": D(str(round(bk[2], 2))),
            "ask_shares": D(str(round(bk[3], 2))), "age_s": 0.1}
