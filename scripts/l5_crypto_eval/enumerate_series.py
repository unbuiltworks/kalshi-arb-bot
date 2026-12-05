"""Enumerate live crypto events/series and crypto liquidity programmes (READ-ONLY).

Public unsigned GETs only, paced <= 2/s (gw.py).

Outputs (into OUT dir, default reports/evidence/crypto_opportunities_20261205):
  series_census.json   per series: asset, family, horizon, open events,
                       markets, example slugs, feeCoefficient / tick / min qty
                       from one market read
  programmes.json      every /v1/incentives row whose slug matches 'cpc'
                       (all crypto products), with terms
  updown_grid.json     existence check of up/down slugs for each asset and
                       horizon around now (5m, 15m, 1h, 1d), so per-day
                       counts are measured, not assumed

Usage: python3 scripts/l5_crypto_eval/enumerate_series.py [OUT]
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(__file__))
import gw  # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
    gw.REPO, "reports/evidence/crypto_opportunities_20261205")
PREFIX = {"btc": "cpc-btc", "eth": "cpceth-eth", "sol": "cpcsol-sol",
          "xrp": "cpcxrp-xrp"}


def events():
    rows, off = [], 0
    while off < 5000:
        d = gw.get(f"/v1/events?categories=crypto&active=true&closed=false"
                   f"&limit=100&offset={off}")
        evs = d.get("events") if isinstance(d, dict) else d
        if not evs:
            break
        rows.extend(evs)
        if len(evs) < 100:
            break
        off += 100
    return rows


def programmes():
    out, tok, pages = [], None, 0
    while pages < 60:
        q = "/v1/incentives?page_size=200&query=cpc"
        if tok:
            q += "&page_token=" + urllib.parse.quote(tok)
        d = gw.get(q)
        pages += 1
        out.extend(d.get("programs") or [])
        tok = d.get("nextPageToken")
        if not tok or not d.get("programs"):
            break
    return out, pages


def market_spec(slug):
    d = gw.safe(f"/v1/market/slug/{slug}")
    m = d.get("market") if isinstance(d, dict) else None
    if not m:
        return {"err": d.get("_err") if isinstance(d, dict) else "none"}
    a = m.get("assetPriceTerms") or {}
    keep = {k: m.get(k) for k in ("feeCoefficient", "minimumTradeQty",
                                  "orderPriceMinTickSize", "marketType",
                                  "startDate", "endDate", "gameStartTime",
                                  "closed", "active")}
    keep["assetPriceTerms"] = {k: a.get(k) for k in a}
    keep["description"] = (m.get("description") or "")[:600]
    return keep


def grid(now):
    """Probe a few up/down slugs per asset x horizon around now."""
    res = {}
    for a, p in PREFIX.items():
        for hz, step in (("5m", 5), ("15m", 15), ("1h", 60)):
            base = now.replace(second=0, microsecond=0)
            base -= dt.timedelta(minutes=base.minute % step if step < 60
                                 else base.minute)
            probes = [base + dt.timedelta(minutes=k * step) for k in (-2, 0, 1)]
            for t in probes:
                slug = f"{p}-updown-{hz}-{t:%Y-%m-%d-%H%M}z"
                d = gw.safe(f"/v1/market/slug/{slug}")
                m = d.get("market") if isinstance(d, dict) else None
                res[slug] = ({"exists": True, "closed": m.get("closed"),
                              "fee": m.get("feeCoefficient"),
                              "ptb": ((m.get("assetPriceTerms") or {})
                                      .get("priceToBeat") or {}).get("value"),
                              "settle": ((m.get("assetPriceTerms") or {})
                                         .get("settlementPrice") or {}).get("value"),
                              "outcomePrices": m.get("outcomePrices")}
                             if m else {"exists": False,
                                        "err": (d or {}).get("_err")})
    return res


def main():
    os.makedirs(OUT, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    evs = events()
    by = collections.defaultdict(lambda: {"events": 0, "markets": 0,
                                          "examples": [], "event_slugs": []})
    for e in evs:
        s = e.get("seriesSlug") or "?"
        b = by[s]
        b["events"] += 1
        b["markets"] += len(e.get("markets") or [])
        b["event_slugs"].append(e.get("slug"))
        for m in (e.get("markets") or [])[:2]:
            if len(b["examples"]) < 3:
                b["examples"].append(m.get("slug"))
        b.setdefault("end_dates", []).append(e.get("endDate"))
    # one spec read per series (first example)
    for s, b in by.items():
        if b["examples"]:
            b["spec"] = market_spec(b["examples"][0])
    progs, pages = programmes()
    g = grid(now)
    census = {"t": now.isoformat(), "label": "PUBLIC venue listing; facts only",
              "n_events": len(evs), "series": by}
    json.dump(census, open(os.path.join(OUT, "series_census.json"), "w"),
              indent=1, default=str)
    json.dump({"t": now.isoformat(), "pages": pages, "rows": progs},
              open(os.path.join(OUT, "programmes.json"), "w"), indent=1)
    json.dump({"t": now.isoformat(), "probes": g},
              open(os.path.join(OUT, "updown_grid.json"), "w"), indent=1)
    # console summary
    print("events", len(evs), "series", len(by), "programme rows", len(progs),
          "GETs", gw.COUNT)
    for s, b in sorted(by.items()):
        sp = b.get("spec", {})
        print(f"{s:24s} ev={b['events']:3d} mk={b['markets']:4d} "
              f"fee={sp.get('feeCoefficient')} minq={sp.get('minimumTradeQty')}")
    pc = collections.Counter()
    for r in progs:
        for tp in r.get("timePeriods") or []:
            pc[(tp.get("programId"), tp.get("rewardPool"), tp.get("targetSize"),
                tp.get("maxSpread"), tp.get("discountFactor"), tp.get("period"),
                tp.get("status"))] += 1
    for k, v in sorted(pc.items(), key=lambda kv: str(kv[0])):
        print("PROG", v, k)
    for slug, r in g.items():
        print("GRID", slug, r.get("exists"), r.get("closed"), r.get("fee"))


if __name__ == "__main__":
    main()
