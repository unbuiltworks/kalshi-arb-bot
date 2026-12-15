"""Estimate P(a CYCLE initiation pair completes | at least one leg fills) by remaining window time, from
recorded book paths (paths/*.json, written by extract_paths.py). SIMULATED: fill-model parity with live is
NOT established.

For every replayable window (books from t <= 30 s to t >= 240 s) and every proposal time t0 = 10, 15, ..., 285 s
with a two-sided book, the pair the CYCLE planner would propose is priced as it does: each side at its best bid
- init_ticks (2), never below 0.01, the dearer leg shaded until UP + DOWN <= pair_ceiling (0.96). The legs then
rest unchanged (no re-price, no rung; the controller's completion rungs and relief can only be at or above the
sibling's price, so this is a conservative view of completion) and are checked against every later recorded
book under a fill model:
  TOUCH     side ask <= px or side bid < px;
  THROUGH2  side bid <= px - 2 ticks;
  NEAR1     side ask <= px + 1 tick or side bid <= px (optimistic: fills between two recorded books).
`--fills` first prints, for every own live maker fill in the paths, whether each model sees it on the
recorded book just before and at the step that reported it (the fill-model diagnostic).
An EVENT is a proposal with at least one leg filled before the last recorded book; it COMPLETES when the other
leg also fills by then (both on the same book counts as complete). Books end before 300 s in every export
(the recorder's last step), so late proposals are censored toward NOT completing.

Proposals 5 s apart in one window are strongly dependent: the effective sample is the number of WINDOWS, which
is printed beside each bucket.

Usage: python3 pcomplete.py [--json OUT] PATHS.json [PATHS.json ...]"""
from __future__ import annotations

import json
import math
import sys
from decimal import Decimal as D

CENT = D("0.01")
CEIL = D("0.96")
INIT_TICKS = 2
BUCKETS = (0, 60, 90, 120, 150)
MODELS = ("TOUCH", "THROUGH2", "NEAR1")


def _book(s):
    return D(str(s[1])).quantize(CENT), D(str(s[2])).quantize(CENT)


def pair(bid, ask):
    up = max(CENT, bid - INIT_TICKS * CENT)
    dn = max(CENT, (1 - ask) - INIT_TICKS * CENT)
    while up + dn > CEIL:
        if up >= dn:
            up -= CENT
        else:
            dn -= CENT
    return {"UP": up, "DOWN": dn}


def fills(model, side, px, bid, ask):
    sb = bid if side == "UP" else 1 - ask
    sa = ask if side == "UP" else 1 - bid
    if model == "TOUCH":
        return sa <= px or sb < px
    if model == "NEAR1":
        return sa <= px + CENT or sb <= px
    return sb <= px - 2 * CENT


def fill_diag(docs):
    """Own live maker fills vs the models on the recorded books around them."""
    rows, seen = [], {m: 0 for m in MODELS}
    for doc in docs:
        for mk, w in doc.items():
            st = [s for s in w["steps"] if s[1] is not None and s[2] is not None]
            for t, side, px, _q in w.get("own_fills") or []:
                near = [s for s in st if s[0] < t][-1:] + [s for s in st if s[0] == t]
                hit = {m: any(fills(m, side, D(str(px)), *_book(s)) for s in near) for m in MODELS}
                for m in MODELS:
                    seen[m] += hit[m]
                rows.append((mk[-5:], t, side, px, hit))
    print("own live maker fills: %d; seen on the recorded books by %s" % (
        len(rows), ", ".join("%s %d" % (m, seen[m]) for m in MODELS)))
    return {"fills": len(rows), "seen": seen}


def events(steps, model):
    out = []
    for t0 in range(10, 290, 5):
        prior = [s for s in steps if s[0] <= t0]
        if not prior:
            continue
        b, a = _book(prior[-1])
        if b <= 0 or a >= 1 or b >= a:
            continue
        legs = pair(b, a)
        filled = {}
        for s in steps:
            if s[0] <= t0:
                continue
            bb, aa = _book(s)
            for side, px in legs.items():
                if side not in filled and fills(model, side, px, bb, aa):
                    filled[side] = s[0]
            if len(filled) == 2:
                break
        if filled:
            out.append({"t0": t0, "rem": 300 - t0, "legs": {k: str(v) for k, v in legs.items()},
                        "filled": filled, "complete": len(filled) == 2})
    return out


def bucket(rem):
    b = None
    for lo in BUCKETS:
        if rem >= lo:
            b = lo
    return b


def wilson(k, n, z=1.645):
    if n == 0:
        return (None, None)
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - r) / d, (c + r) / d)


def main(argv):
    out_json = None
    if argv and argv[0] == "--json":
        out_json, argv = argv[1], argv[2:]
    wins, docs = {}, []
    for p in argv:
        with open(p) as fh:
            docs.append(json.load(fh))
    diag = fill_diag(docs)
    for doc in docs:
        if True:
            for mk, w in doc.items():
                st = [s for s in w["steps"] if s[1] is not None and s[2] is not None]
                if st and st[0][0] <= 30 and st[-1][0] >= 240:
                    wins[mk] = st
    table = {}
    print("windows used: %d (%s)" % (len(wins), ", ".join(k[-5:] for k in sorted(wins))))
    print("| fill model | remaining s | events (>= 1 leg filled) | completed | P(complete) | 90% Wilson | windows with events |")
    print("|---|---|---|---|---|---|---|")
    for m in MODELS:
        agg = {b: [0, 0, set()] for b in BUCKETS}
        for mk, st in wins.items():
            for e in events(st, m):
                a = agg[bucket(e["rem"])]
                a[0] += 1
                a[1] += e["complete"]
                a[2].add(mk)
        table[m] = {}
        for b in BUCKETS:
            n, k, ws = agg[b]
            lo, hi = wilson(k, n)
            table[m][b] = {"n": n, "k": k, "p": (k / n) if n else None, "wilson90": [lo, hi], "windows": len(ws)}
            print("| %s | >= %d | %d | %d | %s | %s | %d |" % (
                m, b, n, k, "%.2f" % (k / n) if n else "-",
                "[%.2f, %.2f]" % (lo, hi) if n else "-", len(ws)))
    if out_json:
        with open(out_json, "w") as fh:
            json.dump({"windows": sorted(wins), "table": table, "fill_diag": diag}, fh, indent=1, sort_keys=True)


if __name__ == "__main__":
    main(sys.argv[1:])
