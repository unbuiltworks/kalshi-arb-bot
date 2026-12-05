#!/usr/bin/env python3
"""Favourite upset rate on the recorder touch tape (5 Dec 2026). Public data only; HYPOTHETICAL context
for reports/pmus_sports_reward_refresh_20261205.md (Test TT "what would have to change").

    python3 -I fav_upset_rate.py TOUCH_JSONL_GZ SETTLE_JSON

A market counts for a side when that side's touch bid (YES bid, or 1 - YES ask for NO) was in
0.80-0.98 at any snapshot. Upset = that side settled 0. Per family (queue_position_tape.fam):
markets, upsets, upset rate, mean first favourite bid, and the upset rate at which a 1-share
favourite bought at that mean price breaks even (1 - price).
"""
import collections
import gzip
import json
import sys


def fam(s):
    if s.startswith("tsc-") or s.startswith("astatc-"):
        return "TT props"
    lg = s.split("-")[1]
    return "table tennis" if lg.startswith("setka") or lg == "wtt" else "tennis"


SET = {}
for k, v in json.load(open(sys.argv[2]))["markets"].items():
    px = v.get("settlementPx")
    px = px.get("value") if isinstance(px, dict) else px
    if v.get("state") == "MARKET_STATE_EXPIRED" and px is not None:
        SET[k] = float(px)
first = {}
for ln in gzip.open(sys.argv[1], "rt"):
    d = json.loads(ln)
    s = d["slug"]
    if s.startswith("cpc-") or s not in SET:
        continue
    try:
        b, a = float(d["bid"]), float(d["ask"])
    except (TypeError, ValueError):
        continue
    for side, p in (("YES", b), ("NO", 1 - a)):
        if 0.80 <= p <= 0.98 and (s, side) not in first:
            first[(s, side)] = p
A = collections.defaultdict(lambda: [0, 0, 0.0])
for (s, side), p in first.items():
    won = SET[s] if side == "YES" else 1 - SET[s]
    r = A[fam(s)]
    r[0] += 1
    r[1] += won < 0.5
    r[2] += p
print("| family | favourite market-sides | upsets | upset rate | mean first fav bid | break-even upset rate (1 - price) |")
print("|---|---|---|---|---|---|")
for f, (n, u, ps) in sorted(A.items()):
    print(f"| {f} | {n} | {u} | {u / n:.3f} | {ps / n:.3f} | {1 - ps / n:.3f} |")
