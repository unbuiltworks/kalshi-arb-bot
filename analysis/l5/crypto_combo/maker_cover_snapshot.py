"""Snapshot: cheapest guaranteed covers by leg count, at taker asks and at maker
bids, for every compatible single-variable group.  The maker column is
COUNTERFACTUAL: it assumes every leg fills at its bid, and this module has no
fill evidence for hourly/daily/range markets (the recorder does not capture them).
Output: aggregates only."""
import json
import sys
import time
from datetime import datetime, timezone
from fractions import Fraction as F
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from src import pmus_crypto_combo as cc  # noqa: E402

G = "https://gateway.polymarket.us"


def by_legs(group, price, kmax=6):
    """Cheapest cover per exact leg count k (single-interval legs only)."""
    pts = sorted({b for c in group for b in (c.lo, c.hi) if b is not None})
    nodes = ["-"] + pts + ["+"]
    idx = {n: i for i, n in enumerate(nodes)}
    edges = []
    for c in group:
        for side in ("YES", "NO"):
            k = (c.slug, side)
            if k not in price:
                continue
            pcs = cc._pieces(c, side)
            if len(pcs) != 1:
                continue
            a, b = pcs[0]
            edges.append((idx["-" if a is None else a], idx["+" if b is None else b], price[k], k))
    end = len(nodes) - 1
    best = {(0, 0): (F(0), [])}
    out = {}
    for i in range(end):
        for k in range(kmax):
            if (i, k) not in best:
                continue
            c0, legs = best[(i, k)]
            for a, b, w, key in edges:
                if a <= i < b:
                    j = min(b, end)
                    cand = (c0 + w, legs + [key])
                    if (j, k + 1) not in best or cand[0] < best[(j, k + 1)][0]:
                        best[(j, k + 1)] = cand
    for k in range(1, kmax + 1):
        if (end, k) in best:
            out[k] = best[(end, k)]
    return out


def main(out_path):
    now = time.time()
    rows = []
    with httpx.Client(timeout=20, headers={"User-Agent": "readonly-crypto-combo-scan/1.0"}) as h:
        mk = cc.discover(h)
        cs = {}
        for fam, m in mk:
            c = cc.contract_from_market(m, fam)
            if c is not None:
                cs[c.slug] = c
        nowiso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        groups = {k: g for k, g in cc.single_variable_groups(cs.values()).items()
                  if k[3] == "X" and k[4] > nowiso and len(g) >= 3}
        for key, g in sorted(groups.items(), key=lambda kv: str(kv[0])):
            books = {}
            t0 = time.time()
            for c in g:
                r = h.get("%s/v1/markets/%s/book" % (G, c.slug))
                if r.status_code == 200:
                    books[c.slug] = cc.book_from_payload(r.json(), time.time())
                time.sleep(0.12)
            span = time.time() - t0
            ask, bid = {}, {}
            for c in g:
                b = books.get(c.slug)
                if not b:
                    continue
                for side in ("YES", "NO"):
                    a = b.asks_for(side)
                    if a:
                        ask[(c.slug, side)] = a[0][0] + cc.fee_raw(cc.taker_theta(c), F(1), a[0][0])
                    p = b.bid_for(side)
                    if p is not None and p > 0:
                        bid[(c.slug, side)] = p
            tk, mkr = by_legs(g, ask), by_legs(g, bid)
            hours = (datetime.fromisoformat(key[4].replace("Z", "+00:00")).timestamp() - now) / 3600
            rows.append({"group": [str(x) for x in key], "families": sorted({c.family for c in g}),
                         "n": len(g), "read_span_s": round(span, 1), "hours_to_settle": round(hours, 2),
                         "taker_cover_by_legs": {k: round(float(v[0]), 4) for k, v in tk.items()},
                         "maker_bid_cover_by_legs_COUNTERFACTUAL": {k: round(float(v[0]), 4) for k, v in mkr.items()},
                         "maker_best_3plus": None if not [k for k in mkr if k >= 3] else
                         {"legs": min((mkr[k] for k in mkr if k >= 3), key=lambda v: v[0])[1],
                          "cost": round(float(min(mkr[k][0] for k in mkr if k >= 3)), 4),
                          "max_single_leg_residual_loss": round(float(max(
                              bid[l] for l in min((mkr[k] for k in mkr if k >= 3), key=lambda v: v[0])[1])), 4)}})
    Path(out_path).write_text(json.dumps({"observed_at_utc": datetime.now(timezone.utc).isoformat(),
                                          "groups": rows}, indent=1, default=str))
    for r in rows:
        print(r["group"][0], r["group"][4], r["n"], r["hours_to_settle"], r["taker_cover_by_legs"],
              r["maker_bid_cover_by_legs_COUNTERFACTUAL"], (r["maker_best_3plus"] or {}).get("cost"))


if __name__ == "__main__":
    main(sys.argv[1])
