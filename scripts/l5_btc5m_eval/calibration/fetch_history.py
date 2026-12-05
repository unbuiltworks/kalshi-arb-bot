#!/usr/bin/env python3
"""Public-history pull for the BTC 5-minute up/down calibration study.

READ-ONLY. Unauthenticated public GETs only, paced <= 2 req/s. No orders,
no credentials.

WHY TWO VENUES
  Polymarket US (gateway.polymarket.us, our venue, slugs
  cpc-btc-updown-5m-YYYY-MM-DD-HHMMz) serves NO historical price or print
  endpoint: /v1/markets/<slug>/{trades,prices-history,price-history,chart,
  history} all return 404 (re-probed 2026-12-05; src/l5_flow_hypothesis.py
  records the same for /trades,/history,/ohlc,/candles,/price-history). The
  gateway does serve each resolved window's outcome (one GET per slug).
  The only public PRICE PATH for the same 5-minute BTC windows is the
  international Polymarket CLOB (slugs btc-updown-5m-<unix start>), which
  settles on a Chainlink BTC/USD 60 s TWAP instead of the CF BRTI 60-print
  average. Its taker prints (data-api.polymarket.com/v2/trades) are used as
  a PROXY price path; tools/compare step checks how well it tracks our own
  PMUS book and how often the two venues' outcomes agree.

Modes
  intl  : gamma-api markets (batched 40 slugs/request, closed=true) ->
          conditionId, outcomePrices; then v2/trades?condition=<id> pages
          (newest first, 1000/page) until the page reaches window_start-120s.
          Stored compact, one gz JSON per window:
          {slug, ws, cond, outcomePrices, n_pages, trades:[[ts, oi, s, px, sz]]}
          oi = outcome index (0 Up, 1 Down), s = +1 taker BUY / -1 taker SELL.
  pmus  : GET gateway /v1/market/slug/<cpc slug> -> outcome + strike/settle,
          one JSON line per window (skips slugs already in the repo file
          data/pmus_crypto_hourly/5m_btc.jsonl.gz unless --all).

Usage
  fetch_history.py intl --start 2026-11-27T18:00 --end 2026-12-05T18:00 --out DIR
  fetch_history.py pmus --start ... --end ... --out DIR
Resumable: existing per-window files are skipped.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO, "src"))
try:  # reuse the repo's public GET TLS context (honours the CA env var)
    from pmus_sports_collector import _ssl_context  # type: ignore
except Exception:  # pragma: no cover
    import ssl

    def _ssl_context():
        return ssl.create_default_context()

GAMMA = "https://gamma-api.polymarket.com/markets"
TRADES = "https://data-api.polymarket.com/v2/trades"
PMUS = "https://gateway.polymarket.us/v1/market/slug/"
MIN_INTERVAL = 0.55  # seconds between requests (<= ~1.8 req/s)
_last = [0.0]
CTX = _ssl_context()


def get_json(url: str, tries: int = 4):
    for k in range(tries):
        wait = MIN_INTERVAL - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        req = urllib.request.Request(url, headers={"User-Agent": "research-client"})
        try:
            with urllib.request.urlopen(req, context=CTX, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {"_http": 404}
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(3 * (k + 1))
                continue
            raise
        except Exception:
            time.sleep(3 * (k + 1))
    return None


def slots(start: str, end: str):
    a = int(datetime.fromisoformat(start).replace(tzinfo=timezone.utc).timestamp())
    b = int(datetime.fromisoformat(end).replace(tzinfo=timezone.utc).timestamp())
    a -= a % 300
    return list(range(b - 300, a - 1, -300))  # newest first


def run_intl(args):
    out = os.path.join(args.out, "intl")
    os.makedirs(out, exist_ok=True)
    todo = [ws for ws in slots(args.start, args.end)
            if not os.path.exists(os.path.join(out, "%d.json.gz" % ws))]
    print("intl windows to fetch:", len(todo), flush=True)
    for i in range(0, len(todo), 40):
        chunk = todo[i:i + 40]
        q = "&".join("slug=btc-updown-5m-%d" % ws for ws in chunk)
        mk = get_json(GAMMA + "?closed=true&limit=100&" + q) or []
        if isinstance(mk, dict):
            mk = []
        by = {m.get("slug"): m for m in mk}
        with open(os.path.join(out, "_gamma_raw.jsonl"), "a") as fh:
            for m in mk:
                fh.write(json.dumps({k: m.get(k) for k in (
                    "slug", "conditionId", "clobTokenIds", "outcomes", "outcomePrices",
                    "closed", "closedTime", "eventStartTime", "endDate", "volume",
                    "feeSchedule", "orderPriceMinTickSize", "description")}) + "\n")
        for ws in chunk:
            m = by.get("btc-updown-5m-%d" % ws)
            path = os.path.join(out, "%d.json.gz" % ws)
            if not m:
                with gzip.open(path, "wt") as fh:
                    json.dump({"slug": "btc-updown-5m-%d" % ws, "ws": ws, "missing": True}, fh)
                continue
            trades, cur, pages, ok = [], None, 0, True
            while True:
                url = TRADES + "?condition=%s&limit=1000" % m["conditionId"]
                if cur:
                    url += "&cursor=" + urllib.parse.quote(cur)
                d = get_json(url)
                if not d or "data" not in d:
                    ok = False
                    break
                pages += 1
                for r in d["data"]:
                    trades.append([int(r["timestamp"]), int(r.get("outcome_index", 0)),
                                   1 if r.get("side") == "BUY" else -1,
                                   float(r["price"]), float(r["size"])])
                pg = d.get("pagination") or {}
                oldest = min((t[0] for t in trades), default=ws)
                if not pg.get("has_more") or oldest < ws - 120 or pages >= 12:
                    break
                cur = pg.get("next_cursor")
                if not cur:
                    break
            trades.sort()
            if not ok:
                continue  # retry on a later run
            with gzip.open(path, "wt") as fh:
                json.dump({"slug": m["slug"], "ws": ws, "cond": m["conditionId"],
                           "outcomePrices": m.get("outcomePrices"), "n_pages": pages,
                           "trades": trades}, fh)
        print(datetime.now(timezone.utc).strftime("%H:%M:%S"), "done", min(i + 40, len(todo)),
              "/", len(todo), flush=True)


def pmus_slug(ws: int) -> str:
    return "cpc-btc-updown-5m-" + datetime.fromtimestamp(ws, timezone.utc).strftime(
        "%Y-%m-%d-%H%Mz")


def run_pmus(args):
    out = os.path.join(args.out, "pmus")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "pmus_5m_btc.jsonl")
    have = set()
    if os.path.exists(path):
        have |= {json.loads(l)["slug"] for l in open(path)}
    repo_f = os.path.join(REPO, "data/pmus_crypto_hourly/5m_btc.jsonl.gz")
    if os.path.exists(repo_f) and not args.all:
        have |= {json.loads(l)["slug"] for l in gzip.open(repo_f, "rt")}
    todo = [ws for ws in slots(args.start, args.end) if pmus_slug(ws) not in have]
    print("pmus windows to fetch:", len(todo), flush=True)
    with open(path, "a") as fh:
        for n, ws in enumerate(todo):
            d = get_json(PMUS + pmus_slug(ws))
            if d is None:
                continue
            m = (d or {}).get("market") or {}
            apt = m.get("assetPriceTerms") or {}
            row = {"slug": pmus_slug(ws), "http": d.get("_http", 200),
                   "outcomePrices": m.get("outcomePrices"), "closed": m.get("closed"),
                   "ptb": (apt.get("priceToBeat") or {}).get("value"),
                   "settle": (apt.get("settlementPrice") or {}).get("value"),
                   "idx": apt.get("indexSymbol"), "feeCoefficient": m.get("feeCoefficient")}
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            if n % 100 == 0:
                print("pmus", n, "/", len(todo), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["intl", "pmus"])
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    (run_intl if a.mode == "intl" else run_pmus)(a)


if __name__ == "__main__":
    main()
