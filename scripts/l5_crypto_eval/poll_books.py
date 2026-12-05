"""Bounded read-only book poller for crypto opportunity screening.

PUBLIC unsigned GETs only (gw.py, paced <= 2/s). BOOK STATE ONLY: never a
fill, never P&L. Writes JSONL rows to OUT/books.jsonl and programme/event
snapshots to OUT/meta.jsonl.

Markets polled each round:
  * up/down current window for btc/eth/sol/xrp x {5m, 15m} every FAST_S
    (BTC 5m is the comparison baseline, measured identically)
  * up/down current window x {1h, 1d} every SLOW_S
  * ladder legs (strike / range / hit) nearest 0.50, re-picked from the
    public events listing every DISCOVER_S, every SLOW_S

Usage: python3 poll_books.py OUT_DIR MINUTES
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(__file__))
import gw  # noqa: E402

OUT = sys.argv[1]
MINUTES = float(sys.argv[2]) if len(sys.argv) > 2 else 35
FAST_S, SLOW_S, DISCOVER_S, INC_S = 12.0, 30.0, 300.0, 300.0
MAX_LEVELS = 30
PREFIX = {"btc": "cpc-btc", "eth": "cpceth-eth", "sol": "cpcsol-sol",
          "xrp": "cpcxrp-xrp"}
# ladder series -> number of near-0.5 legs sampled
LADDERS = {"btc-strike-hourly": 1, "eth-strike-hourly": 1,
           "btc-range-hourly": 1,
           "btc-strike-daily": 2, "eth-strike-daily": 2,
           "sol-strike-daily": 1, "xrp-strike-daily": 1,
           "btc-range-daily": 1, "eth-range-daily": 1,
           "btc-strike-weekly": 1, "eth-strike-weekly": 1,
           "sol-strike-weekly": 1, "btc-range-weekly": 1,
           "btc-hit-weekly": 1, "eth-hit-weekly": 1}


def updown_slug(asset, hz, now):
    p = PREFIX[asset]
    if hz == "1d":
        d = now.replace(hour=22, minute=0, second=0, microsecond=0)
        if now < d:
            d -= dt.timedelta(days=1)
        return f"{p}-updown-1d-{d:%Y-%m-%d}-2200z"
    step = {"5m": 5, "15m": 15, "1h": 60}[hz]
    b = now.replace(second=0, microsecond=0)
    b -= dt.timedelta(minutes=b.minute % step)
    return f"{p}-updown-{hz}-{b:%Y-%m-%d-%H%M}z"


def long_quote(m):
    for s in m.get("marketSides") or []:
        if s.get("long"):
            q = (s.get("quote") or {}).get("value") or s.get("price")
            try:
                return float(q)
            except (TypeError, ValueError):
                return None
    return None


def spot_index(fm, back_s=40):
    """Venue's public copy of the settlement index (1 s candles)."""
    frm = int(time.time()) - back_s
    d = gw.safe("/v1/asset-prices/history?" + "&".join(
        f"assets=crypto:{a}" for a in PREFIX) +
        f"&from={frm}&to=0&bucket=ASSET_PRICE_BUCKET_1S")
    last = {}
    rows = {}
    for ser in (d.get("series") or []) if isinstance(d, dict) else []:
        sym = str(((ser or {}).get("asset") or {}).get("symbol") or "").lower()
        pts = []
        for c in (ser or {}).get("candles") or []:
            try:
                if int(c.get("tickCount") or 0) <= 0:
                    continue
                ts = c.get("time") or c.get("t") or c.get("timestamp")
                px = (c.get("close") or {})
                px = float(px.get("value") if isinstance(px, dict) else px)
                pts.append([ts, px])
            except Exception:  # noqa: BLE001
                pass
        rows[sym] = pts
        if pts:
            last[sym] = pts[-1][1]
    fm.write(json.dumps({"kind": "index", "t": time.time(), "series": rows,
                         "err": (d or {}).get("_err") if isinstance(d, dict)
                         else None}) + "\n")
    fm.flush()
    return last


def _terms(m):
    a = m.get("assetPriceTerms") or {}

    def f(k):
        v = a.get(k)
        try:
            return float(v.get("value")) if isinstance(v, dict) else None
        except (TypeError, ValueError):
            return None
    return f("strike"), f("rangeLower"), f("rangeUpper")


