"""Read the venue's own resolution facts for every market the poller saw.

PUBLIC unsigned GET /v1/market/slug/<slug>, paced <= 2/s. Facts only.
Usage: python3 fetch_outcomes.py POLL_DIR [OUT_JSON]
"""
from __future__ import annotations

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
import gw  # noqa: E402

D = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(D, "outcomes.json")


def val(x):
    return x.get("value") if isinstance(x, dict) else x


def main():
    slugs = sorted({json.loads(l)["slug"] for l in open(os.path.join(D, "books.jsonl"))})
    prev = {}
    if os.path.exists(OUT):
        prev = json.load(open(OUT)).get("markets", {})
    out = {}
    for s in slugs:
        if prev.get(s, {}).get("settled"):
            out[s] = prev[s]
            continue
        d = gw.safe(f"/v1/market/slug/{s}")
        m = d.get("market") if isinstance(d, dict) else None
        if not m:
            out[s] = {"err": (d or {}).get("_err")}
            continue
        a = m.get("assetPriceTerms") or {}
        op = m.get("outcomePrices")
        try:
            op = json.loads(op) if isinstance(op, str) else op
        except Exception:  # noqa: BLE001
            pass
        settle = val(a.get("settlementPrice"))
        out[s] = {"closed": m.get("closed"), "status": m.get("status"),
                  "ep3": m.get("ep3Status"), "outcomePrices": op,
                  "settlementPrice": settle,
                  "priceToBeat": val(a.get("priceToBeat")),
                  "strike": val(a.get("strike")),
                  "rangeLower": val(a.get("rangeLower")),
                  "rangeUpper": val(a.get("rangeUpper")),
                  "windowStart": a.get("windowStart"),
                  "windowEnd": a.get("windowEnd"), "endDate": m.get("endDate"),
                  "marketType": a.get("marketType"), "horizon": a.get("horizon"),
                  "index": a.get("indexSymbol"),
                  "fee": m.get("feeCoefficient"),
                  "updatedAt": m.get("updatedAt"),
                  "settled": settle is not None}
    json.dump({"t": time.time(), "label": "venue resolution facts (public)",
               "markets": out}, open(OUT, "w"), indent=1)
    n = sum(1 for v in out.values() if v.get("settled"))
    print("markets", len(out), "settled", n, "gets", gw.COUNT)


if __name__ == "__main__":
    main()
