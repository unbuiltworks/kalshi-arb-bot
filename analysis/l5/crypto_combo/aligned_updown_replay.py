"""Aligned BTC 15m / last-5m up/down: exact-guarantee replay on recorder books.

Input: recorder PMUS_LADDER_ROWS (service 71b6ea99, read-only get-logs) reduced
to {slug: {t: [bids, asks]}} and published priceToBeat per window.  Output:
aggregates only.  The guaranteed pair once both references are published:
    A = 15m ref, B = last-5m ref, both settle on the same X_T.
    A <= B : 15m Up  + 5m Down  covers X>=A or X<B = everything.
    A >  B : 15m Down + 5m Up   covers X<A  or X>=B = everything.
Every candidate is priced by sweeping the recorded displayed asks (NO ask =
1 - YES bid) with conservative fees at the market feeCoefficient (0.11).
"""
import json
import sys
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from src import pmus_crypto_combo as cc  # noqa: E402

DESC = "simple average of these prices, rounded to the nearest 2 decimal places. 60 BRTI"


def contract(slug, start, end, ref):
    return cc.contract_from_market({"slug": slug, "description": DESC, "feeCoefficient": 0.11,
                                    "assetPriceTerms": {"marketType": "ASSET_PRICE_MARKET_TYPE_UP_DOWN",
                                                        "indexSymbol": "BRTI", "windowStart": start,
                                                        "windowEnd": end, "priceToBeat": {"value": ref}}})


def main(rows_path, ptb_path, out_path):
    rows = json.load(open(rows_path))
    ptb = {l.split()[0]: l.split() for l in open(ptb_path) if l.strip()}
    out = []
    slugs = sorted(s for s in ptb if "-15m-" in s)
    for s15 in slugs:
        hm = s15[-5:-1]
        h, m = int(hm[:2]), int(hm[2:])
        m5 = h * 60 + m + 10
        s5 = "cpc-btc-updown-5m-2026-12-09-%02d%02dz" % (m5 // 60, m5 % 60)
        A, B = ptb[s15][1], ptb[s5][1]
        T = "T%02d%02d" % ((m5 + 5) // 60, (m5 + 5) % 60)
        c15 = contract(s15, "15", T, A)
        c5 = contract(s5, "5", T, B)
        sides = ("YES", "NO") if F(A) <= F(B) else ("NO", "YES")
        r15, r5 = rows.get(s15, {}), rows.get(s5, {})
        t5 = sorted(float(t) for t in r5)
        t15 = sorted(float(t) for t in r15)
        n = pos = 0
        best_unit = None
        best_q = F(0)
        best_net = F(0)
        pos_seconds = set()
        j = 0
        for t in t5:
            while j + 1 < len(t15) and t15[j + 1] <= t:
                j += 1
            if not t15 or abs(t15[j] - t) > 1.0:
                continue
            b15 = cc.book_from_payload({"bids": r15[str(t15[j])][0], "asks": r15[str(t15[j])][1]})
            b5 = cc.book_from_payload({"bids": r5[str(t)][0], "asks": r5[str(t)][1]})
            books = {s15: b15, s5: b5}
            n += 1
            a1, a2 = b15.asks_for(sides[0]), b5.asks_for(sides[1])
            if a1 and a2:
                u = a1[0][0] + a2[0][0]
                best_unit = u if best_unit is None else min(best_unit, u)
            ev = cc.scan_group([c15, c5], books)
            if ev is not None:
                pos += 1
                pos_seconds.add(int(t))
                q = ev.legs[0].qty
                if ev.guaranteed_net > best_net:
                    best_net, best_q = ev.guaranteed_net, q
        out.append({"window_15m": s15, "aligned_5m": s5, "A": A, "B": B,
                    "pair": "15m %s + 5m %s" % ("Up" if sides[0] == "YES" else "Down",
                                                "Down" if sides[1] == "NO" else "Up"),
                    "settled_15m": ptb[s15][2], "settled_5m": ptb[s5][2],
                    "same_settlement_value": ptb[s15][2] == ptb[s5][2],
                    "paired_snapshots": n, "snapshots_positive_after_fees": pos,
                    "distinct_seconds_positive": len(pos_seconds),
                    "min_top_of_book_pair_cost_pre_fee": None if best_unit is None else float(best_unit),
                    "best_snapshot_guaranteed_net_usd": float(best_net), "best_snapshot_qty": float(best_q)})
    Path(out_path).write_text(json.dumps(out, indent=1))
    for o in out:
        print(o)


if __name__ == "__main__":
    main(*sys.argv[1:4])
