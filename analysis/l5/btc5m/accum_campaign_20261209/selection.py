#!/usr/bin/env python3
"""Inventory-selection comparison: lane's fixed accumulation rule vs the
dynamic sizing score. OFFLINE; prints aggregates only.

Held-out part is COUNTERFACTUAL: every admitted maker buy is assumed to
fill at the side's bid (an optimistic upper bound; real maker fills are
adversely selected) and is settled at the BRTI-proxy outcome.
Usage: selection.py --brti <brti_1s.jsonl.gz> --quotes <recorder_2s_quotes.jsonl.gz>
"""
import argparse, gzip, json, math, os, random, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
from src import l5_btc_reference as R   # noqa: E402

ADV, UNC, REF, MAXM = 0.02, 0.10, 0.05, 2.0


def dyn_ratio(q, px):
    score = q - px - ADV - UNC * math.sqrt(q * (1 - q))
    return max(0.0, min(MAXM, score / REF))


def fixed_ratio(q, px, hair=0.04, min_edge=0.01, full=0.05):
    qf = q - hair * (1 + 4 * q * (1 - q)) / 2
    ev = qf - px
    return 0.0 if ev < min_edge else min(1.0, ev / full)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--brti", required=True)
    ap.add_argument("--quotes", required=True)
    a = ap.parse_args()
    ser = {}
    for l in gzip.open(a.brti, "rt"):
        e, v, _ = json.loads(l)
        ser[int(e)] = float(v)
    quotes = {}
    for l in gzip.open(a.quotes, "rt"):
        r = json.loads(l)
        if r.get("bid") is None or r.get("ask") is None:
            continue
        quotes.setdefault(r["slug"], []).append((float(r["t"]), float(r["bid"]), float(r["ask"])))
    from datetime import datetime, timezone
    rows = []
    for slug, qs in quotes.items():
        qs.sort()
        hh = slug.split("-")[-1].rstrip("z")
        day = "-".join(slug.split("-")[-4:-1])
        ws = int(datetime.fromisoformat(f"{day}T{hh[:2]}:{hh[2:]}:00+00:00").timestamp())
        we = ws + 300
        if ws not in ser or (we - 1) not in ser:
            continue
        y = 1.0 if ser[we - 1] >= ser[ws] else 0.0
        for off in (30, 90, 150, 210):
            hist = [(b, ser[b]) for b in range(ws + off - 400, ws + off) if b in ser]
            if len(hist) < 350:
                continue
            est = R.probability_up(series=hist, strike=ser[ws], window_end=we, now=ws + off + 0.5)
            if not est.get("ok"):
                continue
            cur = [x for x in qs if x[0] <= off]
            if not cur or off - cur[-1][0] > 10:
                continue
            _, bid, ask = cur[-1]
            p = est["p_up"]
            for side, q, px, win in (("UP", p, bid, y), ("DOWN", 1 - p, 1 - ask, 1 - y)):
                if not 0.05 <= px <= 0.95:
                    continue
                rows.append((ws, q, px, win - px, fixed_ratio(q, px), dyn_ratio(q, px)))

    def summ(k):
        tr = [r for r in rows if r[k] > 0]
        qty = sum(r[k] for r in tr)
        net = sum(r[k] * r[3] for r in tr)
        return {"trades": len(tr), "qty_units": round(qty, 2), "net_per_unit_clip": round(net, 3),
                "net_per_ct": round(net / qty, 4) if qty else None}
    f, d = summ(4), summ(5)
    av_lose = sum(1 for r in rows if r[4] > 0 and r[5] == 0 and r[3] < 0)
    av_win = sum(1 for r in rows if r[4] > 0 and r[5] == 0 and r[3] > 0)
    enl_win = sum(1 for r in rows if r[5] > r[4] > 0 and r[3] > 0)
    enl_lose = sum(1 for r in rows if r[5] > r[4] > 0 and r[3] < 0)
    W = sorted(set(r[0] for r in rows)); by = {}
    for r in rows:
        by.setdefault(r[0], []).append(r)
    rng = random.Random(7); diffs = []
    for _ in range(2000):
        s = [r for w in (rng.choice(W) for _ in W) for r in by[w]]
        diffs.append(sum(r[5] * r[3] for r in s) - sum(r[4] * r[3] for r in s))
    diffs.sort()
    print(json.dumps({"label": "HELD-OUT COUNTERFACTUAL (assumed fills at bid; BRTI-proxy outcome)",
                      "windows": len(W), "candidate_quotes": len(rows),
                      "fixed_rule": f, "dynamic_rule": d,
                      "fixed_trades_avoided_losing": av_lose, "fixed_trades_avoided_winning": av_win,
                      "enlarged_winning": enl_win, "enlarged_losing": enl_lose,
                      "net_diff_dyn_minus_fixed_CI95": [round(diffs[50], 3), round(diffs[1949], 3)]},
                     indent=1))


if __name__ == "__main__":
    main()