def discover(fm, spot):
    d = gw.safe("/v1/events?categories=crypto&active=true&closed=false"
                "&limit=100&offset=0")
    evs = d.get("events") if isinstance(d, dict) else None
    if not evs:
        return None
    picks = {}
    now = dt.datetime.now(dt.timezone.utc)
    for e in evs:
        s = e.get("seriesSlug")
        if s not in LADDERS:
            continue
        try:
            end = dt.datetime.fromisoformat(e["endDate"].replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            continue
        if end <= now + dt.timedelta(minutes=3):
            continue      # leave a closing hourly ladder for the next one
        legs = []
        asset = s.split("-")[0]
        sp = spot.get(asset)
        for m in e.get("markets") or []:
            q = long_quote(m)
            k, lo, hi = _terms(m)
            if "strike" in s and sp and k:
                legs.append((abs(k - sp) / sp, m.get("slug"), q))
            elif "range" in s and sp and (lo or hi):
                inside = (lo is None or lo <= sp) and (hi is None or sp <= hi)
                if inside:
                    legs.append((0.0, m.get("slug"), q))
            elif q is not None and 0.03 < q < 0.97:
                legs.append((abs(q - 0.5), m.get("slug"), q))
        legs.sort()
        prev = picks.get(s)
        if prev and prev["end"] <= e["endDate"]:
            continue      # keep the earliest still-open ladder of a series
        picks[s] = {"event": e.get("slug"), "end": e["endDate"],
                    "legs": [x[1] for x in legs[:LADDERS[s]]],
                    "quotes": [x[2] for x in legs[:LADDERS[s]]],
                    "n_legs": len(e.get("markets") or [])}
    fm.write(json.dumps({"kind": "discover", "t": time.time(),
                         "picks": picks}) + "\n")
    fm.flush()
    return picks


def book(slug, family):
    t0 = time.time()
    d = gw.safe(f"/v1/markets/{slug}/book")
    md = d.get("marketData") if isinstance(d, dict) else None
    if not md:
        return {"t": t0, "slug": slug, "fam": family,
                "err": (d or {}).get("_err")}

    def lv(xs):
        out = []
        for x in (xs or [])[:MAX_LEVELS]:
            try:
                out.append([float(x["px"]["value"]), float(x["qty"])])
            except Exception:  # noqa: BLE001
                pass
        return out
    st = md.get("stats") or {}
    return {"t": t0, "slug": slug, "fam": family, "state": md.get("state"),
            "b": lv(md.get("bids")), "a": lv(md.get("offers")),
            "shares": st.get("sharesTraded"),
            "last": (st.get("lastTradePx") or {}).get("value")
            if isinstance(st.get("lastTradePx"), dict) else st.get("lastTradePx"),
            "oi": st.get("openInterest")}


def incentives(fm, slugs):
    rows = []
    for i in range(0, len(slugs), 20):
        q = "&".join("symbols=" + urllib.parse.quote(s) for s in slugs[i:i + 20])
        d = gw.safe("/v1/incentives?page_size=200&" + q)
        rows.extend((d or {}).get("programs") or [])
    fm.write(json.dumps({"kind": "incentives", "t": time.time(),
                         "q": slugs, "rows": rows}) + "\n")
    fm.flush()


def main():
    os.makedirs(OUT, exist_ok=True)
    fb = open(os.path.join(OUT, "books.jsonl"), "a")
    fm = open(os.path.join(OUT, "meta.jsonl"), "a")
    stop = time.time() + MINUTES * 60
    picks, t_disc, t_inc, t_slow = None, 0.0, 0.0, 0.0
    spot = {}
    seen = set()
    while time.time() < stop:
        t0 = time.time()
        now = dt.datetime.now(dt.timezone.utc)
        if t0 - t_disc > DISCOVER_S or picks is None:
            spot = spot_index(fm, 40) or spot
            picks = discover(fm, spot) or picks or {}
            t_disc = t0
        jobs = [(updown_slug(a, hz, now), f"updown-{hz}")
                for hz in ("5m", "15m") for a in PREFIX]
        if t0 - t_slow >= SLOW_S:
            t_slow = t0
            spot = spot_index(fm, 35) or spot
            jobs += [(updown_slug(a, hz, now), f"updown-{hz}")
                     for hz in ("1h", "1d") for a in PREFIX]
            for s, p in picks.items():
                jobs += [(leg, s) for leg in p["legs"]]
        for slug, fam in jobs:
            seen.add((slug, fam))
            fb.write(json.dumps(book(slug, fam)) + "\n")
        fb.flush()
        if t0 - t_inc > INC_S:
            t_inc = t0
            incentives(fm, sorted({s for s, _ in jobs}))
        time.sleep(max(0.5, FAST_S - (time.time() - t0)))
    fm.write(json.dumps({"kind": "end", "t": time.time(),
                         "markets": sorted(seen), "gets": gw.COUNT}) + "\n")
    fm.close()
    fb.close()


if __name__ == "__main__":
    main()
